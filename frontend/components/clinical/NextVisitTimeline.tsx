'use client';
import { Badge, Card, EmptyState, type Tone } from '../ui';
import { formatDate, sentence } from './format';

// FR-3.3.1: the patient's next visits in date order, from upcoming_visits on GET /patients/{id} (the server sends it
// only to roles that see visits). Scheduled: a booked date, or a visit the patient entered at sign-up. Recommended:
// approved or modified by a clinician, not booked yet. Pending: waiting for a clinician's decision. A booked date before
// today is a past visit and is left out; a recommended or pending window stays, even when it has passed. Read only.

type Visit = { recommendation_id?: string | null; visit_type?: string | null; window_start?: string | null;
  window_end?: string | null; status?: string | null; visit_date?: string | null };

type Kind = { label: string; tone: Tone };
const SCHEDULED: Kind = { label: 'Scheduled', tone: 'success' };
const RECOMMENDED: Kind = { label: 'Recommended, not booked yet', tone: 'info' };
const PENDING: Kind = { label: 'Pending clinician approval', tone: 'warning' };

export function visitKind(v: Visit): Kind | null {
  if (v.visit_date) return SCHEDULED;
  if (v.status === 'approved' || v.status === 'modified') return RECOMMENDED;
  if (v.status === 'pending') return PENDING;
  return null;
}

// The date a visit sits at on the timeline: the booked date, else the start of its window
export function visitDate(v: Visit): string | null {
  return v.visit_date || v.window_start || null;
}

// Today as YYYY-MM-DD in the browser's own time zone
export function localToday(now: Date = new Date()): string {
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
}

export function timeline(visits: Visit[], today: string = localToday()): (Visit & { kind: Kind; at: string | null })[] {
  return visits
    .filter(v => !(v.visit_date && v.visit_date < today))
    .map(v => ({ ...v, kind: visitKind(v), at: visitDate(v) }))
    .filter((v): v is Visit & { kind: Kind; at: string | null } => v.kind !== null)
    .sort((a, b) => (a.at === b.at ? 0 : a.at === null ? 1 : b.at === null ? -1 : a.at < b.at ? -1 : 1));
}

export function NextVisitTimeline({ visits }: { visits: Visit[] }) {
  const items = timeline(visits || []);
  return (
    <Card title="Next visits" titleAs="h2"
      description="Scheduled, recommended and pending visits, earliest first. Nothing here books a visit.">
      {items.length === 0 ? (
        <EmptyState icon="calendar" title="No upcoming visits"
          description="No visit is scheduled, recommended or waiting for approval." />
      ) : (
        <ol className="cl-timeline" aria-label="Next visits, earliest first">
          {items.map((v, i) => (
            <li key={v.recommendation_id || `${v.at}-${i}`} className="cl-timeline-item">
              <span className="ui-tabular">{v.at ? formatDate(v.at) : 'Date not set'}</span>{' '}
              <span>{sentence(v.visit_type) || 'Visit'}</span>{' '}
              <Badge tone={v.kind.tone}>{v.kind.label}</Badge>
              {!v.visit_date && v.window_start && v.window_end && (
                <span className="ui-text-secondary ui-text-sm">
                  {' '}Window {formatDate(v.window_start)} to {formatDate(v.window_end)}
                </span>
              )}
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}
