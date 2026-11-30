'use client';
import { useEffect, useState } from 'react';
import { api, isForbidden } from '../../lib/api';
import { FORBIDDEN_TEXT, Notice, pretty } from './PortalPage';
import { Alert, Button, Card, DataTable, EmptyState, Icon, Skeleton, Stack, type Column, type IconName } from '../ui';

// "Interaction check (FDA labels)" on the pharmacist's patient view. GET /patients/{id}/interaction-check
// (backend/app/routers/interactions.py) compares each pair of the patient's active medicines against the other's
// FDA label text from openFDA. It reports text mentions only: no severity, and no pair is ever called safe.
// "Label wording" is the strongest of a fixed list of phrases in the quoted sentences (label_wording, from
// fda_labels.py), shown as word plus icon plus colour, the phrase marked in the excerpt; it is not a clinical grade.
// The Drugs.com link is a fixed URL: no patient, medicine or id is ever put in it (rule 41).
export const DRUGS_COM_URL = 'https://www.drugs.com/drug_interactions.html';
export const LABEL_NOTE = 'From FDA drug label text via openFDA. Not graded by severity and not a safety clearance; '
  + 'a pharmacist confirms.';

type Check = {
  label_of: string; status: 'found' | 'not_found' | 'no_label'; match?: 'name' | 'class'; term?: string;
  excerpt?: string; excerpt_kind?: 'prose' | 'table'; set_id?: string; effective_time?: string | null; dailymed_url?: string | null;
};
type Level = 'Contraindicated' | 'Avoid' | 'Severe' | 'Monitor' | 'Adjust dose' | 'Mentioned';
type Wording = { level: Level; trigger: string | null; from_label: string; span: [number, number] | null };
type Pair = { drug_a: string; drug_b: string; found: boolean; label_wording?: Wording | null; checks: Check[] };

// strongest first. Red only for Contraindicated and Avoid, a warning tone for Severe and Monitor, neutral for the
// rest (docs/ui/rules.md 23, 24); the icon shape follows the tone, so the level never rests on colour alone
export const WORDING_HELP = 'From label wording, not a clinical grade.';
const LEVELS: { level: Level; tone: 'danger' | 'warning' | 'neutral'; icon: IconName }[] = [
  { level: 'Contraindicated', tone: 'danger', icon: 'alert-octagon' },
  { level: 'Avoid', tone: 'danger', icon: 'alert-octagon' },
  { level: 'Severe', tone: 'warning', icon: 'alert-triangle' },
  { level: 'Monitor', tone: 'warning', icon: 'alert-triangle' },
  { level: 'Adjust dose', tone: 'neutral', icon: 'info' },
  { level: 'Mentioned', tone: 'neutral', icon: 'info' },
];

function rank(p: Pair): number {
  if (!p.found) return LEVELS.length;
  const i = LEVELS.findIndex(l => l.level === p.label_wording?.level);
  return i < 0 ? LEVELS.length - 1 : i;
}

// the excerpt with the wording's trigger in <mark>, when this is the label it came from and the span still holds it
function excerptText(c: Check, w: Wording | null | undefined) {
  const text = c.excerpt ?? '';
  if (!w?.span || !w.trigger || w.from_label !== c.label_of) return text;
  const [start, end] = w.span;
  if (text.slice(start, end) !== w.trigger) return text;
  return <>{text.slice(0, start)}<mark className="ui-mark">{w.trigger}</mark>{text.slice(end)}</>;
}
type Result = { status: 'checked' | 'too_few'; medicines: string[]; labels: { drug: string; found: boolean }[];
  pairs: Pair[] };

function sentence(s: string): string {
  const t = pretty(s);
  return t.charAt(0).toUpperCase() + t.slice(1);
}

function mention(p: Pair): { icon: IconName; text: string } {
  if (p.found) return { icon: 'alert-triangle', text: 'Yes, mentioned' };
  const missing = p.checks.filter(c => c.status === 'no_label').length;
  if (missing === 2) return { icon: 'help-circle', text: 'Not checked: no labels found' };
  if (missing === 1) return { icon: 'help-circle', text: 'Not mentioned in the one label found' };
  return { icon: 'info', text: 'Not mentioned in either label' };
}

