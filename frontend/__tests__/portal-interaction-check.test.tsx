import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import InteractionCheck, { DRUGS_COM_URL, LABEL_NOTE, WORDING_HELP } from '../components/portal/InteractionCheck';
import PharmacyHome from '../components/portal/PharmacyHome';
import { resetMe } from '../lib/session';
import { meFor, signIn, stubFetch } from './helpers/portal';
import { expectNoAxeViolations } from './helpers/axe';

// The FDA label interaction check on the pharmacist's patient view: its four data states, the table, the
// persistent note, and the Drugs.com link, which must never carry patient data (rule 41).

const PID = '00000000-0000-0000-0000-0000000000b1';
const PATH = `/patients/${PID}/interaction-check`;

const FULL = {
  status: 'checked', medicines: ['furosemide', 'gabapentin', 'metformin'],
  labels: [{ drug: 'furosemide', found: true }, { drug: 'gabapentin', found: false }, { drug: 'metformin', found: true }],
  pairs: [
    { drug_a: 'furosemide', drug_b: 'gabapentin', found: false, checks: [
      { label_of: 'furosemide', status: 'not_found', set_id: 'fur-1', effective_time: '2026-11-16',
        dailymed_url: 'https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=fur-1' },
      { label_of: 'gabapentin', status: 'no_label' }] },
    { drug_a: 'furosemide', drug_b: 'metformin', found: true,
      label_wording: { level: 'Mentioned', trigger: null, from_label: 'metformin', span: null }, checks: [
      { label_of: 'furosemide', status: 'not_found', set_id: 'fur-1', effective_time: '2026-11-16',
        dailymed_url: 'https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=fur-1' },
      { label_of: 'metformin', status: 'found', match: 'name', term: 'furosemide',
        excerpt: 'Furosemide increased metformin plasma levels in a single-dose study.', set_id: 'met-1',
        effective_time: '2026-09-15', dailymed_url: 'https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=met-1' }] },
    { drug_a: 'gabapentin', drug_b: 'metformin', found: false, checks: [
      { label_of: 'gabapentin', status: 'no_label' },
      { label_of: 'metformin', status: 'not_found', set_id: 'met-1', effective_time: '2026-09-15',
        dailymed_url: 'https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=met-1' }] },
  ],
};

function respond(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

function expectNote() {
  expect(screen.getByText(LABEL_NOTE)).toBeTruthy();
}

describe('interaction check (FDA labels)', () => {
  beforeEach(() => { resetMe(); signIn('pharmacist'); });

  it('shows a loading skeleton while the check runs', async () => {
    vi.stubGlobal('fetch', vi.fn(() => new Promise<Response>(() => {})));
    render(<InteractionCheck patientId={PID} />);
    expect(screen.getByRole('status').textContent).toContain('Loading the label check...');
    expectNote();
  });

  it('says fewer than 2 active medicines when there is no pair to check', async () => {
    stubFetch({ [PATH]: { status: 'too_few', medicines: ['metformin'], labels: [], pairs: [] } });
    const view = render(<InteractionCheck patientId={PID} />);
    expect(await screen.findByText('Fewer than 2 active medicines')).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
    expectNote();
    await expectNoAxeViolations(view.container);
  });

  it('shows what broke with a retry, then the result after a retry', async () => {
    let calls = 0;
    vi.stubGlobal('fetch', vi.fn(async () => (++calls === 1
      ? respond(503, { detail: 'Label check unavailable, try again or use Drugs.com.' })
      : respond(200, FULL))));
    const view = render(<InteractionCheck patientId={PID} />);
    expect(await screen.findByText('Label check unavailable')).toBeTruthy();
    expect(screen.getByText(/Try again, or use Drugs.com/)).toBeTruthy();
    expectNote();
    await expectNoAxeViolations(view.container);
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('table')).toBeTruthy();
    expect(calls).toBe(2);
  });

  it('lists every pair in a real table: mentions first, word plus icon, excerpt and label source', async () => {
    stubFetch({ [PATH]: FULL });
    const view = render(<InteractionCheck patientId={PID} />);
    const table = await screen.findByRole('table', { name: 'Medicine pairs checked against FDA label text, mentions first, strongest label wording first' });
    expect(table.querySelector('caption')).toBeTruthy();
    const heads = within(table).getAllByRole('columnheader');
    expect(heads.map(h => h.textContent)).toEqual(
      ['Pair', 'Label mentions interaction', `Label wording${WORDING_HELP}`, 'Excerpt', 'Source']);
    heads.forEach(h => expect(h.getAttribute('scope')).toBe('col'));
    const pairs = within(table).getAllByRole('rowheader');
    expect(pairs.map(c => c.textContent)).toEqual(
      ['Furosemide and metformin', 'Furosemide and gabapentin', 'Gabapentin and metformin']);
    pairs.forEach(c => expect(c.getAttribute('scope')).toBe('row'));

    const first = pairs[0].closest('tr')!;
    const yes = within(first).getByText('Yes, mentioned');
    expect(yes.querySelector('svg')).toBeTruthy();                          // icon beside the word, not colour only
    expect(within(first).getByText(/Furosemide increased metformin plasma levels/)).toBeTruthy();
    const source = within(first).getByRole('link', { name: /Metformin label, 2026-09-15/ });
    expect(source.getAttribute('href')).toBe('https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=met-1');
    expect(source.getAttribute('rel')).toBe('noopener noreferrer');
    expect(within(pairs[1].closest('tr')!).getByText('Not mentioned in the one label found')).toBeTruthy();

    expect(screen.getByText(/No FDA label found for Gabapentin/)).toBeTruthy();
    expect(view.container.textContent).not.toMatch(/\bsafe\b/i);
    expect(view.container.textContent).not.toMatch(/\u2014/);                  // no em dashes in the copy
    expectNote();
    await expectNoAxeViolations(view.container);
  });
});

