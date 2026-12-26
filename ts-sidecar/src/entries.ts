/**
 * Find a package's type entry points: `exports` with `types` conditions
 * (one per subpath, e.g. `zod/v4`, `next/server`), then `types`/`typings`,
 * then `index.d.ts`, then `main` with its extension swapped, then
 * `@types/<name>`.
 */
import { existsSync, readFileSync, realpathSync } from 'node:fs';
import { isAbsolute, join, relative, resolve } from 'node:path';

export interface Entry {
  /** "." or "./server" */
  subpath: string;
  file: string;
}

type Exports = string | null | Exports[] | { [key: string]: Exports };

const DTS = /\.d\.[cm]?ts$/;

function swapToDts(file: string): string[] {
  if (DTS.test(file)) return [file];
  const base = file.replace(/\.(?:[cm]?js|tsx?|jsx)$/, '');
  return [`${base}.d.ts`, `${base}.d.mts`, `${base}.d.cts`, join(base, 'index.d.ts')];
}

/** A declaration file inside the package directory, or null. The path comes from the package's own package.json. */
function inside(dir: string, path: string): string | null {
  const escapes = (from: string, to: string): boolean => {
    const rel = relative(from, to);
    return rel === '..' || /^\.\.[\\/]/.test(rel) || isAbsolute(rel);
  };
  const full = resolve(dir, path);
  if (!DTS.test(full) || escapes(resolve(dir), full) || !existsSync(full)) return null;
  return escapes(realpathSync(dir), realpathSync(full)) ? null : full;
}

/** Depth-first search of a conditions object for a `types` file, preferring import over require. */
function typesFromConditions(value: Exports, dir: string): string | null {
  if (value === null) return null;
  if (typeof value === 'string') {
    for (const cand of swapToDts(value)) {
      const full = inside(dir, cand);
      if (full) return full;
    }
    return null;
  }
  if (Array.isArray(value)) {
    for (const v of value) {
      const r = typesFromConditions(v, dir);
      if (r) return r;
    }
    return null;
  }
  const order = ['types', 'typings', 'import', 'module', 'node', 'require', 'default'];
  const keys = [...order.filter((k) => k in value), ...Object.keys(value).filter((k) => !order.includes(k))];
  for (const k of keys) {
    const v = value[k];
    if (v === undefined) continue;
    if ((k === 'types' || k === 'typings') && typeof v === 'string') {
      const full = inside(dir, v);
      if (full) return full;
    }
    const r = typesFromConditions(v, dir);
    if (r) return r;
  }
  return null;
}

interface PackageJson {
  name?: string;
  types?: string;
  typings?: string;
  main?: string;
  module?: string;
  exports?: Exports;
}

export function readPackageJson(dir: string): PackageJson {
  return JSON.parse(readFileSync(join(dir, 'package.json'), 'utf8')) as PackageJson;
}

export function findEntries(dir: string, name: string, typesRoots: string[]): Entry[] {
  const pkg = readPackageJson(dir);
  const out: Entry[] = [];
  const exp = pkg.exports;
  if (exp !== undefined && exp !== null) {
    const isSubpathMap = typeof exp === 'object' && !Array.isArray(exp) && Object.keys(exp).some((k) => k.startsWith('.'));
    const map: Record<string, Exports> = isSubpathMap ? (exp as Record<string, Exports>) : { '.': exp };
    for (const [subpath, value] of Object.entries(map)) {
      if (subpath.includes('*') || subpath === './package.json' || subpath.endsWith('/')) continue;
      const file = typesFromConditions(value, dir);
      if (file) out.push({ subpath, file });
    }
  }
  if (!out.some((e) => e.subpath === '.')) {
    const candidates = [pkg.types, pkg.typings, 'index.d.ts', pkg.main ? swapToDts(pkg.main) : [], pkg.module ? swapToDts(pkg.module) : []].flat();
    for (const c of candidates) {
      if (!c) continue;
      const full = inside(dir, c);
      if (full) {
        out.unshift({ subpath: '.', file: full });
        break;
      }
    }
  }
  if (out.length === 0) {
    // DefinitelyTyped: @scope/name -> @types/scope__name
    const mangled = name.startsWith('@') ? name.slice(1).replace('/', '__') : name;
    for (const root of typesRoots) {
      const tdir = join(root, '@types', mangled);
      if (existsSync(join(tdir, 'package.json'))) {
        const sub = findEntries(tdir, `@types/${mangled}`, []);
        if (sub.length) return sub;
      }
    }
  }
  return out;
}
