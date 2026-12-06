import { Suspense } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import PatientsPage from '../app/dashboard/patients/page';
import DashboardPage from '../app/dashboard/page';
import PatientDetailPage from '../app/patient/[id]/page';
import CareTeamHome from '../components/portal/CareTeamHome';
import { ClaimCheck } from '../components/clinical/PatientSections';
import { RecordVisitDialog } from '../components/clinical/RecordDialogs';
import { resetMe } from '../lib/session';
import { expectNoAxeViolations } from './helpers/axe';
import { calls, meFor, signIn, stubFetch, stubResizeObserver } from './helpers/portal';

// The clinician pages: patient list (filters, sort and page in the URL, never the search text; model risk only when
// the server sends it), patient record (identity strip, sections by role, per-patient "Not enough data"), the care
// team list and the dashboard (four data states).

vi.mock('../components/Nav', () => ({ default: () => null }));

const ROW = {
  patient_id: 'pt-1', mrn: 'PC-1', first_name: 'Ava', last_name: 'Bennett', age: 72, gender: 'F', race: 'white',
  bmi: 31.2, insurance_type: 'medicare', adherence_archetype: 'poor', n_sdoh_risks: 2, risk_scores: null,
  risk_calibrated: null,
};
const list = (rows: unknown[]) => ({ patients: rows, total: rows.length, page: 1, page_size: 50, total_pages: 1 });

beforeEach(() => {
  resetMe();
  // the list page sends signed-out visitors to sign-in, so these tests run signed in
  localStorage.setItem('token', 'test-token');
  window.history.replaceState(null, '', '/');
});
afterEach(() => resetMe());

describe('patients list', () => {
  it('reads filters, sort and page from the URL and writes them back, but never the search text', async () => {
    window.history.replaceState(null, '', '/dashboard/patients?group=poor&sort=age&dir=desc&page=2');
    const fetchMock = stubFetch({ '/auth/me': meFor('physician'), '/patients': { ...list([ROW]), page: 2, total_pages: 3 } });
    render(<PatientsPage />);
    await screen.findByRole('rowheader', { name: 'Ava Bennett' });
    // the first /patients request (the role gate asks /auth/me before it)
    const first = new URL(String(fetchMock.mock.calls.find(c => String(c[0]).includes('/patients'))![0]));
    expect(first.searchParams.get('archetype')).toBe('poor');
    expect(first.searchParams.get('sort_by')).toBe('age');
    expect(first.searchParams.get('sort_dir')).toBe('desc');
    expect(first.searchParams.get('page')).toBe('2');

    fireEvent.change(screen.getByRole('textbox', { name: /search patients/i }), { target: { value: 'Ava' } });
    await waitFor(() => expect(window.location.search).toBe('?group=poor&sort=age&dir=desc'));
    expect(window.location.href).not.toContain('Ava');
  });

  it('ignores values in the URL that the API does not accept', async () => {
    window.history.replaceState(null, '', '/dashboard/patients?sort=ssn&dir=sideways&page=-4&group=x');
    const fetchMock = stubFetch({ '/auth/me': meFor('physician'), '/patients': list([ROW]) });
    render(<PatientsPage />);
    await screen.findByRole('rowheader', { name: 'Ava Bennett' });
    // the first /patients request (the role gate asks /auth/me before it)
    const first = new URL(String(fetchMock.mock.calls.find(c => String(c[0]).includes('/patients'))![0]));
    expect(first.searchParams.get('sort_by')).toBe('last_name');
    expect(first.searchParams.get('sort_dir')).toBe('asc');
    expect(first.searchParams.get('page')).toBe('1');
    expect(first.searchParams.get('archetype')).toBeNull();
  });

  it('shows no risk column when the server sends no risk (clinical roles), and a table with a caption', async () => {
    stubFetch({ '/patients': list([ROW]) });
    const { container } = render(<PatientsPage />);
    const table = await screen.findByRole('table');
    expect(within(table).queryByRole('columnheader', { name: 'Top model risk' })).toBeNull();
    expect(table.querySelector('caption')?.textContent).toMatch(/sorted by name ascending/);
    expect(within(table).getByRole('link', { name: 'Ava Bennett' }).getAttribute('href')).toBe('/patient/pt-1');
    await expectNoAxeViolations(container);
  });

  it('shows the de-identified admin list with MRN, a Hidden name and the risk as words', async () => {
    const admin = { mrn: 'PC-9', age: 70, gender: 'M', bmi: 25, adherence_archetype: 'good',
      risk_scores: { er_visit_30d: 0.82 }, risk_calibrated: { er_visit_30d: true } };
    stubFetch({ '/patients': list([admin]) });
    render(<PatientsPage />);
    await screen.findByRole('rowheader', { name: 'PC-9' });
    expect(screen.getByRole('cell', { name: 'Hidden' })).toBeTruthy();
    expect(screen.getByText('High risk')).toBeTruthy();
  });

  it('offers to clear the filters when nothing matches, and a retry when the list fails', async () => {
    window.history.replaceState(null, '', '/dashboard/patients?group=erratic');
    stubFetch({ '/patients': list([]) });
    render(<PatientsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Clear filters' }));
    await waitFor(() => expect(window.location.search).toBe(''));

  });

  it('says what broke and offers a retry when the list fails', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('boom', { status: 500 })));
    render(<PatientsPage />);
    expect(await screen.findByText('The patient list could not be loaded.')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeTruthy();
  });
});