export default function InteractionCheck({ patientId }: { patientId: string }) {
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let live = true;
    setResult(null);
    setError('');
    api(`/patients/${encodeURIComponent(patientId)}/interaction-check`)
      .then(r => { if (live) setResult(r); })
      .catch(err => { if (live) setError(isForbidden(err) ? FORBIDDEN_TEXT : 'unavailable'); });
    return () => { live = false; };
  }, [patientId, attempt]);

  let body;
  if (error === FORBIDDEN_TEXT) {
    body = <Notice text={FORBIDDEN_TEXT} />;
  } else if (error) {
    body = (
      <Alert tone="danger" title="Label check unavailable"
        action={<Button icon="refresh" onClick={() => setAttempt(n => n + 1)}>Try again</Button>}>
        The FDA label service did not answer. Try again, or use Drugs.com below.
      </Alert>
    );
  } else if (!result) {
    body = <Stack gap={2}><Skeleton label="Loading the label check..." height={44} /><Skeleton lines={3} height={44} /></Stack>;
  } else if (result.status === 'too_few' || result.pairs.length === 0) {
    body = (
      <EmptyState title="Fewer than 2 active medicines"
        description="The label check compares pairs of active medicines, so it needs at least 2. Use Drugs.com below to check other medicines." />
    );
  } else {
    body = <PairsTable result={result} />;
  }

  return (
    <Card title="Interaction check (FDA labels)" description={LABEL_NOTE}>
      <Stack gap={4}>
        {body}
        <Stack gap={2}>
          <div className="ui-cluster">
            <a className="ui-button ui-button--secondary ui-button-link" href={DRUGS_COM_URL} target="_blank"
              rel="noopener noreferrer">
              <Icon name="external-link" size={18} />
              Check on Drugs.com<span className="sr-only"> (opens in a new tab)</span>
            </a>
          </div>
          <p className="ui-text-sm ui-text-secondary">
            Opens the Drugs.com interaction checker in a new tab. You enter the medicines there; this page sends
            Drugs.com nothing about the patient.
          </p>
        </Stack>
      </Stack>
    </Card>
  );
}

function PairsTable({ result }: { result: Result }) {
  const missing = result.labels.filter(l => !l.found);
  const rows = [...result.pairs].sort((a, b) => rank(a) - rank(b));
  const columns: Column<Pair>[] = [
    { key: 'pair', header: 'Pair', rowHeader: true, minWidth: 170,
      render: p => `${sentence(p.drug_a)} and ${pretty(p.drug_b)}` },
    { key: 'found', header: 'Label mentions interaction', minWidth: 190,
      render: p => {
        const m = mention(p);
        return (
          <span className="ui-cluster" style={{ flexWrap: 'nowrap', alignItems: 'flex-start' }}>
            <Icon name={m.icon} size={18} />{m.text}
          </span>
        );
      } },
    { key: 'wording', minWidth: 200,
      header: <>Label wording<span className="ui-th-help">{WORDING_HELP}</span></>,
      render: p => {
        const l = p.found && LEVELS[rank(p)];
        if (!l) return '-';
        return (
          <span className={`ui-cluster ui-wording ui-wording--${l.tone}`} data-level={l.level}
            style={{ flexWrap: 'nowrap', alignItems: 'flex-start' }}>
            <Icon name={l.icon} size={18} />{l.level}
          </span>
        );
      } },
    { key: 'excerpt', header: 'Excerpt', minWidth: 300,
      render: p => {
        const hits = p.checks.filter(c => c.status === 'found');
        if (hits.length === 0) return '-';
        return (
          <Stack gap={2}>
            {hits.map(c => (
              <p key={c.label_of}>
                <span className="ui-text-sm ui-text-secondary">
                  {sentence(c.label_of)} label{c.match === 'class' ? `, by class (${c.term})` : ''}:
                </span>{' '}
                {c.excerpt_kind === 'table' && c.dailymed_url ? (
                  // the label names the medicine only inside a data table, which reads badly as text
                  <>
                    Mentioned in a data table in the label;{' '}
                    <a href={c.dailymed_url} target="_blank" rel="noopener noreferrer"
                      aria-label={`open the ${pretty(c.label_of)} label to read it (opens in a new tab)`}>
                      open the label to read it
                    </a>
                  </>
                ) : excerptText(c, p.label_wording)}
              </p>
            ))}
          </Stack>
        );
      } },
    { key: 'source', header: 'Source', minWidth: 220,
      render: p => {
        const labels = p.checks.filter(c => c.dailymed_url);
        if (labels.length === 0) return '-';
        return (
          <Stack gap={1}>
            {labels.map(c => (
              // aria-label, not an sr-only span: an absolutely placed span inside the scrolling table box
              // would widen the page on a phone
              <a key={c.label_of} className="ui-button ui-button--ghost ui-button-link" href={c.dailymed_url!}
                target="_blank" rel="noopener noreferrer"
                aria-label={`${sentence(c.label_of)} label, ${c.effective_time} on DailyMed (opens in a new tab)`}>
                <Icon name="external-link" size={18} />
                {sentence(c.label_of)} label, {c.effective_time}
              </a>
            ))}
          </Stack>
        );
      } },
  ];
  return (
    <Stack gap={3}>
      {missing.length > 0 && (
        <ul className="ui-list">
          {missing.map(l => (
            <li key={l.drug} className="ui-cluster">
              <Icon name="help-circle" size={18} />No FDA label found for {sentence(l.drug)} (none with a drug interactions section)
            </li>
          ))}
        </ul>
      )}
      <DataTable caption="Medicine pairs checked against FDA label text, mentions first, strongest label wording first" columns={columns}
        rows={rows} rowKey={p => `${p.drug_a}|${p.drug_b}`} maxHeight={null}
        emptyTitle="No pairs to check" emptyDescription="The label check needs at least 2 active medicines." />
    </Stack>
  );
}
