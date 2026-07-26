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

CREATE TABLE IF NOT EXISTS market_bar (
  symbol TEXT NOT NULL,
  bar_date TEXT NOT NULL,
  open REAL NOT NULL,
  high REAL NOT NULL,
  low REAL NOT NULL,
  close REAL NOT NULL,
  volume INTEGER NOT NULL,
  provider TEXT NOT NULL,
  fetched_at TEXT NOT NULL,
  PRIMARY KEY (symbol, bar_date, provider)
);

CREATE INDEX IF NOT EXISTS market_bar_symbol_date_idx
ON market_bar(symbol, bar_date DESC);

CREATE TABLE IF NOT EXISTS fundamental_snapshot (
  id TEXT PRIMARY KEY,
  symbol TEXT NOT NULL,
  period_end TEXT NOT NULL,
  period_type TEXT NOT NULL,
  taxonomy TEXT NOT NULL,
  currency TEXT NOT NULL,
  metrics_json TEXT NOT NULL,
  metric_provenance_json TEXT NOT NULL DEFAULT '{}',
  is_stale INTEGER NOT NULL DEFAULT 0,
  source_item_id TEXT REFERENCES source_item(id) ON DELETE SET NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS http_cache (
  cache_key TEXT PRIMARY KEY,
  provider TEXT NOT NULL,
  fetched_at TEXT NOT NULL,
  ttl_seconds INTEGER NOT NULL,
  status_code INTEGER NOT NULL,
  body BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS provider_run (
  run_id TEXT NOT NULL,
  provider TEXT NOT NULL,
  status TEXT NOT NULL,
  requests_used INTEGER NOT NULL,
  expected_count INTEGER NOT NULL,
  succeeded_count INTEGER NOT NULL,
  fallback_count INTEGER NOT NULL,
  latest_data_at TEXT,
  warning TEXT,
  PRIMARY KEY (run_id, provider)
);
