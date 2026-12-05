# Plant knowledge corpus (synthetic)

Everything here was written for the YantraMitra demo plant. It is not copied from any manufacturer manual.

| Folder | Source type | Published to Vertex AI Search as |
|---|---|---|
| `manuals/` | Equipment O&M manuals | PDF |
| `sops/` | Safety and maintenance SOPs | PDF |
| `wiki/` | Reliability wiki pages | HTML |
| `chats/` | Shift group chat exports and shift logs (Telugu, Hindi) | HTML |
| `../history.json` | Maintenance tickets (work orders) | HTML, one page per ticket |

Each file starts with a small header (`id`, `title`, `type`, `asset_ids`, `lang`, `date`). Sections start with `## `;
a section whose heading starts with a number is cited as `<id> §<number>`, for example `MAN-IDF-01 §6.3`.

`scripts/build_corpus.py` turns these files into the PDFs, HTML pages and `metadata.jsonl` that
`scripts/setup_search.sh` uploads and indexes. The app's offline search reads the same files.
