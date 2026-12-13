import * as esbuild from 'esbuild';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const outHtmlPath = path.resolve(__dirname, '../../../src/win_uia_mcp/ui/panel.html');

const jsResult = await esbuild.build({
  entryPoints: [path.join(__dirname, 'src/main.ts')],
  bundle: true,
  minify: true,
  format: 'iife',
  target: ['es2022'],
  write: false,
});

const cssText = fs.readFileSync(path.join(__dirname, 'src/styles.css'), 'utf8');
const htmlTemplate = fs.readFileSync(path.join(__dirname, 'src/index.html'), 'utf8');
const bundledJs = jsResult.outputFiles[0].text;

const finalHtml = htmlTemplate
  .replace('/*__INLINE_CSS__*/', () => cssText)
  .replace('/*__INLINE_JS__*/', () => bundledJs);

fs.mkdirSync(path.dirname(outHtmlPath), { recursive: true });
fs.writeFileSync(outHtmlPath, finalHtml, 'utf8');
console.log(`Built ${outHtmlPath} (${(Buffer.byteLength(finalHtml, 'utf8') / 1024).toFixed(1)} KB)`);
