// The admin works on de-identified data: patients appear by MRN, and a name, date of birth or contact detail
// always reads as the same word, so the admin can tell the field exists without ever seeing it. (The
// "De-identified view" banner itself is part of the app shell.)
export const HIDDEN = 'Hidden';

export function Hidden() {
  return <span className="ui-text-muted">{HIDDEN}</span>;
}
