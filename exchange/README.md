# Addonwell exchange

Waypoint writes proposal and suggestion batches under `outbox/<YYYY-MM-DD>/` on the bot's box. That folder is gitignored: the files have no private data, but they are generated output.

Commit-worthy examples of the same formats live in `contract/v1/examples/`.

The player moves files by hand (export the plan from Addonwell, import Waypoint's proposals in Addonwell). Waypoint never writes on the PC. Installs stay the player's click.

```bash
python3 scripts/addonwell_export.py
```

Profession cooldowns for the App (cooldowns/v1, `contract/v1/profession-cooldowns.schema.json`): `python3 scripts/cooldowns_export.py --snapshot snapshots/<date>.json` writes `outbox/<CT date>/profession-cooldowns-<CT date>.json`; move it into the App inbox by hand like the other files.

Profession skill and daily skill and gold history for the App (skills/v1, `contract/v1/profession-skills.schema.json`): `python3 scripts/skills_export.py --mastercraft <box copy>/Mastercraft.lua` writes `outbox/<CT date>/profession-skills-<CT date>.json`; move it by hand the same way.

Raid readiness for the App (raid-readiness/v1, `contract/v1/raid-readiness-exchange.schema.json`): `python3 scripts/raid_readiness_export.py --snapshot snapshots/<date>.json` (a v6 day) writes `outbox/<CT date>/raid-readiness-<CT date>.json`; move it by hand the same way.
