'use client';
import { useEffect, useState } from 'react';
import { sexLabel } from './format';

export const HIDDEN = 'Hidden';

// Allergies as the record gives them. The patient record has no allergy field today, so this reads
// "Not recorded", which is not the same as "No known allergies".
function allergyText(allergies: unknown): string {
  if (allergies === undefined || allergies === null) return 'Not recorded';
  if (Array.isArray(allergies)) return allergies.length ? allergies.join(', ') : 'No known allergies';
  return String(allergies) || 'Not recorded';
}

// The sticky app header changes height (its links wrap at tablet widths, the phone menu opens), so the strip sits
// below its measured height rather than a fixed offset.
function useHeaderHeight(): number | null {
  const [height, setHeight] = useState<number | null>(null);
  useEffect(() => {
    const header = document.querySelector('.ui-shell-header');
    if (!header) return;
    const update = () => setHeight(Math.round(header.getBoundingClientRect().height));
    update();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(update);
    observer.observe(header);
    return () => observer.disconnect();
  }, []);
  return height;
}

// The fixed strip at the top of a patient record: who this is, so every value below is read against the right
// person. Clinical roles see name, age, sex and allergies. The de-identified admin view sees the MRN, with the
// name shown as "Hidden" (the server never sends it).
export function IdentityStrip({ patient }: { patient: any }) {
  const top = useHeaderHeight();
  const deidentified = patient.visibility === 'deidentified';
  const name = [patient.first_name, patient.last_name].filter(Boolean).join(' ');
  const clinical = 'diagnoses' in patient || 'medications' in patient;
  return (
    <section className="cl-identity" aria-label="Patient" style={top != null ? { top } : undefined}>
      <h1 className="cl-identity__name">{deidentified || !name ? 'Patient record' : name}</h1>
      <dl className="cl-identity__facts">
        {deidentified && <div><dt>Name</dt><dd>{HIDDEN}</dd></div>}
        {deidentified && patient.mrn && <div><dt>MRN</dt><dd className="ui-tabular">{patient.mrn}</dd></div>}
        <div><dt>Age</dt><dd className="ui-tabular">{patient.age != null ? `${patient.age} years` : '-'}</dd></div>
        <div><dt>Sex</dt><dd>{sexLabel(patient.gender)}</dd></div>
        {clinical && !deidentified && <div><dt>Allergies</dt><dd>{allergyText(patient.allergies)}</dd></div>}
      </dl>
    </section>
  );
}
