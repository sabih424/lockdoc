/**
 * Exported API of one package via the TypeScript compiler API: build a
 * program over the declaration entry points, then walk
 * checker.getExportsOfModule for each entry. Declarations only; no package
 * JavaScript is executed.
 */
import { realpathSync } from 'node:fs';
import { dirname, relative, resolve, sep } from 'node:path';
import ts from 'typescript';
import type { Entry } from './entries.js';

export interface OutParam {
  name: string;
  kind: 'positional_or_keyword' | 'var_positional';
  annotation: string | null;
  default: string | null;
}

export interface OutSymbol {
  path: string;
  name: string;
  kind: 'function' | 'class' | 'interface' | 'type_alias' | 'enum' | 'variable' | 'namespace' | 'method' | 'property';
  signature: string | null;
  params: OutParam[];
  returns: string | null;
  doc: string | null;
  deprecation: { message: string } | null;
  file: string | null;
  line: number | null;
  canonical?: string;
}

const MAX_SYMBOLS = 20_000;
const MAX_MEMBERS = 120;
const MAX_TYPE = 300;
const PRIMITIVE =
  ts.TypeFlags.StringLike | ts.TypeFlags.NumberLike | ts.TypeFlags.BooleanLike | ts.TypeFlags.BigIntLike | ts.TypeFlags.ESSymbolLike | ts.TypeFlags.Null | ts.TypeFlags.Undefined | ts.TypeFlags.Void;
const FORMAT =ts.TypeFormatFlags.NoTruncation | ts.TypeFormatFlags.UseFullyQualifiedType | ts.TypeFormatFlags.WriteArrowStyleSignature;

function clip(s: string, n = MAX_TYPE): string {
  const flat = s.replace(/\s+/g, ' ').trim();
  return flat.length <= n ? flat : `${flat.slice(0, n - 1)}…`;
}

function firstLine(text: string): string | null {
  const line = text
    .split('\n')
    .map((l) => l.trim())
    .find((l) => l.length > 0);
  // eslint-disable-next-line no-control-regex
  return line ? clip(line.replace(/[\u0000-\u001f\u007f]/g, ' '), 200) : null;
}

/** Names can be any string literal; ones with line breaks or control characters would forge output lines. */
function printable(name: string): boolean {
  // eslint-disable-next-line no-control-regex
  return name.length <= 200 && !/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/.test(name);
}

export class Extractor {
  readonly symbols = new Map<string, OutSymbol>();
  readonly errors: string[] = [];
  private readonly checker: ts.TypeChecker;
  private readonly visiting = new Set<ts.Symbol>();
  /** First path each declaration was emitted under; later re-exports get a short entry. */
  private readonly seen = new Map<ts.Symbol, string>();

  constructor(
    private readonly program: ts.Program,
    private readonly packageDir: string,
  ) {
    this.checker = program.getTypeChecker();
  }

  static create(entries: Entry[], packageDir: string): Extractor {
    const options: ts.CompilerOptions = {
      noEmit: true,
      skipLibCheck: true,
      allowJs: false,
      strict: true,
      types: [],
      target: ts.ScriptTarget.ES2022,
      // Resolve imports inside declaration files the way Node does (exports maps, .d.cts/.d.mts).
      module: ts.ModuleKind.NodeNext,
      moduleResolution: ts.ModuleResolutionKind.NodeNext,
    };
    // Imports and `/// <reference>` paths stay inside the package, installed packages and TypeScript's own lib files.
    const host = ts.createCompilerHost(options);
    const roots = [packageDir, realpathSync(packageDir), dirname(ts.getDefaultLibFilePath(options))].map((r) => `${resolve(r)}${sep}`);
    const allowed = (file: string): boolean => {
      const full = resolve(file);
      return full.split(sep).includes('node_modules') || roots.some((r) => full.startsWith(r));
    };
    const { fileExists, readFile, getSourceFile } = host;
    host.fileExists = (f) => allowed(f) && fileExists.call(host, f);
    host.readFile = (f) => (allowed(f) ? readFile.call(host, f) : undefined);
    host.getSourceFile = (f, ...rest) => (allowed(f) ? getSourceFile.call(host, f, ...rest) : undefined);
    const program = ts.createProgram(
      entries.map((e) => e.file),
      options,
      host,
    );
    return new Extractor(program, packageDir);
  }

  private location(decl: ts.Declaration | undefined): { file: string | null; line: number | null } {
    if (!decl) return { file: null, line: null };
    const sf = decl.getSourceFile();
    const rel = relative(this.packageDir, sf.fileName);
    const { line } = sf.getLineAndCharacterOfPosition(decl.getStart(sf));
    return { file: rel.startsWith('..') ? sf.fileName : rel, line: line + 1 };
  }