describe('interaction check excerpts', () => {
  beforeEach(() => { resetMe(); signIn('pharmacist'); });

  it('shows the class name that matched, and points to the label when the mention is only in a data table', async () => {
    const met = 'https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=met-1';
    stubFetch({ [PATH]: { status: 'checked', medicines: ['furosemide', 'lisinopril', 'metformin'],
      labels: [{ drug: 'furosemide', found: true }, { drug: 'lisinopril', found: true }, { drug: 'metformin', found: true }],
      pairs: [
        { drug_a: 'furosemide', drug_b: 'lisinopril', found: true, checks: [
          { label_of: 'furosemide', status: 'not_found', set_id: 'fur-1', effective_time: '2026-11-16', dailymed_url: 'https://x.test/fur' },
          { label_of: 'lisinopril', status: 'found', match: 'class', term: 'diuretics', excerpt_kind: 'prose',
            excerpt: '7.1 Diuretics Initiation of lisinopril in patients on diuretics may result in excessive reduction of blood pressure.',
            set_id: 'lis-1', effective_time: '2026-11-16', dailymed_url: 'https://x.test/lis' }] },
        { drug_a: 'metformin', drug_b: 'propranolol', found: true, checks: [
          { label_of: 'metformin', status: 'found', match: 'name', term: 'propranolol', excerpt_kind: 'table',
            excerpt: 'Mentioned in a data table in the label; open the label to read it',
            set_id: 'met-1', effective_time: '2026-09-15', dailymed_url: met },
          { label_of: 'propranolol', status: 'no_label' }] },
      ] } });
    const view = render(<InteractionCheck patientId={PID} />);
    const table = await screen.findByRole('table');
    expect(within(table).getByText('Lisinopril label, by class (diuretics):')).toBeTruthy();
    const row = within(table).getByRole('rowheader', { name: 'Metformin and propranolol' }).closest('tr')!;
    expect(row.textContent).toContain('Mentioned in a data table in the label; open the label to read it');
    const open = within(row).getByRole('link', { name: /open the metformin label to read it/ });
    expect(open.getAttribute('href')).toBe(met);
    expect(open.getAttribute('rel')).toBe('noopener noreferrer');
    await expectNoAxeViolations(view.container);
  });
});

