'use client';
import PortalPage from '../../../components/portal/PortalPage';
import CaregiverHome from '../../../components/portal/CaregiverHome';

export default function CaregiverPortalPage() {
  return <PortalPage roles={['caregiver']} title="My family">{() => <CaregiverHome />}</PortalPage>;
}
