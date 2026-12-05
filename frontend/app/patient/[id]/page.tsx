'use client';
import { useState, useEffect, use, useCallback, useRef } from 'react';
import { useRouter } from 'next/navigation';
import Nav from '../../../components/Nav';
import { Alert, Badge, Button, ButtonLink, Cluster, PageContainer, PageHeader, Skeleton, Stack, Tabs } from '../../../components/ui';
import { IdentityStrip } from '../../../components/clinical/IdentityStrip';
import {
  AdherenceSection, LabsSection, LongitudinalSection, OverviewSection, PredictionsSection, RemindersSection,
  SimilarSection, TrustSection, type Lazy,
} from '../../../components/clinical/PatientSections';
import { formatTime } from '../../../components/clinical/format';
import { RecordVisitDialog } from '../../../components/clinical/RecordDialogs';
import { AllergiesCard } from '../../../components/clinical/Allergies';
import { NextVisitTimeline } from '../../../components/clinical/NextVisitTimeline';
import { WearablesSection, WEARABLE_ROLES } from '../../../components/clinical/Wearables';
import '../../../components/clinical/clinical.css';
import { RoleGate } from '../../../components/RoleDenied';
import { api, isForbidden } from '../../../lib/api';
import { can, homeFor, type Me } from '../../../lib/roles';
import { loadMe } from '../../../lib/session';
import { rationaleViewed } from '../../../lib/reliance';

// A tab's data, fetched the first time the tab opens; `retry` fetches again after a failure.
function useLazy(path: string) {
  const [state, setState] = useState<Lazy>({ status: 'idle' });
  const started = useRef(false);
  const load = useCallback((force = false) => {
    if (started.current && !force) return;
    started.current = true;
    setState({ status: 'loading' });
    api(path).then(data => setState({ status: 'ok', data })).catch(() => setState({ status: 'error' }));
  }, [path]);
  return { state, load, retry: () => load(true) };
}

function PatientDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [mounted, setMounted] = useState(false);
  const [patient, setPatient] = useState<any>(null);
  const [loadedAt, setLoadedAt] = useState<Date | null>(null);
  const [tab, setTab] = useState('overview');
  const [narrative, setNarrative] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [forbidden, setForbidden] = useState(false);
  const [failed, setFailed] = useState(false);
  const [me, setMe] = useState<Me | null>(null);
  const [recordingVisit, setRecordingVisit] = useState(false);
  const [visitSaved, setVisitSaved] = useState(false);
  const router = useRouter();
  const similar = useLazy(`/patients/${id}/similar`);
  const reminders = useLazy(`/patients/${id}/reminders`);
  const longitudinal = useLazy(`/patients/${id}/longitudinal`);
  const trust = useLazy(`/patients/${id}/trust-scores`);

  function loadPatient() {
    setLoading(true);
    setFailed(false);
    api(`/patients/${id}`).then(p => { setPatient(p); setLoadedAt(new Date()); setLoading(false); })
      .catch(err => { setForbidden(isForbidden(err)); setFailed(!isForbidden(err)); setLoading(false); });
  }

  useEffect(() => {
    setMounted(true);
    if (!localStorage.getItem('token')) { router.push('/'); return; }
    loadMe().then(setMe).catch(() => {});
    loadPatient();
  }, [id]);

  const backHref = me ? homeFor(me.role) : '/dashboard/patients';

  if (!mounted || loading) {
    return (
      <div>
        <Nav />
        <PageContainer>
          {/* shaped like the identity strip, the actions row and the tabs, so nothing moves when the record lands */}
          <div className="cl-identity cl-identity--loading">
            <Skeleton label="Loading the patient record" height={36} width="min(100%, 240px)" />
            <Skeleton height={24} width="min(100%, 420px)" />
          </div>
          <Stack gap={6}>
            <Skeleton height={44} />
            <Skeleton height={48} />
            <Skeleton lines={6} height={20} />
          </Stack>
        </PageContainer>
      </div>
    );
  }
  // the server answers 403 both for a patient outside the care team and for one that does not exist
  if (forbidden || failed || !patient) {
    return (
      <div>
        <Nav />
        <PageContainer>
          <PageHeader title={forbidden ? 'Patient not available' : 'Patient record not loaded'} />
          {forbidden ? (
            <Alert tone="warning" role="status" title="This patient is not visible to your account."
              action={<ButtonLink href={backHref} icon="arrow-left">Back to my home page</ButtonLink>}>
              Patients outside your care team, and records that do not exist, are not shown.
            </Alert>
          ) : (
            <Alert tone="danger" title="The patient record could not be loaded."
              action={<Button icon="refresh" onClick={loadPatient}>Try again</Button>}>
              Check your connection, then try again.
            </Alert>
          )}
        </PageContainer>
      </div>
    );
  }

  const loadNarrative = (predType: string) => {
    setNarrative({ type: predType, loading: true });
    rationaleViewed(patient.patient_id || id);   // research seed (reliance): sent with the next decision
    api(`/patients/${id}/shap-narrative/${predType}`).then(n => setNarrative({ type: predType, ...n }))
      .catch(() => setNarrative({ type: predType, error: true }));
  };

  // Tabs follow the caller's permissions from GET /auth/me: nurses get no model outputs, physicians get
  // predictions, SHAP narratives, the 5-year analysis and similar patients. The server enforces the same rules.
  // Sections whose data the server did not send for this role are left out, not shown empty.
  const canViewPredictions = can(me, 'view_predictions') && !!patient.predictions;
  const canViewLongitudinal = can(me, 'view_longitudinal');
  const canViewSimilar = can(me, 'view_shap');
  const canViewReminders = can(me, 'view_reminders');
  const canViewTrust = can(me, 'view_trust_scores');
  const clinical = can(me, 'view_clinical');
  const hasAdherence = 'adherence_summary' in patient || 'recent_adherence' in patient;

  // refresh the record quietly after a write, so the change shows without a loading flash
  const refresh = () => api(`/patients/${id}`).then(p => { setPatient(p); setLoadedAt(new Date()); }).catch(() => {});

  const tabs = [
    { id: 'overview', label: 'Overview', content: (
      <Stack gap={6}>
        {/* the server sends allergies only to roles that may see them (never the de-identified admin) */}
        {'allergies' in patient && (
          <AllergiesCard allergies={patient.allergies} patientId={patient.patient_id || id} audience="clinician"
            canRecord={can(me, 'record_allergies')} canCorrect={can(me, 'correct_allergies')} onChanged={refresh} />
        )}
        <OverviewSection patient={patient} />
        {/* FR-3.3.1: physician and nurse; the server sends upcoming_visits only to roles that see visits */}
        {clinical && Array.isArray(patient.upcoming_visits) && <NextVisitTimeline visits={patient.upcoming_visits} />}
      </Stack>
    ) },
    ...(canViewPredictions ? [{ id: 'predictions', label: 'Risk predictions', content: (
      <PredictionsSection patient={patient} loadedAt={loadedAt} narrative={narrative} onNarrative={loadNarrative}
        canExplain={can(me, 'view_shap')} canSuggest={can(me, 'create_recommendations')}
        canReview={can(me, 'override_predictions')} onRetry={loadPatient} />
    ) }] : []),
    ...(hasAdherence ? [{ id: 'adherence', label: 'Adherence', content: <AdherenceSection patient={patient} /> }] : []),
    ...(canViewTrust ? [{ id: 'trust', label: 'Trust and adherence pattern', onSelect: () => trust.load(),
      content: <TrustSection lazy={trust.state} onRetry={trust.retry} /> }] : []),
    ...(canViewReminders ? [{ id: 'reminders', label: 'Medication reminders', onSelect: () => reminders.load(),
      content: <RemindersSection lazy={reminders.state} onRetry={reminders.retry} /> }] : []),
    ...(canViewLongitudinal ? [{ id: 'longitudinal', label: '5-year analysis', onSelect: () => longitudinal.load(),
      content: <LongitudinalSection lazy={longitudinal.state} onRetry={longitudinal.retry} /> }] : []),
    ...(canViewSimilar ? [{ id: 'similar', label: 'Similar patients', onSelect: () => similar.load(),
      content: <SimilarSection lazy={similar.state} onRetry={similar.retry} /> }] : []),
    ...(clinical ? [{ id: 'labs', label: 'Labs and vitals', content: <LabsSection patient={patient} /> }] : []),
    ...(me && WEARABLE_ROLES.includes(me.role) ? [{ id: 'wearables', label: 'Wearables (simulated)',
      content: <WearablesSection patientId={patient.patient_id || id} /> }] : []),
  ];

  return (
    <div>
      <Nav />
      <PageContainer>
        <IdentityStrip patient={patient} />
        <Stack gap={6}>
          <Cluster justify="between">
            <ButtonLink href={backHref} variant="ghost" icon="arrow-left">
              {me && ['nurse', 'physician'].includes(me.role) ? 'Back to my patients' : 'Back to my home page'}
            </ButtonLink>
            <Cluster>
              {loadedAt && <span className="ui-text-muted ui-text-sm">Record loaded at {formatTime(loadedAt)}</span>}
              {can(me, 'view_scheduling') && <ButtonLink href="/approvals">Open the Approvals queue</ButtonLink>}
              {can(me, 'record_encounters') && (
                <Button icon="plus" onClick={() => { setVisitSaved(false); setRecordingVisit(true); }}>Record a visit</Button>
              )}
            </Cluster>
          </Cluster>
          {visitSaved && <p role="status"><Badge tone="success">Visit recorded. The Adherence tab shows its effect.</Badge></p>}
          <Tabs label="Patient record" value={tab}
            onChange={next => { setTab(next); tabs.find(t => t.id === next)?.onSelect?.(); }}
            // only the open tab renders, so charts measure a visible box and lazy tabs fetch on first open
            items={tabs.map(t => ({ id: t.id, label: t.label, content: t.id === tab ? t.content : null }))} />
        </Stack>
        {can(me, 'record_encounters') && (
          <RecordVisitDialog open={recordingVisit} onClose={() => setRecordingVisit(false)} patientId={patient.patient_id || id}
            onSaved={() => {
              setRecordingVisit(false);
              setVisitSaved(true);
              // the claim check reflects the visit
              refresh();
            }} />
        )}
      </PageContainer>
    </div>
  );
}

// Staff only, by ROUTE_ACCESS in lib/roles.ts: other roles get the shared denied state before anything loads.
export default function GuardedPage(props: { params: Promise<{ id: string }> }) {
  return <RoleGate route="/patient/[id]"><PatientDetailPage {...props} /></RoleGate>;
}