describe('patient record', () => {
  const DETAIL = {
    ...ROW, visibility: 'clinical_full', sdoh_risk_factors: ['food_insecurity'], diagnoses: [], medications: [],
    adherence_summary: [], recent_adherence: [], encounters: [], labs: [], vitals: [],
    predictions: { status: 'insufficient_data', reason: 'Fewer than 30 days of dose events.' },
  };

  async function openRecord(role: string, detail: unknown) {
    signIn(role);
    stubResizeObserver();
    const fetchMock = stubFetch({ '/auth/me': meFor(role), '/patients/pt-1': detail });
    let utils: ReturnType<typeof render>;
    await act(async () => {
      utils = render(<Suspense fallback={null}><PatientDetailPage params={Promise.resolve({ id: 'pt-1' })} /></Suspense>);
    });
    await screen.findByRole('heading', { level: 1 });
    return { fetchMock, ...utils! };
  }

  it('pins name, age, sex and allergies for a physician, without the MRN', async () => {
    await openRecord('physician', DETAIL);
    const strip = screen.getByRole('region', { name: 'Patient' });
    expect(within(strip).getByRole('heading', { level: 1, name: 'Ava Bennett' })).toBeTruthy();
    expect(strip.textContent).toContain('72 years');
    expect(strip.textContent).toContain('Female');
    expect(strip.textContent).toContain('AllergiesNot recorded');
    expect(strip.textContent).not.toContain('PC-1');
  });

  it('shows "Not enough data yet" only for a patient the models cannot score', async () => {
    await openRecord('physician', DETAIL);
    await waitFor(() => expect(screen.getByRole('tab', { name: 'Risk predictions' })).toBeTruthy());
    fireEvent.click(screen.getByRole('tab', { name: 'Risk predictions' }));
    expect(screen.getByText('Not enough data yet')).toBeTruthy();
    expect(screen.getByText('Fewer than 30 days of dose events.')).toBeTruthy();
  });

  it('gives the de-identified admin the MRN and "Hidden", no allergies, and no follow-up or explain actions', async () => {
    const admin = { mrn: 'PC-1', age: 72, gender: 'F', bmi: 31.2, adherence_archetype: 'poor', visibility: 'deidentified',
      predictions: { er_visit_30d: { probability: 0.82, risk_level: 'high', calibrated: true, threshold: 0.5, flagged: true } } };
    await openRecord('admin', admin);
    const strip = screen.getByRole('region', { name: 'Patient' });
    expect(strip.textContent).toContain('NameHidden');
    expect(strip.textContent).toContain('MRNPC-1');
    expect(strip.textContent).not.toContain('Allergies');
    await waitFor(() => expect(screen.getByRole('tab', { name: 'Risk predictions' })).toBeTruthy());
    fireEvent.click(screen.getByRole('tab', { name: 'Risk predictions' }));
    expect(screen.getByText('High risk')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /follow-up/i })).toBeNull();
    expect(screen.queryByRole('button', { name: /explain/i })).toBeNull();
    // sections the admin's view does not carry are left out, not shown empty
    expect(screen.queryByRole('tab', { name: 'Labs and vitals' })).toBeNull();
    expect(screen.queryByText('Diagnoses')).toBeNull();
  });

  it('shows the top 5 factors in plain words with their percent share (FR-3.4.4)', async () => {
    const factors = [
      { feature: 'avg_sbp', label: 'Average systolic blood pressure', shap_value: 0.4, direction: 'raises', contribution_pct: 40 },
      { feature: 'adherence_rate_90d', label: 'Doses taken in the last 90 days', shap_value: -0.25, direction: 'lowers', contribution_pct: 25 },
      { feature: 'age', label: 'Age', shap_value: 0.15, direction: 'raises', contribution_pct: 15 },
      { feature: 'bmi', label: 'Body mass index (BMI)', shap_value: 0.12, direction: 'raises', contribution_pct: 12 },
      { feature: 'avg_hr', label: 'Average heart rate', shap_value: -0.08, direction: 'lowers', contribution_pct: 8 },
    ];
    const predictions = { er_visit_30d: { probability: 0.3, risk_level: 'high', calibrated: true, threshold: 0.1,
      flagged: true, top_features: factors.map(({ feature, shap_value }) => ({ feature, shap_value })),
      explanation: { factors, basis: 'share of the absolute SHAP values of the top 5 factors', top5_share_of_all_pct: 87.5 } } };
    await openRecord('physician', { ...DETAIL, predictions });
    await waitFor(() => expect(screen.getByRole('tab', { name: 'Risk predictions' })).toBeTruthy());
    fireEvent.click(screen.getByRole('tab', { name: 'Risk predictions' }));
    const table = screen.getByRole('table', { name: /top 5 factors behind the/i });
    const rows = within(table).getAllByRole('rowheader').map(r => r.textContent);
    expect(rows).toEqual(['Average systolic blood pressure', 'Doses taken in the last 90 days', 'Age',
      'Body mass index (BMI)', 'Average heart rate']);
    expect(within(table).getByRole('columnheader', { name: 'Share' })).toBeTruthy();
    expect(table.textContent).toContain('40%');
    expect(table.textContent).toContain('Lowers risk');
    expect(screen.getByText(/Average systolic blood pressure \(40%\), Doses taken in the last 90 days \(25%\)/)).toBeTruthy();
    expect(screen.getByText(/carry 87.5% of the/)).toBeTruthy();
  });

  it('names each factor in the words of the narrative when the API sends them, the same words the template uses', async () => {
    const factors = [
      { feature: 'adherence_rate_90d', label: 'Doses taken in the last 90 days',
        narrative_label: 'Recent adherence (last 90 days)', shap_value: -0.5, direction: 'lowers', contribution_pct: 50 },
      { feature: 'insurance_medicaid', label: 'Medicaid insurance', narrative_label: 'Medicaid', shap_value: 0.3,
        direction: 'raises', contribution_pct: 30 },
      { feature: 'age', label: 'Age', narrative_label: 'Age', shap_value: 0.2, direction: 'raises', contribution_pct: 20 },
    ];
    const predictions = { er_visit_30d: { probability: 0.3, risk_level: 'high', calibrated: true, threshold: 0.1,
      flagged: true, top_features: factors.map(({ feature, shap_value }) => ({ feature, shap_value })),
      explanation: { factors, basis: 'share of the absolute SHAP values of the top 5 factors', top5_share_of_all_pct: 90 } } };
    await openRecord('physician', { ...DETAIL, predictions });
    await waitFor(() => expect(screen.getByRole('tab', { name: 'Risk predictions' })).toBeTruthy());
    fireEvent.click(screen.getByRole('tab', { name: 'Risk predictions' }));
    const table = screen.getByRole('table', { name: /top 3 factors behind the/i });
    const rows = within(table).getAllByRole('rowheader').map(r => r.textContent);
    expect(rows).toEqual(['Recent adherence (last 90 days)', 'Medicaid', 'Age']);
    expect(screen.getByText(/Recent adherence \(last 90 days\) \(50%\), Medicaid \(30%\), Age \(20%\)/)).toBeTruthy();
    expect(screen.queryByText(/Doses taken in the last 90 days/)).toBeNull();
  });

  it('shows how often held-out patients with similar scores had the outcome (FR-3.1.3)', async () => {
    const predictions = { er_visit_30d: { probability: 0.33, risk_level: 'low', calibrated: true, threshold: 0.077,
      flagged: true, top_features: [], interval: { available: true, level: 0.95, observed_rate: 0.3111, low: 0.2475,
        high: 0.3827, n: 180, bin: '0.3-0.4', method: 'Wilson' } },
      care_need_30d: { probability: 0.95, risk_level: 'high', calibrated: true, top_features: [],
        interval: { available: false, reason: 'too few similar patients (fewer than 30 held-out patients scored 0.8 to 1.0)' } },
      care_need_90d: { probability: 0.4, risk_level: 'moderate', calibrated: false, top_features: [],
        interval: { available: false, reason: 'uncalibrated score' } } };
    await openRecord('physician', { ...DETAIL, predictions });
    await waitFor(() => expect(screen.getByRole('tab', { name: 'Risk predictions' })).toBeTruthy());
    fireEvent.click(screen.getByRole('tab', { name: 'Risk predictions' }));
    expect(screen.getAllByText('Patients with similar scores').length).toBe(2);
    expect(screen.getByText(/31% had the outcome/).textContent).toBe('31% had the outcome (95%: 25-38%, n=180)');
    expect(screen.getByText(/^Too few similar patients/)).toBeTruthy();
    expect(screen.queryByText(/uncalibrated score/i)).toBeNull();
  });

  it('shows the calibrated range next to the similar-patients interval, or why there is none (FR-3.1.3)', async () => {
    const predictions = { er_visit_30d: { probability: 0.18, risk_level: 'low', calibrated: true, top_features: [],
      calibrated_range: { available: true, p0: 0.1534, p1: 0.2216, width: 0.0682, n_calibration: 1000, method: 'm' } },
      care_need_30d: { probability: 0.2, risk_level: 'low', calibrated: true, top_features: [],
        calibrated_range: { available: false, p0: null, p1: null,
          reason: 'this model was trained before calibrated ranges were stored; the next retrain adds them' } },
      care_need_90d: { probability: 0.4, risk_level: 'moderate', calibrated: false, top_features: [],
        calibrated_range: { available: false, p0: null, p1: null, reason: 'uncalibrated score' } } };
    await openRecord('physician', { ...DETAIL, predictions });
    await waitFor(() => expect(screen.getByRole('tab', { name: 'Risk predictions' })).toBeTruthy());
    fireEvent.click(screen.getByRole('tab', { name: 'Risk predictions' }));
    expect(screen.getAllByText('Calibrated range').length).toBe(2);
    expect(screen.getByText(/^15\.3 to/).textContent).toMatch(/^15\.3 to 22\.2% \(from the calibration data; the risk above/);
    expect(screen.getByText(/^This model was trained before calibrated ranges were stored/)).toBeTruthy();
    expect(screen.queryByText(/uncalibrated score/i)).toBeNull();
    expect(screen.queryByText(/confidence interval/i)).toBeNull();
  });

  it('shows units and an above-threshold word on vitals', async () => {
    const vitals = [{ vital_id: 'v1', vital_date: '2026-11-01', systolic_bp: 152, diastolic_bp: 90, heart_rate: 71,
      temperature: 98.6, spo2: 97, weight_lbs: 180.4 }];
    await openRecord('physician', { ...DETAIL, vitals });
    await waitFor(() => expect(screen.getByRole('tab', { name: 'Labs and vitals' })).toBeTruthy());
    fireEvent.click(screen.getByRole('tab', { name: 'Labs and vitals' }));
    const table = screen.getByRole('table', { name: /recent vitals/i });
    expect(table.textContent).toContain('152 mmHg');
    expect(table.textContent).toContain('Above 140');
    expect(table.textContent).toContain('98.6 °F');
    expect(screen.getByText('No lab results on file for this patient.')).toBeTruthy();
  });
});

