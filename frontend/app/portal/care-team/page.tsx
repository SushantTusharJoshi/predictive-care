'use client';
import PortalPage from '../../../components/portal/PortalPage';
import CareTeamHome from '../../../components/portal/CareTeamHome';

export default function CareTeamPortalPage() {
  return <PortalPage roles={['nurse', 'physician']} title="My patients">{me => <CareTeamHome me={me} />}</PortalPage>;
}
