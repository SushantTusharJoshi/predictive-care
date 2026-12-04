// Research seed (reliance): what a clinician saw before a decision, sent with the decision as two optional fields.
//
//   rationale_viewed  the clinician opened the plain-words explanation for this patient before deciding
//   decision_seconds  seconds from first opening the patient's risk card (or the queue row) to the decision
//
// Kept per patient in sessionStorage, so the explanation opened on the patient page still counts when the decision
// is made on the Approvals page in the same tab. A decision clears the patient's entry. The server stores both fields
// in the decision's audit row only (backend/app/services/reliance.py); they never feed retraining.

export const MAX_DECISION_SECONDS = 3600;   // backend/app/services/reliance.py MAX_DECISION_SECONDS
const PREFIX = 'pc.reliance.';

type Entry = { openedAt?: number; viewed?: boolean };
export type DecisionTiming = { rationale_viewed?: boolean; decision_seconds?: number };

function read(patientId: string): Entry {
  try {
    return JSON.parse(sessionStorage.getItem(PREFIX + patientId) || '{}') || {};
  } catch {
    return {};
  }
}

function write(patientId: string, entry: Entry) {
  try { sessionStorage.setItem(PREFIX + patientId, JSON.stringify(entry)); } catch { /* storage off: send nothing */ }
}

/** The patient's risk card or queue row is on screen. Only the first opening counts until a decision is sent. */
export function cardOpened(patientId?: string | null, now = Date.now()) {
  if (!patientId) return;
  const entry = read(patientId);
  if (entry.openedAt == null) write(patientId, { ...entry, openedAt: now });
}

/** The clinician opened the explanation for this patient. */
export function rationaleViewed(patientId?: string | null, now = Date.now()) {
  if (!patientId) return;
  const entry = read(patientId);
  write(patientId, { openedAt: entry.openedAt ?? now, viewed: true });
}

/** The two fields for a decision body. Nothing when the card was never seen; no seconds past the server's limit. */
export function decisionTiming(patientId?: string | null, now = Date.now()): DecisionTiming {
  if (!patientId) return {};
  const entry = read(patientId);
  if (entry.openedAt == null) return {};
  const seconds = Math.round((now - entry.openedAt) / 100) / 10;
  const out: DecisionTiming = { rationale_viewed: !!entry.viewed };
  if (seconds >= 0 && seconds <= MAX_DECISION_SECONDS) out.decision_seconds = seconds;
  return out;
}

/** After a decision is saved, the next decision on this patient starts a new measurement. */
export function decisionSent(patientId?: string | null) {
  if (!patientId) return;
  try { sessionStorage.removeItem(PREFIX + patientId); } catch { /* storage off */ }
}
