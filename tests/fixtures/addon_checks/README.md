# addon_checks fixtures (KGD-C8)

Inputs and expected outputs for `tests/test_addon_checks.py` (`waypoint/addon_checks.py`).

## Provenance

| File | Source | Changes |
|---|---|---|
| `addons-installed-2026-11-23.txt` | real: `pc/addons-installed-2026-11-23.txt`, the AddOns folder names from the read-only PC scan of 2026-11-23 | none. Tokens followed by a `(+ ...)` group are notes from that scan (sub-modules not listed one by one), not folder names; the tests drop every `( ... )` group and split the rest on whitespace (84 folder names). |
| `addonwell-collection-2026-11-23-0919.json` | real: `pc/addonwell-collection-2026-11-23-0919.json`, the Addonwell collection export of 2026-11-23 09:19 CT | none (it holds only public addon names, publisher URLs and versions; no path, account or machine value) |
| `feature-catalog-2026-12-03.json` | `features[]` of `contract/v1/seed/feature-catalog.json` at 4e7ffa5 | `suggestions[]` and the protected lists dropped (the writer reads only `features[]`); `source` replaced by a provenance note |
| `expected-scan.json` | output of `scripts/addon_checks.py` for the catalog above and an `addon-toc` scan of a temp AddOns tree built from the real folder list | generated; compared byte for byte |
| `expected-collection.json` | same catalog, the real collection, no scan | generated |
| `expected-none.json` | same catalog, no evidence | generated |

**TOC bodies are synthetic.** Raw TOC files may not be copied off the PC, so the tests write one minimal TOC per folder (`## Interface: 11508` and `## Title: <folder> (synthetic test TOC)`), set every TOC's mtime to 2025-11-30T12:00:00Z, and run the C7 reader (`waypoint.toc_reader.scan_addons_dir`) on that tree. The scan document is real C7 output for those synthetic TOCs; only the folder names are real.

Every golden uses `--generated-at 2026-12-03T23:40:00Z`. The evidence strings hold the first 12 hex characters of the sha256 of each input file's bytes, so these files are kept LF on every checkout (`.gitattributes`).

No secret, PC path, machine id, account id, GUID, guildmate name or database reference appears here; `test_addon_checks.NoPrivateData` scans this folder and every output.
