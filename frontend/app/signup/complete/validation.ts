// Mirrors backend/app/services/signup_profile.py. Every profile field is optional; the server checks again.
// The page enters the date of birth as day, month and year boxes, so its message gives that format.
export const NAME_MAX = 50;
export const MAX_AGE = 120;
export const VISIT_DAYS_AHEAD = 365;
export const VISIT_TYPES: { value: string; label: string }[] = [
  { value: 'primary_care', label: 'Primary care' },
  { value: 'specialist', label: 'Specialist' },
  { value: 'telehealth', label: 'Telehealth' },
  { value: 'urgent_care', label: 'Urgent care' },
  { value: 'other', label: 'Other' },
];

export const ALLERGIES_MAX = 10;
export const ALLERGY_MAX_LEN = 100;

export type Profile = {
  first_name: string; last_name: string; date_of_birth: string; phone: string; visit_type: string; visit_date: string;
  allergies: string;
};
export const EMPTY_PROFILE: Profile = {
  first_name: '', last_name: '', date_of_birth: '', phone: '', visit_type: '', visit_date: '', allergies: '',
};

const NAME = /^[A-Za-z][A-Za-z '\-]*$/;
const PHONE = /^\+?\d{7,15}$/;
const ALLERGY = /^[A-Za-z0-9][A-Za-z0-9 '\-()/.]*$/;

function parseDate(v: string): Date | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(v)) return null;
  const [y, m, d] = v.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  return dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d ? dt : null;
}

function isoToday(today: Date): Date {
  return new Date(Date.UTC(today.getFullYear(), today.getMonth(), today.getDate()));
}

function ageOn(dob: Date, today: Date): number {
  const before = today.getUTCMonth() < dob.getUTCMonth()
    || (today.getUTCMonth() === dob.getUTCMonth() && today.getUTCDate() < dob.getUTCDate());
  return today.getUTCFullYear() - dob.getUTCFullYear() - (before ? 1 : 0);
}

function checkName(v: string, label: string): string | null {
  const value = v.trim().split(/\s+/).join(' ');
  if (!value) return null;
  if (value.length > NAME_MAX) return `${label} must be 1 to ${NAME_MAX} characters.`;
  if (!NAME.test(value)) return `${label} can use letters, spaces, hyphens and apostrophes only.`;
  return null;
}

export function validateProfile(p: Profile, now: Date = new Date()): Record<string, string> {
  const errors: Record<string, string> = {};
  const today = isoToday(now);
  const first = checkName(p.first_name, 'First name');
  if (first) errors.first_name = first;
  const last = checkName(p.last_name, 'Last name');
  if (last) errors.last_name = last;

  const dobRaw = p.date_of_birth.trim();
  if (dobRaw) {
    const dob = parseDate(dobRaw);
    if (!dob) errors.date_of_birth = 'Enter a real date of birth, for example 27 3 1980.';
    else if (dob > today) errors.date_of_birth = 'Date of birth cannot be in the future.';
    else if (ageOn(dob, today) > MAX_AGE) errors.date_of_birth = `Age must be 0 to ${MAX_AGE} years.`;
  }

  const phone = p.phone.trim();
  if (phone && !PHONE.test(phone)) errors.phone = 'Use 7 to 15 digits, with an optional leading +.';

  const type = p.visit_type.trim();
  if (type && !VISIT_TYPES.some(t => t.value === type)) errors.visit_type = 'Choose a visit type from the list.';
  const dateRaw = p.visit_date.trim();
  if (dateRaw) {
    const vd = parseDate(dateRaw);
    const latest = new Date(today.getTime() + VISIT_DAYS_AHEAD * 86400000);
    if (!vd) errors.visit_date = 'Enter a real date (YYYY-MM-DD).';
    else if (vd < today) errors.visit_date = 'The visit date cannot be in the past.';
    else if (vd > latest) errors.visit_date = `The visit date must be within ${VISIT_DAYS_AHEAD} days.`;
  }
  if (dateRaw && !type && !errors.visit_date) errors.visit_type = 'Choose a visit type for this date.';
  if (type && !dateRaw && !errors.visit_date) errors.visit_date = 'Enter the visit date for this visit type.';

  // comma separated substances, each like the allergy form (backend/app/data/models_allergies.py clean_text)
  const parts = p.allergies.split(',').map(a => a.trim().split(/\s+/).join(' ')).filter(Boolean);
  if (parts.some(a => !ALLERGY.test(a))) errors.allergies = "Allergies can use letters, numbers, spaces and - ' ( ) / . only.";
  else if (parts.length > ALLERGIES_MAX) errors.allergies = `List at most ${ALLERGIES_MAX} allergies, separated by commas.`;
  else if (parts.some(a => a.length > ALLERGY_MAX_LEN)) errors.allergies = `Each allergy must be at most ${ALLERGY_MAX_LEN} characters.`;
  return errors;
}
