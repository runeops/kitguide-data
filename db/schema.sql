-- Waypoint SQLite schema (structure only; no row data).
-- Source dump of waypoint.db on 2026-11-23.

CREATE TABLE ah_prices(id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL, house TEXT NOT NULL, scanned_at TEXT NOT NULL, min_buyout INTEGER, market_value INTEGER, avg_7d INTEGER, quantity INTEGER, source TEXT NOT NULL, fetched_at TEXT DEFAULT (datetime('now','localtime')));

CREATE TABLE characters(id INTEGER PRIMARY KEY, name TEXT NOT NULL, surname TEXT, region TEXT DEFAULT 'us', owner TEXT DEFAULT 'Nathan', class TEXT, race TEXT, faction TEXT, nickname TEXT, first_seen TEXT DEFAULT (datetime('now','localtime')), UNIQUE(name,surname,region));

CREATE TABLE gold_ideas(id INTEGER PRIMARY KEY, submitted_at TEXT DEFAULT (datetime('now','localtime')), idea TEXT NOT NULL, verdict TEXT, est_profit_copper INTEGER, evidence_json TEXT, outcome TEXT, outcome_at TEXT);

CREATE TABLE news_seen(id INTEGER PRIMARY KEY, url TEXT NOT NULL, title TEXT, kind TEXT, published_at TEXT, content_hash TEXT, reported_at TEXT DEFAULT (datetime('now','localtime')), UNIQUE(url,content_hash));

CREATE TABLE snapshots(id INTEGER PRIMARY KEY, character_id INTEGER NOT NULL REFERENCES characters(id), taken_at TEXT NOT NULL, source TEXT NOT NULL, level INTEGER, ilvl REAL, gold_copper INTEGER, gear_json TEXT, talents_json TEXT, professions_json TEXT, is_summary INTEGER DEFAULT 0, extra_json TEXT);

CREATE TABLE watched_items(item_id INTEGER PRIMARY KEY, name TEXT, reason TEXT, added_at TEXT DEFAULT (datetime('now','localtime')));

CREATE TABLE weekly_status(id INTEGER PRIMARY KEY, character_id INTEGER NOT NULL REFERENCES characters(id), reset_week TEXT NOT NULL, item TEXT NOT NULL, status TEXT NOT NULL, detail TEXT, recorded_at TEXT DEFAULT (datetime('now','localtime')));

CREATE INDEX ix_ah ON ah_prices(item_id,house,scanned_at);

CREATE INDEX ix_snap ON snapshots(character_id,taken_at);

CREATE INDEX ix_week ON weekly_status(character_id,reset_week);

-- Journey summary (durable per-character rollup; kept after 30-day raw prune).
CREATE TABLE journey_summaries (
  character_id INTEGER PRIMARY KEY REFERENCES characters(id),
  owner TEXT,
  name TEXT,
  surname TEXT,
  class TEXT,
  level INTEGER,
  ilvl REAL,
  gold_copper INTEGER,
  professions_json TEXT,
  legacy_ids_json TEXT,
  legacy_count INTEGER,
  first_seen TEXT,
  last_login_ct TEXT,
  last_level_up_at TEXT,
  last_snapshot_at TEXT,
  attunement_json TEXT
);

-- Companion read-model views (deterministic export uses these or an equivalent query).
CREATE VIEW v_companion_characters AS
SELECT id, name, surname, region, owner, class, race, faction, nickname, first_seen
FROM characters;

CREATE VIEW v_companion_latest AS
SELECT id, character_id, taken_at, source, level, ilvl, gold_copper, professions_json, is_summary, extra_json
FROM (
  SELECT s.id, s.character_id, s.taken_at, s.source, s.level, s.ilvl, s.gold_copper,
         s.professions_json, s.is_summary, s.extra_json,
         ROW_NUMBER() OVER (PARTITION BY s.character_id ORDER BY s.taken_at DESC, s.id DESC) AS rn
  FROM snapshots s
  WHERE s.source NOT IN ('journey-summary', 'pc-inventory')  -- inventory rows carry no level/gold
) x WHERE rn = 1;

CREATE VIEW v_companion_trends AS
SELECT s.character_id, s.taken_at, s.source, s.level, s.ilvl, s.gold_copper, s.id AS snapshot_id
FROM snapshots s
WHERE s.source != 'journey-summary'
  AND (s.level IS NOT NULL OR s.ilvl IS NOT NULL OR s.gold_copper IS NOT NULL);

CREATE VIEW v_companion_weekly AS
SELECT w.id, w.character_id, w.reset_week, w.item, w.status, w.detail, w.recorded_at
FROM weekly_status w;

CREATE VIEW v_companion_watched AS
SELECT item_id, name, reason, added_at FROM watched_items;

