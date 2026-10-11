/**
 * lockdoc TypeScript sidecar. JSON lines over stdio:
 *   -> {"id": 1, "op": "hello"}
 *   <- {"id": 1, "ok": true, "protocol": 1, "typescript": "6.0.3"}
 *   -> {"id": 2, "op": "extract", "package_dir": "...", "name": "zod", "types_roots": ["<root>/node_modules"]}
 *   <- {"id": 2, "ok": true, "entries": [...], "symbols": [...], "errors": [...]}
 */
import { createInterface } from 'node:readline';
import ts from 'typescript';
import { findEntries } from './entries.js';
import { Extractor } from './extract.js';

export const PROTOCOL = 1;

interface Request {
  id: number;
  op: 'hello' | 'extract';
  package_dir?: string;
  name?: string;
  types_roots?: string[];
}

function handle(req: Request): Record<string, unknown> {
  if (req.op === 'hello') return { ok: true, protocol: PROTOCOL, typescript: ts.version };
  if (req.op === 'extract') {
    if (!req.package_dir || !req.name) return { ok: false, error: 'extract needs package_dir and name' };
    const started = performance.now();
    const entries = findEntries(req.package_dir, req.name, req.types_roots ?? []);
    if (entries.length === 0) return { ok: true, entries: [], symbols: [], errors: ['no type declarations found (no types/exports types/@types package)'], ms: 0 };
    const ex = Extractor.create(entries, req.package_dir);
    for (const e of entries) ex.extractEntry(e, req.name);
    return { ok: true, entries, symbols: [...ex.symbols.values()], errors: ex.errors.slice(0, 50), ms: Math.round(performance.now() - started) };
  }
  return { ok: false, error: `unknown op ${String(req.op)}` };
}

const rl = createInterface({ input: process.stdin });
rl.on('line', (line) => {
  let id = -1;
  try {
    const req = JSON.parse(line) as Request;
    id = req.id;
    process.stdout.write(`${JSON.stringify({ id, ...handle(req) })}\n`);
  } catch (err) {
    process.stdout.write(`${JSON.stringify({ id, ok: false, error: err instanceof Error ? err.message : String(err) })}\n`);
  }
});
