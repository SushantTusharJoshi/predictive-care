import type { Fixture } from './types';
import { admin } from './admin';
import { caregiver } from './caregiver';
import { coordinator } from './coordinator';
import { patient } from './patient';
import { pharmacist } from './pharmacist';
import { physician } from './physician';

// Signed out: no token, and the public pages make no API call on load.
const anonymous: Fixture = { role: 'anonymous', me: null, routes: [] };

export const FIXTURES: Record<string, Fixture> = { anonymous, admin, physician, pharmacist, coordinator, patient, caregiver };
