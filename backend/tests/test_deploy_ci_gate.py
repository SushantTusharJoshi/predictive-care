"""deploy.yml and deploy-frontend.yml deploy only a commit whose own CI run (a push to main) succeeded.

A manual run deploys main's head (github.sha); before this check it did so even when that commit's CI had not run,
was still running or had failed, because only the workflow_run trigger looked at a CI result. The check step is run
here with a stand-in `gh` that answers the GitHub API call the way the real one would."""
import os
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
CASES = [("deploy.yml", "deploy", "RAILWAY_TOKEN"), ("deploy-frontend.yml", "deploy-frontend", "VERCEL_TOKEN")]
STEP = "Require a successful CI run on main for this commit"
SHA = "0123456789abcdef0123456789abcdef01234567"


def _job(name: str, job: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text())["jobs"][job]


def _step(steps: list, name: str) -> tuple[int, dict]:
    return next((i, s) for i, s in enumerate(steps) if s.get("name") == name)


def _run_check(tmp_path, script: str, answer: str, exit_code: int = 0) -> tuple[subprocess.CompletedProcess, str]:
    """Run the step's script with a fake `gh` that logs its arguments and prints `answer`."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "gh.log"
    gh = bin_dir / "gh"
    gh.write_text(f'#!/bin/sh\necho "$@" >> "{log}"\nprintf %s \'{answer}\'\nexit {exit_code}\n')
    gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "GITHUB_REPOSITORY": "o/r",
           "DEPLOY_SHA": SHA, "GH_TOKEN": "x"}
    # GitHub runs a step's script with `bash -e` (deploy.yml: `bash --noprofile --norc -eo pipefail`)
    proc = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script], env=env,
                          capture_output=True, text=True)
    return proc, log.read_text() if log.exists() else ""


@pytest.mark.parametrize("name,job,token", CASES)
def test_the_check_runs_before_checkout_and_deploy_and_can_read_actions(name, job, token):
    spec = _job(name, job)
    steps = spec["steps"]
    i, step = _step(steps, STEP)
    checkout = next(j for j, s in enumerate(steps) if str(s.get("uses", "")).startswith("actions/checkout"))
    assert i < checkout, "the CI check must come before anything is checked out or deployed"
    assert step["if"] == f"env.{token} != ''"
    assert step["env"]["GH_TOKEN"] == "${{ github.token }}"
    perms = yaml.safe_load((WORKFLOWS / name).read_text())["permissions"]
    assert perms == {"contents": "read", "actions": "read"}
    # the commit checked out and deployed is the one the check looked up
    assert spec["env"]["DEPLOY_SHA"] == "${{ github.event.workflow_run.head_sha || github.sha }}"


@pytest.mark.parametrize("name,job,token", CASES)
def test_a_commit_with_a_successful_ci_push_run_on_main_deploys(tmp_path, name, job, token):
    _, step = _step(_job(name, job)["steps"], STEP)
    proc, calls = _run_check(tmp_path, step["run"], "1")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # the query names this commit, CI on main, a push, and success
    assert "repos/o/r/actions/workflows/ci.yml/runs?" in calls
    for part in (f"head_sha={SHA}", "branch=main", "event=push", "status=success"):
        assert part in calls


@pytest.mark.parametrize("name,job,token", CASES)
@pytest.mark.parametrize("answer", ["0", "", "null", "oops"])
def test_no_successful_ci_run_for_this_commit_stops_the_deploy(tmp_path, name, job, token, answer):
    # 0 = CI not run yet, still running, failed, or only passed on a pull request or an older commit
    _, step = _step(_job(name, job)["steps"], STEP)
    proc, _ = _run_check(tmp_path, step["run"], answer)
    assert proc.returncode != 0
    assert "::error::" in proc.stdout and SHA[:7] in proc.stdout


@pytest.mark.parametrize("name,job,token", CASES)
def test_a_failed_api_call_stops_the_deploy(tmp_path, name, job, token):
    _, step = _step(_job(name, job)["steps"], STEP)
    proc, _ = _run_check(tmp_path, step["run"], "", exit_code=1)
    assert proc.returncode != 0
