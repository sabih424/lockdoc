// The bundled compiler looks for its standard library (lib.*.d.ts) next to the
// executing file. ncc does not copy them, so do it here. Without them every
// Promise/Array/Record in a package's types degrades to `any`.
const fs = require('node:fs');
const path = require('node:path');

const src = path.dirname(require.resolve('typescript/lib/lib.d.ts'));
const dest = path.join(__dirname, '..', 'dist');
let n = 0;
for (const f of fs.readdirSync(src)) {
  if (/^lib\..*\.d\.ts$|^lib\.d\.ts$/.test(f)) {
    fs.copyFileSync(path.join(src, f), path.join(dest, f));
    n++;
  }
}
// The bundle is CommonJS; make that explicit for Node regardless of parent package.json files.
fs.writeFileSync(path.join(dest, 'package.json'), '{"type":"commonjs"}\n');
console.log(`copied ${n} lib files`);
