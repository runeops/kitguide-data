# Addonwell exchange

Waypoint writes proposal and suggestion batches under `outbox/<YYYY-MM-DD>/` on the bot's box. That folder is gitignored: the files have no private data, but they are generated output.

Commit-worthy examples of the same formats live in `contract/v1/examples/`.

Nathan moves files by hand (export the plan from Addonwell, import Waypoint's proposals in Addonwell). Waypoint never writes on the PC. Installs stay Nathan's click.

```bash
python3 scripts/addonwell_export.py
```