describe('care team list', () => {
  it('loads one patient risk on request and shows it as words', async () => {
    stubFetch({
      '/patients': list([ROW]),
      '/patients/pt-1': { predictions: { er_visit_30d: { probability: 0.46, risk_level: 'moderate', calibrated: true } } },
    });
    const { container } = render(<CareTeamHome me={meFor('physician')} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Show top risk for Ava Bennett' }));
    expect(await screen.findByText('Moderate risk')).toBeTruthy();
    await expectNoAxeViolations(container);
  });

  it('gives nurses no risk column', async () => {
    stubFetch({ '/patients': list([ROW]) });
    render(<CareTeamHome me={meFor('nurse')} />);
    await screen.findByRole('rowheader', { name: 'Ava Bennett' });
    expect(screen.queryByRole('columnheader', { name: 'Top model risk' })).toBeNull();
  });
});

describe('dashboard', () => {
  it('shows a retry after a failure and the figures with units after it', async () => {
    signIn('physician');
    let fail = true;
    const fetchMock = vi.fn(async () => (fail ? new Response('down', { status: 500 }) : new Response(JSON.stringify({
      total_patients: 1200, avg_age: 61.4, er_visits_30d: 31, pending_recommendations: 4, by_archetype: { good: 900, poor: 300 },
    }), { status: 200, headers: { 'Content-Type': 'application/json' } })));
    vi.stubGlobal('fetch', fetchMock);
    render(<DashboardPage />);
    const retry = await screen.findByRole('button', { name: 'Try again' });
    fail = false;
    fireEvent.click(retry);
    expect(await screen.findByText('61.4 years')).toBeTruthy();
    expect(screen.getByRole('cell', { name: '75.0%' })).toBeTruthy();
    expect(calls(fetchMock as any).filter(c => c.path === '/stats')).toHaveLength(2);
  });
});

describe('patients list, signed out', () => {
  it('sends a signed-out visitor to sign-in before asking the API for anything', async () => {
    localStorage.clear();
    const replace = vi.fn();
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);
    Object.defineProperty(window, 'location', { value: { ...window.location, replace }, writable: true });
    const { default: PatientsPage } = await import('../app/dashboard/patients/page');
    render(<PatientsPage />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith('/'));
    expect(fetchSpy).not.toHaveBeenCalled();
    vi.unstubAllGlobals();
  });
});

