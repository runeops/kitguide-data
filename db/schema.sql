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