  private docs(sym: ts.Symbol): { doc: string | null; deprecation: { message: string } | null } {
    const doc = firstLine(ts.displayPartsToString(sym.getDocumentationComment(this.checker)));
    const tag = sym.getJsDocTags(this.checker).find((t) => t.name === 'deprecated');
    const deprecation = tag ? { message: firstLine(ts.displayPartsToString(tag.text ?? [])) ?? 'deprecated' } : null;
    return { doc, deprecation };
  }

  private params(sig: ts.Signature, decl: ts.Declaration): OutParam[] {
    return sig.getParameters().map((p) => {
      const pdecl = p.valueDeclaration as ts.ParameterDeclaration | undefined;
      const rest = pdecl !== undefined && pdecl.dotDotDotToken !== undefined;
      const optional = pdecl !== undefined && (pdecl.questionToken !== undefined || pdecl.initializer !== undefined);
      return {
        name: p.getName(),
        kind: rest ? 'var_positional' : 'positional_or_keyword',
        annotation: clip(this.checker.typeToString(this.checker.getTypeOfSymbolAtLocation(p, pdecl ?? decl), undefined, FORMAT)),
        default: optional ? (pdecl?.initializer ? clip(pdecl.initializer.getText(), 60) : 'undefined') : null,
      };
    });
  }

  private signatureText(name: string, sigs: readonly ts.Signature[]): string | null {
    if (sigs.length === 0) return null;
    const shown = sigs.slice(0, 3).map((s) => `${name}${clip(this.checker.signatureToString(s, undefined, ts.TypeFormatFlags.NoTruncation), 600)}`);
    return shown.join('\n') + (sigs.length > 3 ? `\n(+${String(sigs.length - 3)} more overloads)` : '');
  }

  private add(sym: OutSymbol): void {
    if (this.symbols.size >= MAX_SYMBOLS || this.symbols.has(sym.path)) return;
    this.symbols.set(sym.path, sym);
  }

  private resolveAlias(sym: ts.Symbol): ts.Symbol {
    return sym.flags & ts.SymbolFlags.Alias ? this.checker.getAliasedSymbol(sym) : sym;
  }

