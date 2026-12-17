#!/usr/bin/env node
// Build the Color Light & Scene Card from its source (frontend/src/color-light-scene-card.js, one file you edit) into
// the two files the integration serves:
//   frontend/color-light-scene-card.js         the card: what every dashboard loads
//   frontend/color-light-scene-card-editor.js  the editor (designer, style libraries, the dashboard card's editor):
//                                              loaded only when something is edited
// both minified, each with a .gz beside it (served to browsers that take gzip).
//
// The editor class and the code only it uses move to the editor file. What it shares with the card stays in the card
// and is reached through one object, globalThis.__clscCore (live bindings: reads and writes go to the card's own
// variables). Scope analysis (eslint-scope) finds exactly which names the editor uses, so a local variable that has
// the same name as a top-level one is never touched.
//
//   node tools/build_card.mjs            (tools/package.json: npm ci in tools/ first)
import { readFileSync, writeFileSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import * as acorn from 'acorn';
import * as walk from 'acorn-walk';
import * as eslintScope from 'eslint-scope';
import * as esbuild from 'esbuild';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const FE = join(ROOT, 'custom_components/color_light_manager/frontend');
const SRC = join(FE, 'src/color-light-scene-card.js');
const EDITOR_CLASS = 'ColorLightManagerCardEditor';
const src = readFileSync(SRC, 'utf8');
const ast = acorn.parse(src, { ecmaVersion: 'latest', sourceType: 'module', ranges: true });
const scopes = eslintScope.analyze(ast, { ecmaVersion: 2022, sourceType: 'module' });
const mod = scopes.scopes.find((s) => s.type === 'module');

// Top-level statements and the names each declares
const stmts = ast.body.map((n) => {
  const names = [];
  if (n.type === 'FunctionDeclaration' || n.type === 'ClassDeclaration') names.push(n.id.name);
  if (n.type === 'VariableDeclaration') for (const d of n.declarations) if (d.id.type === 'Identifier') names.push(d.id.name);
  return { n, names, text: src.slice(n.start, n.end) };
});
const declOf = new Map();
stmts.forEach((s, i) => s.names.forEach((nm) => declOf.set(nm, i)));
// Which top-level names each statement uses
const uses = stmts.map(() => new Set());
for (const v of mod.variables) {
  for (const r of v.references) {
    const at = r.identifier.start;
    const i = stmts.findIndex((s) => s.n.start <= at && at < s.n.end);
    if (i >= 0 && !stmts[i].names.includes(v.name)) uses[i].add(v.name);
  }
}
const editorIdx = stmts.findIndex((s) => s.names.includes(EDITOR_CLASS));
if (editorIdx < 0) throw new Error(`no class ${EDITOR_CLASS}`);
const definesEditor = (i) => !stmts[i].names.length && uses[i].has(EDITOR_CLASS);
const closure = (roots) => {
  const out = new Set(roots), todo = [...roots];
  while (todo.length) {
    const i = todo.pop();
    for (const nm of uses[i]) { const j = declOf.get(nm); if (j !== undefined && !out.has(j)) { out.add(j); todo.push(j); } }
  }
  return out;
};
const cardRoots = stmts.map((s, i) => i).filter((i) => i !== editorIdx && !definesEditor(i) && (!stmts[i].names.length || stmts[i].names.includes('ColorLightManagerCard')));
const card = closure(cardRoots);
const editorRoots = [editorIdx, ...stmts.map((s, i) => i).filter(definesEditor)];
const editor = new Set([...closure(editorRoots)].filter((i) => !card.has(i)));
if ([...editor].some((i) => card.has(i))) throw new Error('overlap');
// Statements in neither (dead code) stay in the card, as they were.

// Card names the editor uses → the namespace (getters, and setters for let/var)
const shared = new Set();
const writes = new Set();
const editorRanges = [...editor].map((i) => [stmts[i].n.start, stmts[i].n.end]);
const inEditor = (pos) => editorRanges.some(([a, b]) => a <= pos && pos < b);
const rewrites = [];   // [start, end, replacement]
const parents = new Map();
walk.fullAncestor(ast, (node, _st, anc) => { if (node.type === 'Identifier') parents.set(node.start, anc[anc.length - 2]); });
for (const v of mod.variables) {
  const j = declOf.get(v.name);
  if (j === undefined || editor.has(j)) continue;
  for (const r of v.references) {
    const id = r.identifier;
    if (!inEditor(id.start)) continue;
    shared.add(v.name);
    if (r.isWrite()) writes.add(v.name);
    const p = parents.get(id.start);
    if (p && p.type === 'Property' && p.shorthand && p.value === id) rewrites.push([id.start, id.end, `${v.name}: C.${v.name}`]);
    else rewrites.push([id.start, id.end, `C.${v.name}`]);
  }
}
for (const w of writes) {
  const st = stmts[declOf.get(w)].n;
  if (st.type === 'VariableDeclaration' && st.kind === 'const') throw new Error(`the editor assigns const ${w}`);
}

// The card's text: the original with the editor's statements cut out, then the namespace
let cardOut = '';
let last = 0;
stmts.forEach((s, i) => {
  if (editor.has(i) || definesEditor(i)) { cardOut += src.slice(last, s.n.start); last = s.n.end; }
});
cardOut += src.slice(last);
const ns = [...shared].sort().map((nm) => writes.has(nm)
  ? `${JSON.stringify(nm)}: { get: () => ${nm}, set: (v) => { ${nm} = v; } }`
  : `${JSON.stringify(nm)}: { get: () => ${nm} }`).join(',\n  ');
cardOut += `\n// The editor (color-light-scene-card-editor.js) reaches the card's shared code through this.\nglobalThis.__clscCore = Object.defineProperties({}, {\n  ${ns}\n});\n`;

// The editor's text: its statements, with the shared names rewritten
const repl = rewrites.sort((a, b) => b[0] - a[0]);
let edited = src;
for (const [a, b, r] of repl) edited = edited.slice(0, a) + r + edited.slice(b);
// positions shift: cut the editor's statements out of `edited` using the original order, tracking the offset
const shiftAt = (pos) => repl.reduce((d, [a, b, r]) => (a < pos ? d + r.length - (b - a) : d), 0);
const editorParts = stmts.map((s, i) => (editor.has(i) || definesEditor(i)) ? edited.slice(s.n.start + shiftAt(s.n.start), s.n.end + shiftAt(s.n.end)) : null).filter(Boolean);
const editorOut = `// Color Light & Scene Card: the editor. Loaded by the card when something is edited (built by tools/build_card.mjs).\n`
  + `const C = globalThis.__clscCore;\nif (!C) throw new Error('Color Light & Scene Card: load the card before its editor');\n`
  + editorParts.join('\n\n') + '\n';

// Check both parse, then minify
acorn.parse(cardOut, { ecmaVersion: 'latest', sourceType: 'module' });
acorn.parse(editorOut, { ecmaVersion: 'latest', sourceType: 'module' });
const header = (src.match(/^\/\/ ={10,}[\s\S]*?\n\/\/ ={10,}\n/) || [''])[0];   // keeps "// Version: v…" for the server
const min = async (code) => (await esbuild.transform(code, { minify: true, format: 'esm', target: 'es2020', legalComments: 'none' })).code;
const out = [['color-light-scene-card.js', header + (await min(cardOut))], ['color-light-scene-card-editor.js', header + (await min(editorOut))]];
for (const [name, code] of out) {
  writeFileSync(join(FE, name), code);
  writeFileSync(join(FE, `${name}.gz`), gzipSync(code, { level: 9 }));
}
const kb = (n) => `${Math.round(n / 1024)} KB`;
console.log(`source ${kb(src.length)} → card ${kb(out[0][1].length)} (${kb(gzipSync(out[0][1]).length)} gz), editor ${kb(out[1][1].length)} (${kb(gzipSync(out[1][1]).length)} gz); `
  + `${editor.size} editor statements, ${shared.size} shared names (${writes.size} written by the editor)`);
