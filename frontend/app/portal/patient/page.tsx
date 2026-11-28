'use client';
import PortalPage from '../../../components/portal/PortalPage';
import PatientHome from '../../../components/portal/PatientHome';

export default function PatientPortalPage() {
  return <PortalPage roles={['patient']} title="My health">{() => <PatientHome />}</PortalPage>;
}
