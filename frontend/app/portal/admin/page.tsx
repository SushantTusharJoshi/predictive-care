'use client';
import PortalPage from '../../../components/portal/PortalPage';
import AdminHome from '../../../components/portal/AdminHome';

export default function AdminPortalPage() {
  return <PortalPage roles={['admin']} title="System overview (de-identified)">{me => <AdminHome me={me} />}</PortalPage>;
}
