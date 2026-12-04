// usage: node render.js in.excalidraw out.png
const puppeteer = require('puppeteer');
const CHROME = process.env.CHROME || undefined;
const fs = require('fs'), path = require('path');
(async () => {
  const [inp, out] = process.argv.slice(2);
  const scene = JSON.parse(fs.readFileSync(inp, 'utf8'));
  const dir = __dirname;
  const utils = require.resolve('@excalidraw/utils/dist/excalidraw-utils.min.js');
  const font = process.env.VIRGIL_TTF || path.join(dir, 'Virgil.ttf');
  const html = `<!doctype html><html><head><meta charset="utf-8"><style>
  @font-face{font-family:"Virgil";src:url("file://${font}")}
  body{margin:0;background:#fff}</style>
  <script charset="utf-8" src="file://${utils}"></script></head><body><div id="o"></div></body></html>`;
  fs.writeFileSync(path.join(dir, '_r.html'), html);
  const b = await puppeteer.launch({ executablePath: CHROME, args: ['--no-sandbox', '--allow-file-access-from-files'] });
  const p = await b.newPage();
  p.on('console', m => console.log('page:', m.text())); p.on('pageerror', e => console.log('pageerr:', e.message)); p.on('requestfailed', r => console.log('reqfail:', r.url(), r.failure().errorText));
  await p.goto('file://' + path.join(dir, '_r.html'));
  await p.evaluate(async (scene) => {
    await document.fonts.load('20px Virgil');
    const svg = await ExcalidrawUtils.exportToSvg({ elements: scene.elements, appState: { exportBackground: true, viewBackgroundColor: '#ffffff', exportPadding: 24 }, files: null });
    svg.querySelectorAll('style').forEach(s => s.remove());
    document.getElementById('o').appendChild(svg);
  }, scene);
  await new Promise(r => setTimeout(r, 400));
  const el = await p.$('#o svg');
  const bb = await el.boundingBox();
  await p.setViewport({ width: Math.ceil(bb.width), height: Math.ceil(bb.height), deviceScaleFactor: 2 });
  const el2 = await p.$('#o svg');
  await el2.screenshot({ path: out });
  await b.close();
})();