describe('Drugs.com link on the pharmacist patient view', () => {
  beforeEach(() => { resetMe(); signIn('pharmacist'); });

  it('opens the fixed checker URL in a new tab and carries no patient data', async () => {
    const list = { patients: [{ patient_id: PID, mrn: 'PC-0000001', first_name: 'Ana', last_name: 'Lee', age: 61 }] };
    const detail = { patient_id: PID, mrn: 'PC-0000001', first_name: 'Ana', last_name: 'Lee', age: 61,
      medications: [{ medication_id: 'm1', medication_name: 'metformin', active: true },
        { medication_id: 'm2', medication_name: 'furosemide', active: true }], refills: [] };
    stubFetch({ '/pharmacy/inventory': { medications: [] }, '/patients': list, [`/patients/${PID}`]: detail,
      [PATH]: FULL, '/prescriptions/patient-uploads': { uploads: [] } });
    const view = render(<PharmacyHome me={meFor('pharmacist')} />);
    fireEvent.click(await screen.findByRole('button', { name: 'View refills for Ana Lee' }));
    const section = await screen.findByRole('region', { name: 'Interaction check (FDA labels)' });
    await within(section).findByRole('table');

    const link = within(section).getByRole('link', { name: /Check on Drugs.com/ });
    expect(link.getAttribute('href')).toBe(DRUGS_COM_URL);
    expect(DRUGS_COM_URL).toBe('https://www.drugs.com/drug_interactions.html');
    expect(link.getAttribute('target')).toBe('_blank');
    expect(link.getAttribute('rel')).toBe('noopener noreferrer');
    const url = new URL(link.getAttribute('href')!);
    expect(url.search + url.hash).toBe('');
    for (const value of [PID, 'PC-0000001', 'Ana', 'Lee', 'metformin', 'furosemide']) {
      expect(link.getAttribute('href')!.toLowerCase()).not.toContain(value.toLowerCase());
    }
    expect(within(section).getByText(/You enter the medicines there/)).toBeTruthy();
    await expectNoAxeViolations(view.container);
  });

  it('is absent for a role without check_interactions', async () => {
    const me = { ...meFor('pharmacist'), permissions: meFor('pharmacist').permissions.filter(p => p !== 'check_interactions') };
    const list = { patients: [{ patient_id: PID, mrn: 'PC-0000001', first_name: 'Ana', last_name: 'Lee', age: 61 }] };
    const fetchMock = stubFetch({ '/pharmacy/inventory': { medications: [] }, '/patients': list,
      [`/patients/${PID}`]: { patient_id: PID, mrn: 'PC-0000001', first_name: 'Ana', last_name: 'Lee', medications: [] },
      '/prescriptions/patient-uploads': { uploads: [] } });
    render(<PharmacyHome me={me} />);
    fireEvent.click(await screen.findByRole('button', { name: 'View refills for Ana Lee' }));
    await screen.findByText('Medications for Ana Lee');
    expect(screen.queryByText('Interaction check (FDA labels)')).toBeNull();
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes('interaction-check'))).toBe(false);
  });
});

