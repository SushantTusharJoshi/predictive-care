"""The 422 messages of a decision name the action as a verb ("to reject", "to modify")."""
import pytest

from app.services import oversight


@pytest.mark.parametrize("action,verb", [("rejected", "reject"), ("modified", "modify")])
def test_reason_message_uses_the_verb(action, verb):
    with pytest.raises(oversight.DecisionError) as e:
        oversight.validate_decision(action, "dr.lee", "")
    assert str(e.value) == f"a reason of at least {oversight.MIN_REASON_CHARS} characters is required to {verb}"


@pytest.mark.parametrize("action,verb", [("rejected", "reject"), ("modified", "modify")])
def test_category_message_uses_the_verb(action, verb):
    with pytest.raises(oversight.DecisionError) as e:
        oversight.validate_category(action, "")
    assert str(e.value).endswith(f" to {verb}") and "rejecte" not in str(e.value) and "modifie" not in str(e.value)


def test_the_route_answers_with_the_verb(client, physician_token):
    from tests.conftest import auth_header, decision_store

    with decision_store():
        resp = client.post("/approvals/00000000-0000-0000-0000-000000000001/decision",
                           headers=auth_header(physician_token), json={"action": "rejected", "reason": ""})
    assert resp.status_code == 422 and resp.json()["detail"].endswith("required to reject")
