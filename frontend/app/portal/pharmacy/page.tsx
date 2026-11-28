'use client';
import PortalPage from '../../../components/portal/PortalPage';
import PharmacyHome from '../../../components/portal/PharmacyHome';

export default function PharmacyPortalPage() {
  return <PortalPage roles={['pharmacist']} title="Pharmacy">{me => <PharmacyHome me={me} />}</PortalPage>;
}
