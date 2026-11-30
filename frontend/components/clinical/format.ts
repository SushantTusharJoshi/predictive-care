// Display helpers for the clinician pages (patient list, patient detail, care team, dashboard).

export function pretty(s: string | null | undefined): string {
  return (s || '').replace(/_/g, ' ');
}

// First letter upper case, the rest as given ("type 2 diabetes" -> "Type 2 diabetes").
export function sentence(s: string | null | undefined): string {
  const t = pretty(s);
  return t ? t.charAt(0).toUpperCase() + t.slice(1) : '';
}

const SEX: Record<string, string> = { f: 'Female', m: 'Male', female: 'Female', male: 'Male' };

export function sexLabel(g: string | null | undefined): string {
  if (!g) return '-';
  return SEX[g.toLowerCase()] || sentence(g);
}

// A date-only value ("2026-11-12") as "Nov 12, 2026". Read in UTC so the day never shifts.
export function formatDate(d: string | null | undefined): string {
  if (!d) return '-';
  const date = new Date(d.length === 10 ? `${d}T00:00:00Z` : d);
  if (Number.isNaN(date.getTime())) return d;
  return date.toLocaleDateString('en-US', { timeZone: 'UTC', month: 'short', day: 'numeric', year: 'numeric' });
}

// The time a page loaded its data, for "Loaded at 10:42 AM".
export function formatTime(d: Date): string {
  return d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
}

export function num(v: unknown, digits = 0): string {
  if (v === null || v === undefined || v === '' || !Number.isFinite(Number(v))) return '-';
  return Number(v).toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

// A value with its unit, or "-" when there is no value.
export function withUnit(v: unknown, unit: string, digits = 0): string {
  const n = num(v, digits);
  return n === '-' ? n : `${n} ${unit}`;
}

// A model target such as "er_visit_30d" as "ER visit within 30 days".
export function targetLabel(t: string | null | undefined): string {
  const words = pretty(t).replace(/\ber\b/gi, 'ER').replace(/\b(\d+)d$/, 'within $1 days');
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : '';
}

// A model feature such as "er_visits_365d" as "ER visits, last 365 days".
export function featureLabel(f: string | null | undefined): string {
  const words = pretty(f).replace(/\b(er|bmi|sdoh|hr|sbp|dbp)\b/gi, m => m.toUpperCase())
    .replace(/\s(\d+)d$/, ', last $1 days');
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : '';
}

// Mirrors clean_text in backend/app/data/models_allergies.py.
const TEXT = /^[A-Za-z0-9][A-Za-z0-9 '\-()/.,]*$/;
export function checkAllergyText(v: string, label: string, max: number): string | null {
  const value = v.trim().split(/\s+/).join(' ');
  if (!value) return null;
  if (value.length > max) return `${label} must be ${max} characters or fewer.`;
  if (!TEXT.test(value)) return `${label} can use letters, numbers, spaces and - ' ( ) / . , only.`;
  return null;
}
