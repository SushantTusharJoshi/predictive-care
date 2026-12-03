import { Badge } from '../ui';

// Rows the simulated clinic wrote (backend/app/sim/clinic.py) arrive with `simulated: true` (the server tells them
// apart with app.sim.provenance); they carry this label so nobody reads them as a real visit, vital, dose or refill.
export function isSimulated(row: any): boolean {
  return row?.simulated === true;
}

export function SimulatedBadge() {
  return <Badge tone="neutral" icon={false} data-simulated="true">Simulated</Badge>;
}
