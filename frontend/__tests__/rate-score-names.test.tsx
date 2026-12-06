import { Suspense } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import PatientDetailPage from '../app/patient/[id]/page';
import { resetMe } from '../lib/session';
import { expectNoAxeViolations } from './helpers/axe';
import { meFor, signIn, stubFetch, stubResizeObserver } from './helpers/portal';

// FR-3.4.3 and FR-3.4.2 forms on a record with several risk cards: each "Rate this score" and "Override this score"
// card and each rating control has its own accessible name naming its target, so a screen reader never hears the
// same name for every target, and axe finds no repeated landmark name.

vi.mock('../components/Nav', () => ({ default: () => null }));

const TARGETS = ['er_visit_30d', 'care_need_30d', 'care_need_90d'];
const NAMES = ['ER visit within 30 days', 'Care need within 30 days', 'Care need within 90 days'];
const DETAIL = {
  patient_id: 'pt-1', first_name: 'Ava', last_name: 'Bennett', age: 72, gender: 'F', visibility: 'clinical_full',
  diagnoses: [], medications: [], adherence_summary: [], recent_adherence: [], encounters: [], labs: [], vitals: [],
  predictions: Object.fromEntries(TARGETS.map((t, i) => [t, {
    probability: 0.2 + i / 10, risk_level: 'moderate', calibrated: true, threshold: 0.5, flagged: false, top_features: [],
  }])),
};

async function open() {
  signIn('physician');
  stubResizeObserver();
  stubFetch({ '/auth/me': meFor('physician'), '/patients/pt-1': DETAIL });
  let utils: ReturnType<typeof render>;
  await act(async () => {
    utils = render(<Suspense fallback={null}><PatientDetailPage params={Promise.resolve({ id: 'pt-1' })} /></Suspense>);
  });
  await screen.findByRole('heading', { level: 1 });
  await waitFor(() => expect(screen.getByRole('tab', { name: 'Risk predictions' })).toBeTruthy());
  fireEvent.click(screen.getByRole('tab', { name: 'Risk predictions' }));
  await screen.findAllByText('Rate this score');
  return utils!;
}

beforeEach(() => resetMe());
afterEach(() => resetMe());

describe('rating and override names per target', () => {
  it('names each rating card and rating control after its target', async () => {
    await open();
    for (const name of NAMES) {
      expect(screen.getByRole('region', { name: `Rate this score: ${name}` })).toBeTruthy();
      expect(screen.getByRole('region', { name: `Override this score: ${name}` })).toBeTruthy();
      expect(screen.getByRole('combobox', { name: `How correct is this score? ${name}` })).toBeTruthy();
    }
    // getByRole above throws on two matches, so each name is unique; and no rating control is left with the bare label
    expect(screen.getAllByRole('combobox', { name: /^How correct is this score\?/ })).toHaveLength(TARGETS.length);
    expect(screen.queryByRole('combobox', { name: 'How correct is this score?' })).toBeNull();
    // the visible card titles stay as they were
    expect(screen.getAllByText('Rate this score')).toHaveLength(TARGETS.length);
    expect(screen.getAllByText('Override this score')).toHaveLength(TARGETS.length);
  });

  it('has no axe violations with three risk cards (no repeated landmark name)', async () => {
    const { container } = await open();
    await expectNoAxeViolations(container);
  });
});