describe('dose answers checked against refills', () => {
  const MIXED = {
    label: 'mixed', reliability: 0.462, interval: [0.211, 0.727], checks: 7, checks_confirmed: 4,
    checks_contradicted: 3, claimed_adherence_pct: 91.2, refill_adherence_pct: 74.5, effective_adherence_pct: 78,
    missing: [], er_reason: 'ER visit on 2026-10-03 (chest pain) after lisinopril was reported taken.',
  };

  it('shows effective, reported and refill adherence, the label in words and the ER reason', async () => {
    const { container } = render(<ClaimCheck check={MIXED} />);
    expect(screen.getByText('78.0%')).toBeTruthy();
    expect(screen.getByText('91.2%')).toBeTruthy();
    expect(screen.getByText('74.5%')).toBeTruthy();
    expect(screen.getByText('Mixed')).toBeTruthy();
    expect(screen.getByText(/likely between 21% and 73%/)).toBeTruthy();
    expect(screen.getByTestId('claim-er-reason').textContent).toContain('ER visit on 2026-10-03 (chest pain)');
    await expectNoAxeViolations(container);
  });

  it('says Not enough data and what is missing for a sparse patient', () => {
    render(<ClaimCheck check={{ ...MIXED, label: 'not_enough_data', er_reason: null, refill_adherence_pct: null,
      effective_adherence_pct: null, checks: 0, checks_confirmed: 0, checks_contradicted: 0,
      missing: ['No pharmacy refills on record yet, so dose answers cannot be checked against supply.'] }} />);
    expect(screen.getByText('Not enough data')).toBeTruthy();
    expect(screen.getByText(/No pharmacy refills on record yet/)).toBeTruthy();
    expect(screen.getByText('No refills to check against yet')).toBeTruthy();
    expect(screen.queryByTestId('claim-er-reason')).toBeNull();
  });

  it('shows the empty and the failed states', () => {
    const { unmount } = render(<ClaimCheck check={null} />);
    expect(screen.getByText('No dose answers or refills to check yet.')).toBeTruthy();
    unmount();
    render(<ClaimCheck check={{ error: 'Claim check unavailable' }} />);
    expect(screen.getByText('The check of dose answers could not be loaded.')).toBeTruthy();
  });
});

