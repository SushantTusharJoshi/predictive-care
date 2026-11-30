import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

// The layouts under app/ are server components. A value they import from a 'use client' module (a string, an
// object) does not reach the browser as that value: it becomes a client reference that resolves only once the
// module's chunk has loaded. The root layout once took its <head> script text from components/Nav.tsx this way,
// and when that chunk was late the <head> hydrated out of step and React threw error 418 (about 1 load in 200).
// From a client module a server layout may import only components, used as JSX tags.

const APP = resolve(__dirname, '../../app');

function layouts(dir: string): string[] {
  return readdirSync(dir).flatMap(name => {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) return layouts(full);
    return name === 'layout.tsx' ? [full] : [];
  });
}

function sourceOf(from: string, spec: string): string | null {
  if (!spec.startsWith('.')) return null;
  const base = resolve(dirname(from), spec);
  for (const f of [base, `${base}.ts`, `${base}.tsx`, join(base, 'index.ts'), join(base, 'index.tsx')]) {
    if (existsSync(f) && statSync(f).isFile()) return f;
  }
  return null;
}

const isClient = (file: string) => /^\s*(['"])use client\1/.test(readFileSync(file, 'utf8'));

describe('server layouts import only components from client modules', () => {
  for (const file of layouts(APP)) {
    it(file.slice(APP.length + 1), () => {
      const src = readFileSync(file, 'utf8');
      expect(isClient(file), 'a layout under app/ is a server component').toBe(false);
      const wrong: string[] = [];
      for (const m of src.matchAll(/import\s+(?!type\b)([^'";]+?)\s+from\s+['"]([^'"]+)['"]/g)) {
        const target = sourceOf(file, m[2]);
        if (!target || !isClient(target)) continue;
        const names = m[1].replace(/[{}]/g, '').split(',').map(n => n.trim().split(/\s+as\s+/).pop()!).filter(Boolean)
          .filter(n => !n.startsWith('type '));
        for (const n of names) {
          if (!/^[A-Z]/.test(n) || !new RegExp(`<${n}[\\s>/]`).test(src)) wrong.push(`${n} from ${m[2]}`);
        }
      }
      expect(wrong).toEqual([]);
    });
  }
});