  visit(exported: ts.Symbol, path: string, depth: number): void {
    const sym = this.resolveAlias(exported);
    if (this.visiting.has(sym) || depth > 2) return;
    const decl = sym.declarations?.[0];
    const { doc, deprecation } = this.docs(sym);
    // An alias's own JSDoc (on the re-export) can carry @deprecated too.
    const aliasDep = exported !== sym ? this.docs(exported).deprecation : null;
    // `export default class OpenAI`: show the declared name, keep `default` in the path.
    const declName = decl && (ts.isClassDeclaration(decl) || ts.isFunctionDeclaration(decl)) ? decl.name?.text : undefined;
    const shown = exported.getName() === 'default' ? (declName ?? 'default') : exported.getName();
    const base = { name: shown, doc, deprecation: deprecation ?? aliasDep, ...this.location(decl) };
    const flags = sym.flags;
    const first = this.seen.get(sym);
    if (first !== undefined && first !== path) {
      // Same declaration re-exported elsewhere (e.g. zod's `z.string` and `string`): no second member walk.
      const prev = this.symbols.get(first);
      if (prev) {
        // Names are package-controlled text: compare them, never build a pattern from them.
        const lead = prev.signature?.startsWith('new ') ? 'new ' : '';
        const rest = prev.signature?.slice(lead.length + prev.name.length) ?? '';
        const sig = prev.signature?.startsWith(lead + prev.name) && /^[(<]/.test(rest) ? lead + base.name + rest : (prev.signature ?? null);
        this.add({ ...prev, path, name: base.name, signature: sig, canonical: first });
      }
      return;
    }
    this.seen.set(sym, path);
    try {
      this.visiting.add(sym);
      if (flags & ts.SymbolFlags.Function && decl) {
        const type = this.checker.getTypeOfSymbolAtLocation(sym, decl);
        const sigs = type.getCallSignatures();
        const first = sigs[0];
        this.add({
          ...base, path, kind: 'function', signature: this.signatureText(base.name, sigs),
          params: first ? this.params(first, decl) : [], returns: first ? clip(this.checker.typeToString(first.getReturnType(), undefined, FORMAT)) : null,
        });
      } else if (flags & ts.SymbolFlags.Class && decl) {
        const ctorType = this.checker.getTypeOfSymbolAtLocation(sym, decl);
        const ctor = ctorType.getConstructSignatures();
        this.add({ ...base, path, kind: 'class', signature: this.signatureText(`new ${base.name}`, ctor) ?? `class ${base.name}`, params: ctor[0] ? this.params(ctor[0], decl) : [], returns: null });
        this.members(this.checker.getDeclaredTypeOfSymbol(sym), path, decl);
        this.members(ctorType, path, decl, true);
      } else if (flags & ts.SymbolFlags.Interface && decl) {
        this.add({ ...base, path, kind: 'interface', signature: `interface ${base.name}`, params: [], returns: null });
        this.members(this.checker.getDeclaredTypeOfSymbol(sym), path, decl);
      } else if (flags & ts.SymbolFlags.Enum) {
        this.add({ ...base, path, kind: 'enum', signature: `enum ${base.name}`, params: [], returns: null });
      } else if (flags & ts.SymbolFlags.TypeAlias) {
        const t = this.checker.getDeclaredTypeOfSymbol(sym);
        this.add({ ...base, path, kind: 'type_alias', signature: `type ${base.name} = ${clip(this.checker.typeToString(t, undefined, FORMAT))}`, params: [], returns: null });
      } else if (flags & (ts.SymbolFlags.ValueModule | ts.SymbolFlags.NamespaceModule)) {
        this.add({ ...base, path, kind: 'namespace', signature: `namespace ${base.name}`, params: [], returns: null });
        for (const child of this.checker.getExportsOfModule(sym)) {
          if (child.getName().startsWith('_') || !printable(child.getName())) continue;
          this.visit(child, `${path}.${child.getName()}`, depth + 1);
        }
      } else if (flags & ts.SymbolFlags.Variable && decl) {
        const type = this.checker.getTypeOfSymbolAtLocation(sym, decl);
        const sigs = type.getCallSignatures();
        const first = sigs[0];
        if (first) {
          // `export const f = (...) => ...` reads as a function to callers.
          this.add({ ...base, path, kind: 'function', signature: this.signatureText(base.name, sigs), params: this.params(first, decl), returns: clip(this.checker.typeToString(first.getReturnType(), undefined, FORMAT)) });
        } else {
          this.add({ ...base, path, kind: 'variable', signature: `${base.name}: ${clip(this.checker.typeToString(type, undefined, FORMAT))}`, params: [], returns: null });
          if (type.getProperties().length > 0 && depth === 0 && !(type.flags & PRIMITIVE)) this.members(type, path, decl);
        }
      }
    } catch (err) {
      this.errors.push(`${path}: ${err instanceof Error ? err.message : String(err)}`.slice(0, 300));
    } finally {
      this.visiting.delete(sym);
    }
  }

  private members(type: ts.Type, parent: string, decl: ts.Declaration, isStatic = false): void {
    let n = 0;
    for (const prop of type.getProperties()) {
      if (n >= MAX_MEMBERS) break;
      const name = prop.getName();
      if (name.startsWith('_') || name.startsWith('#') || name === 'prototype' || !printable(name)) continue;
      const pdecl = prop.valueDeclaration ?? prop.declarations?.[0];
      const mods = pdecl ? ts.getCombinedModifierFlags(pdecl) : ts.ModifierFlags.None;
      if (mods & (ts.ModifierFlags.Private | ts.ModifierFlags.Protected)) continue;
      const ptype = this.checker.getTypeOfSymbolAtLocation(prop, pdecl ?? decl);
      const sigs = ptype.getCallSignatures();
      const { doc, deprecation } = this.docs(prop);
      const path = `${parent}.${name}`;
      const first = sigs[0];
      if (first && prop.flags & (ts.SymbolFlags.Method | ts.SymbolFlags.Function | ts.SymbolFlags.Property)) {
        this.add({
          path, name, kind: 'method', signature: this.signatureText((isStatic ? 'static ' : '') + name, sigs), params: this.params(first, pdecl ?? decl),
          returns: clip(this.checker.typeToString(first.getReturnType(), undefined, FORMAT)), doc, deprecation, ...this.location(pdecl),
        });
      } else {
        this.add({ path, name, kind: 'property', signature: `${name}: ${clip(this.checker.typeToString(ptype, undefined, FORMAT))}`, params: [], returns: null, doc, deprecation, ...this.location(pdecl) });
      }
      n++;
    }
  }

  extractEntry(entry: Entry, packageName: string): void {
    const sf = this.program.getSourceFile(entry.file);
    if (!sf) {
      this.errors.push(`${entry.subpath}: could not load ${entry.file}`);
      return;
    }
    const moduleSym = this.checker.getSymbolAtLocation(sf);
    if (!moduleSym) {
      this.errors.push(`${entry.subpath}: ${relative(this.packageDir, entry.file)} is not a module (global declarations only)`);
      return;
    }
    const spec = entry.subpath === '.' ? packageName : `${packageName}/${entry.subpath.replace(/^\.\//, '')}`;
    for (const exp of this.checker.getExportsOfModule(moduleSym)) {
      const name = exp.getName();
      if (name.startsWith('_') || !printable(name)) continue;
      this.visit(exp, `${spec}:${name === 'export=' ? 'default' : name}`, 0);
    }
  }
}
