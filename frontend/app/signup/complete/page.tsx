'use client';
import { useEffect, useState } from 'react';
import { apiBase, login as storeLogin } from '../../../lib/api';
import { homeFor } from '../../../lib/roles';
import { resetMe } from '../../../lib/session';
import {
  Alert, Button, ButtonLink, DateInput, datePartsToIso, EMPTY_DATE, ErrorSummary, errorFor, Field, Fieldset, Input,
  Select, type DateParts, type FormError,
} from '../../../components/ui';
import {
  clearToken, MIN_PASSWORD_LEN, onboardingCall, PATIENT_HOME_PATH, PORTAL_LOGIN_PATH, readToken, SignupShell,
} from '../shared';
import { EMPTY_PROFILE, type Profile, validateProfile, VISIT_TYPES } from './validation';

// Step 3: set the password for the new patient login, plus optional name, date of birth, phone, allergies and
// an upcoming visit. The API creates a new patient record with only these values (nothing is prefilled)
// and returns its MRN and the login username (the verified email). The page then signs the patient in
// with that username and password, so the button opens the portal's patient home (/portal/patient).
async function signIn(username: string, password: string): Promise<string | null> {
  try {
    const r = await fetch(`${apiBase()}/auth/login`, {
      method: 'POST', cache: 'no-store', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username, password }),
    });
    if (!r.ok) return null;
    const res = await r.json();
    storeLogin(res.token, res.role, res.name, !!res.demo);
    resetMe();
    return homeFor(res.role);
  } catch {
    return null;
  }
}
// Only the fields the person filled in are sent.
function filled(p: Profile): Partial<Profile> {
  return Object.fromEntries(Object.entries(p).filter(([, v]) => v.trim() !== '')) as Partial<Profile>;
}

const PASSWORD = 'signup-password';
const CONFIRM = 'signup-confirm';
// The control each profile error links to; the date of birth links to its day box.
const fieldId = (key: string) => (key === 'date_of_birth' ? 'signup-date_of_birth-day' : `signup-${key}`);
// Form order, so the error summary lists problems top to bottom.
const ORDER = ['first_name', 'last_name', 'date_of_birth', 'phone', 'allergies', 'visit_type', 'visit_date'];
const DOB_PARTS = 'Enter a day, a month and a 4-digit year, for example 27 3 1980.';

function profileErrors(errs: Record<string, string>): FormError[] {
  return Object.entries(errs)
    .sort(([a], [b]) => ORDER.indexOf(a) - ORDER.indexOf(b))
    .map(([key, message]) => ({ field: fieldId(key), message }));
}