describe('interaction check label wording', () => {
  beforeEach(() => { resetMe(); signIn('pharmacist'); });

  const found = (a: string, b: string, level: string, excerpt: string, trigger: string | null) => {
    const start = trigger ? excerpt.indexOf(trigger) : -1;
    return { drug_a: a, drug_b: b, found: true,
      label_wording: { level, trigger, from_label: a, span: trigger ? [start, start + trigger.length] : null },
      checks: [
        { label_of: a, status: 'found', match: 'name', term: b, excerpt_kind: 'prose', excerpt,
          set_id: `${a}-1`, effective_time: '2026-11-16', dailymed_url: `https://x.test/${a}` },
        { label_of: b, status: 'no_label' }] };
  };
  // the sentences are real label text (fixtures in backend/tests/fixtures/openfda_labels.json); listed weakest first
  // so the table has to sort them
  const PAIRS = [
    { drug_a: 'lisinopril', drug_b: 'metformin', found: false, label_wording: null, checks: [
      { label_of: 'lisinopril', status: 'not_found' }, { label_of: 'metformin', status: 'not_found' }] },
    found('lisinopril', 'losartan', 'Mentioned', 'Dual blockade of the RAS with angiotensin receptor blockers is associated with increased risks of hypotension.', null),
    found('gabapentin', 'morphine', 'Adjust dose', 'Concentrations increased by morphine; may need dose adjustment ( 5.4 , 7.1 )', 'dose adjustment'),
    found('amlodipine', 'sildenafil', 'Monitor', 'Monitor for hypotension when sildenafil is co-administered with amlodipine.', 'Monitor'),
    found('furosemide', 'lisinopril', 'Severe', 'Furosemide combined with angiotensin-converting enzyme inhibitors may lead to severe hypotension.', 'severe'),
    found('lisinopril', 'aliskiren', 'Avoid', 'Do not co-administer aliskiren with lisinopril in patients with diabetes.', 'Do not co-administer'),
    found('sertraline', 'pimozide', 'Contraindicated', 'Concomitant use of pimozide and sertraline hydrochloride is contraindicated.', 'contraindicated'),
  ];
  const RESULT = { status: 'checked', medicines: [], labels: [], pairs: PAIRS };

  it('shows each level as a word and an icon, strongest first, with the header help text', async () => {
    stubFetch({ [PATH]: RESULT });
    const view = render(<InteractionCheck patientId={PID} />);
    const table = await screen.findByRole('table');
    const head = within(table).getAllByRole('columnheader')[2];
    expect(head.textContent).toBe(`Label wording${WORDING_HELP}`);
    expect(within(head).getByText(WORDING_HELP)).toBeTruthy();          // visible, not a tooltip
    expect(WORDING_HELP).toBe('From label wording, not a clinical grade.');

    const rows = within(table).getAllByRole('row').slice(1);
    const cells = rows.map(r => r.querySelectorAll('td')[1]);
    expect(cells.map(c => c.textContent)).toEqual(
      ['Contraindicated', 'Avoid', 'Severe', 'Monitor', 'Adjust dose', 'Mentioned', '-']);
    const tone = (i: number) => cells[i].querySelector('.ui-wording')!.className;
    const icon = (i: number) => cells[i].querySelector('svg');
    for (const i of [0, 1, 2, 3, 4, 5]) expect(icon(i)).toBeTruthy();   // word plus icon, never colour alone
    expect([0, 1].map(tone).every(c => c.includes('ui-wording--danger'))).toBe(true);
    expect([2, 3].map(tone).every(c => c.includes('ui-wording--warning'))).toBe(true);
    expect([4, 5].map(tone).every(c => c.includes('ui-wording--neutral'))).toBe(true);
    expect(view.container.querySelectorAll('.ui-wording--danger')).toHaveLength(2);   // red only for the two strongest
    expect(within(rows[6]).getByRole('rowheader').textContent).toBe('Lisinopril and metformin');
    expectNote();
    expect(view.container.textContent).not.toMatch(/\u2014/);
    await expectNoAxeViolations(view.container);
  });

  it('marks the trigger words in the excerpt, and nothing when the level is Mentioned', async () => {
    stubFetch({ [PATH]: RESULT });
    const view = render(<InteractionCheck patientId={PID} />);
    const table = await screen.findByRole('table');
    const marks = Array.from(table.querySelectorAll('mark')).map(m => m.textContent);
    expect(marks).toEqual(['contraindicated', 'Do not co-administer', 'severe', 'Monitor', 'dose adjustment']);
    const severe = within(table).getByRole('rowheader', { name: 'Furosemide and lisinopril' }).closest('tr')!;
    expect(severe.querySelector('td:nth-of-type(3)')!.textContent).toContain(
      'may lead to severe hypotension.');                                 // the sentence reads whole around the mark
    const mentioned = within(table).getByRole('rowheader', { name: 'Lisinopril and losartan' }).closest('tr')!;
    expect(mentioned.querySelector('mark')).toBeNull();
    await expectNoAxeViolations(view.container);
  });

  it('does not mark anything when the span does not hold the trigger', async () => {
    const bad = found('furosemide', 'lisinopril', 'Severe', 'Furosemide may lead to severe hypotension.', 'severe');
    bad.label_wording!.span = [0, 6];
    stubFetch({ [PATH]: { ...RESULT, pairs: [bad] } });
    render(<InteractionCheck patientId={PID} />);
    const table = await screen.findByRole('table');
    expect(table.querySelector('mark')).toBeNull();
    expect(table.textContent).toContain('Furosemide may lead to severe hypotension.');
  });
});
