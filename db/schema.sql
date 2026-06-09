PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS source_item (
  id TEXT PRIMARY KEY,
  source_type TEXT NOT NULL,
  provider TEXT NOT NULL,
  external_id TEXT,
  url TEXT,
  title TEXT NOT NULL,
  published_at TEXT,
  fetched_at TEXT NOT NULL,
  summary TEXT NOT NULL,
  raw_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_item_symbol (
  source_item_id TEXT NOT NULL REFERENCES source_item(id) ON DELETE CASCADE,
  symbol TEXT NOT NULL,
  PRIMARY KEY (source_item_id, symbol)
);

CREATE TABLE IF NOT EXISTS memory_chunk (
  id INTEGER PRIMARY KEY,
  source_item_id TEXT NOT NULL REFERENCES source_item(id) ON DELETE CASCADE,
  chunk_index INTEGER NOT NULL,
  chunk_text TEXT NOT NULL,
  UNIQUE (source_item_id, chunk_index)
);

CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
  chunk_text,
  source_item_id UNINDEXED,
  chunk_index UNINDEXED
);

CREATE TABLE IF NOT EXISTS report (
  id INTEGER PRIMARY KEY,
  report_type TEXT NOT NULL,
  report_date TEXT NOT NULL,
  generated_at TEXT NOT NULL,
  provider_json TEXT NOT NULL,
  content_md TEXT NOT NULL,
  content_html TEXT NOT NULL,
  json_payload TEXT NOT NULL,
  UNIQUE (report_type, report_date)
);

CREATE TABLE IF NOT EXISTS recommendation (
  id INTEGER PRIMARY KEY,
  report_id INTEGER NOT NULL REFERENCES report(id) ON DELETE CASCADE,
  symbol TEXT NOT NULL,
  stance TEXT NOT NULL CHECK (stance IN ('buy', 'hold', 'sell', 'watch')),
  horizon TEXT NOT NULL CHECK (horizon IN ('swing', 'long-term')),
  confidence REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
  rationale TEXT NOT NULL,
  UNIQUE (report_id, symbol, horizon)
);