describe('record a visit', () => {
  it('asks for a reason instead of disabling the button, then posts the visit', async () => {
    signIn('physician');
    const fetchMock = stubFetch({ '/patients/p-1/encounters': { encounter_id: 'e-1', status: 'recorded' } });
    let saved = 0;
    const view = render(<RecordVisitDialog open onClose={() => {}} onSaved={() => { saved += 1; }} patientId="p-1" />);
    const dialog = screen.getByRole('dialog', { name: 'Record a visit' });
    const save = within(dialog).getByRole('button', { name: 'Save visit' }) as HTMLButtonElement;
    expect(save.disabled).toBe(false);
    fireEvent.click(save);
    expect(await within(dialog).findByRole('alert')).toBeTruthy();
    expect(within(dialog).getAllByText('Enter the reason for the visit, for example chest pain').length).toBe(2);
    expect(within(dialog).getByLabelText(/Reason for the visit/).getAttribute('aria-invalid')).toBe('true');
    await expectNoAxeViolations(dialog);

    fireEvent.change(within(dialog).getByLabelText(/Reason for the visit/), { target: { value: 'Chest pain' } });
    fireEvent.click(save);
    await waitFor(() => expect(saved).toBe(1));
    const [post] = calls(fetchMock);
    expect(post.path).toBe('/patients/p-1/encounters');
    expect(post.body).toMatchObject({ encounter_type: 'er', reason: 'Chest pain' });
  });

  it('refuses a date in the future', async () => {
    const view = render(<RecordVisitDialog open onClose={() => {}} onSaved={() => {}} patientId="p-1" />);
    fireEvent.change(screen.getByLabelText('Year'), { target: { value: String(new Date().getFullYear() + 1) } });
    fireEvent.change(screen.getByLabelText(/Reason for the visit/), { target: { value: 'Chest pain' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save visit' }));
    expect((await screen.findAllByText('The visit date cannot be in the future')).length).toBe(2);
    view.unmount();
  });
});
