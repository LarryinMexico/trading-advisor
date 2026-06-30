# Architecture

`trading-advisor` is a local-first research harness. V0 proves the repo shape,
data contracts, SQLite retrieval, and fixture-driven report generation before any live API work.

## V0 flow

```text
fixtures
  -> normalize source items
  -> store source metadata and chunks in SQLite
  -> retrieve evidence with FTS5
  -> combine evidence with config/watchlist.yml
  -> build report payload
  -> render JSON and HTML files
```

The daily report path must preserve the configured watchlist even when the fixture set has no
matching source evidence for a ticker. Missing-evidence rows use a `watch` stance and explicit
warnings so report coverage is visible instead of silently dropping tickers.

## Boundaries

The system stops at decision-support research reports. It can express a research stance
of `buy`, `hold`, `sell`, or `watch`, but it must not produce executable trading instructions,
position sizing, portfolio allocation, broker integration, or autonomous rebalancing.

## Provider strategy

V0 runs without external APIs. Later provider adapters may add low-key-dependency sources such
as RSS, SEC data, Stooq-style market data, Groq, Gemini, or Ollama. Provider names, model names,
quota limits, and live API enablement must remain configurable.

OpenAI paid API services are not part of this project.

Optional LLM synthesis is a post-processing layer over the deterministic report. It may add an
executive summary, key points, and risk notes, but it must not overwrite ticker stances,
confidence, source ids, or evidence attribution. When live LLM access is disabled or fails, the
pipeline attaches a local deterministic fallback synthesis and still writes the report.

## First live-data adapter

Stooq daily CSV is the first keyless market-data adapter. It normalizes daily OHLCV CSV rows
into `SourceItem` market evidence. Tests use local CSV fixtures, while live downloads require
an explicit `--use-stooq-live` flag. When Stooq returns a browser-verification or otherwise
unparseable response, the daily pipeline attempts a no-key Yahoo chart fallback for the same
market-data slot.

RSS XML is the first keyless text evidence adapter. Tests use local RSS fixtures, while live
downloads require explicit `--rss-url` arguments or `--use-config-rss-feeds` for URLs stored
in `config/rss_feeds.yml`. Configured RSS feeds are not fetched by the default command. RSS
items are ticker-tagged against the configured watchlist and dropped when they do not mention
a configured symbol or known alias. Ticker aliases live in `config/symbols.yml`; persistent RSS
feed URLs live in `config/rss_feeds.yml`.

The Federal Reserve feed is categorized as macro. Items without direct ticker matches are
stored against SPY, QQQ, and TLT so they remain broad market context. CNBC news still requires
a configured ticker or alias match. The parser supports RSS 2.0 and Atom.

SEC EDGAR is the first keyless filings/fundamentals adapter. Tests use local SEC fixtures.
Live SEC access requires explicit `--use-sec-live`, a configured `SEC_USER_AGENT`, and a positive
`MAX_PROVIDER_REQUESTS_PER_RUN`. CIK values live in `config/symbols.yml`; they are not hardcoded
in collector code.

## Weekly flow

The weekly pipeline reads source items already accumulated in SQLite for the report date and
preceding six calendar days. It does not call external providers. It compares each ticker stance
with the latest earlier weekly report stored in SQLite, then renders JSON and HTML.

## Delivery flow

Email delivery validates the generated report before opening an SMTP connection. A report must
contain a complete watchlist, live Groq synthesis without fallback, and sufficient source
evidence. Gmail SMTP sends a concise HTML digest as the message body and attaches the full HTML
report plus the JSON payload.

The scheduled GitHub Actions workflow restores SQLite from the newest available state artifact,
generates a report, uploads state/report artifacts, and only then attempts email delivery.
Generated databases and reports never enter Git history.

## Retrieval strategy

V0 uses SQLite + FTS5. Embeddings and vector databases are deferred until local retrieval is
insufficient and a free or local embedding path is selected.

## Evidence selection

Daily reports score evidence before rendering ticker rows. Ticker-specific sources are labeled
`direct` and ranked ahead of broad-market context. Market-wide sources from symbols such as
`SPY`, `QQQ`, or `TLT` may be attached as `market_context`, but they do not count as direct
ticker evidence. Report JSON preserves `evidence_sources` with relationship, provider, source
type, total score, relationship score, relevance score, freshness score, and quality score for
each selected source.

Evidence selection deduplicates repeated sources before rendering. The source key preference is
URL, then provider/external id, then source id. Direct evidence and market context can use
separate minimum score thresholds so weak or stale context does not crowd out ticker-specific
evidence.
