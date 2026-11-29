import fs from 'node:fs';
import { RAW_DIR, SHOT_DIR } from './paths';

// Start each run clean so a removed page or viewport cannot leave stale results behind.
export default function setup() {
  fs.rmSync(RAW_DIR, { recursive: true, force: true });
  fs.rmSync(SHOT_DIR, { recursive: true, force: true });
  fs.mkdirSync(SHOT_DIR, { recursive: true });
}
