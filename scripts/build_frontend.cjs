const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const output = path.join(root, 'dist');
const apiBase = String(process.env.DPD_API_BASE || '').replace(/\/+$/, '');
if (!/^https:\/\//i.test(apiBase)) {
  throw new Error('Set DPD_API_BASE to the HTTPS URL of the deployed Python API before building the Vercel frontend.');
}

let html = fs.readFileSync(path.join(root, 'templates', 'index.html'), 'utf8');
html = html.replace(/\{\{\s*url_for\('static',\s*filename='([^']+)'\)\s*\}\}/g,
  (_match, file) => `/static/${file}`);
html = html.replace('<script defer src="/static/app.js"></script>',
  `<script>window.DPD_API_BASE=${JSON.stringify(apiBase)};</script>\n  <script defer src="/static/app.js"></script>`);
if (/\{\{\s*url_for/.test(html)) throw new Error('Unresolved Flask template URL found in static frontend.');

fs.rmSync(output, { recursive: true, force: true });
fs.mkdirSync(path.join(output, 'static'), { recursive: true });
fs.writeFileSync(path.join(output, 'index.html'), html);
fs.cpSync(path.join(root, 'static'), path.join(output, 'static'), { recursive: true });
console.log(`Built static frontend for ${apiBase}`);

