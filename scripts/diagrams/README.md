# Diagrams

The diagrams in `docs/diagrams/` are drawn with [Excalidraw](https://excalidraw.com). Each one has two files:

* `*.excalidraw`: the editable source. Open excalidraw.com, then **Open** (or drag the file in), edit, and export a PNG.
* `*.png`: the image used in the docs.

They are generated from code so they stay consistent with the implementation:

* `exlib.py`: a small builder for Excalidraw scenes (boxes, diamonds, arrows, sequence diagrams, bar charts)
* `build.py`: one function per diagram
* `render.js`: renders a scene to PNG with Excalidraw's own `exportToSvg` in headless Chrome

```bash
cd scripts/diagrams
npm i @excalidraw/utils@0.1.2 puppeteer
# Virgil.ttf: the Excalidraw hand-drawn font, from the excalidraw repo (public/fonts) or @excalidraw/utils assets
python3 build.py                     # writes out/*.excalidraw
for f in out/*.excalidraw; do node render.js "$f" "${f%.excalidraw}.png"; done
cp out/* ../../docs/diagrams/
```
