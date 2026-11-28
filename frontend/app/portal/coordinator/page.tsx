'use client';
import PortalPage from '../../../components/portal/PortalPage';
import CoordinatorHome from '../../../components/portal/CoordinatorHome';

export default function CoordinatorPortalPage() {
  return <PortalPage roles={['coordinator']} title="Scheduling">{me => <CoordinatorHome me={me} />}</PortalPage>;
}