export default function CompletePage() {
  const [token, setToken] = useState<string | null>(null);
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [profile, setProfile] = useState<Profile>(EMPTY_PROFILE);
  const [dob, setDob] = useState<DateParts>(EMPTY_DATE);
  const [errors, setErrors] = useState<FormError[]>([]);
  const [attempt, setAttempt] = useState(0);
  const [loading, setLoading] = useState(false);
  const [mrn, setMrn] = useState('');
  const [expired, setExpired] = useState(false);
  const [home, setHome] = useState<string | null>(null);
  const [allergiesSaved, setAllergiesSaved] = useState(true);

  useEffect(() => { setToken(readToken()); }, []);

  function fail(next: FormError[]) {
    setErrors(next);
    setAttempt(a => a + 1);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const found: FormError[] = [];
    if (password.length < MIN_PASSWORD_LEN) {
      found.push({ field: PASSWORD, message: `Use at least ${MIN_PASSWORD_LEN} characters.` });
    } else if (new TextEncoder().encode(password).length > 72) {
      found.push({ field: PASSWORD, message: 'Use at most 72 characters.' });
    } else if (password !== confirm) {
      found.push({ field: CONFIRM, message: 'The passwords do not match.' });
    }
    const dobIso = datePartsToIso(dob);
    const full: Profile = { ...profile, date_of_birth: dobIso ?? '' };
    const errs = validateProfile(full);
    if (dobIso === null) errs.date_of_birth = DOB_PARTS;
    found.push(...profileErrors(errs));
    if (found.length) { fail(found); return; }

    setLoading(true);
    setErrors([]);
    const { status, body } = await onboardingCall('/complete', {
      method: 'POST', body: JSON.stringify({ token, password, ...filled(full) }),
    });
    setLoading(false);
    if (status === 200 && body.mrn) {
      clearToken();
      setHome(body.username ? await signIn(body.username, password) : null);
      setAllergiesSaved(body.allergies_saved !== false);
      setMrn(body.mrn);
    } else if (status === 400) {
      clearToken();
      setExpired(true);
    } else if (status === 422 && body.errors) {
      fail(profileErrors(body.errors));
    } else if (status === 422) {
      fail([{ field: PASSWORD, message: `Choose a password of ${MIN_PASSWORD_LEN} to 72 characters.` }]);
    } else {
      fail([{ message: 'Sign-up is unavailable right now. Try again later.' }]);
    }
  }

  function text(key: 'first_name' | 'last_name' | 'phone', label: string, type: string, autoComplete: string,
    hint?: string) {
    return (
      <Field label={label} optional hint={hint} error={errorFor(errors, fieldId(key))}>
        <Input id={fieldId(key)} type={type} autoComplete={autoComplete} value={profile[key]}
          maxLength={key.endsWith('name') ? 50 : undefined}
          onChange={e => setProfile({ ...profile, [key]: e.target.value })} />
      </Field>
    );
  }

  if (mrn) {
    return (
      <SignupShell title="You are signed up">
        <p role="status">Your patient record is ready. Your medical record number:</p>
        <p className="ui-auth__value" data-testid="linked-mrn">MRN {mrn}</p>
        {!allergiesSaved && (
          <Alert tone="warning">Your allergies were not saved. Add them in your patient portal under My allergies.</Alert>
        )}
        <p className="ui-text-secondary">
          {home
            ? 'You are signed in. Next time, sign in with your email address and the password you just set.'
            : 'Sign in with your email address and the password you just set.'}
        </p>
        {home ? (
          <ButtonLink href={home || PATIENT_HOME_PATH} variant="primary" fullWidth>Open my patient portal</ButtonLink>
        ) : (
          <ButtonLink href={PORTAL_LOGIN_PATH} variant="primary" fullWidth>Go to patient portal login</ButtonLink>
        )}
      </SignupShell>
    );
  }

  // While the token is still being read (null, the first paint) the form shows already, so nothing moves when it
  // is there; only a missing token swaps the form for the start-again answer.
  if (token === '' || expired) {
    return (
      <SignupShell title="Finish sign-up">
        <Alert tone="danger">This sign-up link is invalid or has expired. Start again to get a new one.</Alert>
        <ButtonLink href="/signup" fullWidth>Start again</ButtonLink>
      </SignupShell>
    );
  }

  return (
    <SignupShell title="Set your password" lead="Your password is required. Everything under About you is optional.">
      {errors.length > 0 && <ErrorSummary errors={errors} focusKey={attempt} />}
      <form onSubmit={submit} aria-label="Set password" noValidate>
        <Field label="Password" hint={`At least ${MIN_PASSWORD_LEN} characters.`} error={errorFor(errors, PASSWORD)}>
          <Input id={PASSWORD} type="password" autoComplete="new-password" aria-required="true"
            value={password} onChange={e => setPassword(e.target.value)} />
        </Field>
        <Field label="Confirm password" error={errorFor(errors, CONFIRM)}>
          <Input id={CONFIRM} type="password" autoComplete="new-password" aria-required="true"
            value={confirm} onChange={e => setConfirm(e.target.value)} />
        </Field>
        <Fieldset legend="About you (all optional)">
          {text('first_name', 'First name', 'text', 'given-name')}
          {text('last_name', 'Last name', 'text', 'family-name')}
          <DateInput id="signup-date_of_birth" legend="Date of birth" optional autoCompletePrefix="bday"
            hint="For example, 27 3 1980." value={dob} onChange={setDob}
            error={errorFor(errors, fieldId('date_of_birth'))} />
          {text('phone', 'Phone', 'tel', 'tel', 'For example, +15551234567.')}
          <Field label="Allergies" optional error={errorFor(errors, fieldId('allergies'))}
            hint="Medicines, foods or materials you react to, separated by commas, for example penicillin, latex. Leave empty if you are not sure.">
            <Input id={fieldId('allergies')} type="text" autoComplete="off" value={profile.allergies} maxLength={1200}
              onChange={e => setProfile({ ...profile, allergies: e.target.value })} />
          </Field>
          <Fieldset legend="Upcoming visit (if any)">
            <Field label="Visit type" optional error={errorFor(errors, fieldId('visit_type'))}>
              <Select id={fieldId('visit_type')} value={profile.visit_type}
                onChange={e => setProfile({ ...profile, visit_type: e.target.value })}>
                <option value="">None</option>
                {VISIT_TYPES.map(t => <option key={t.value} value={t.value}>{t.label}</option>)}
              </Select>
            </Field>
            <Field label="Visit date" optional error={errorFor(errors, fieldId('visit_date'))}>
              <Input id={fieldId('visit_date')} type="date" autoComplete="off" value={profile.visit_date}
                onChange={e => setProfile({ ...profile, visit_date: e.target.value })} />
            </Field>
          </Fieldset>
        </Fieldset>
        <Button type="submit" variant="primary" fullWidth loading={loading} loadingText="Finishing...">
          Finish sign-up
        </Button>
      </form>
    </SignupShell>
  );
}
