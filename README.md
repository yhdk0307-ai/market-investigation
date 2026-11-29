# market-investigation

Public market prices (VT, USD/JPY), fetched by GitHub Actions every 15 minutes during US market hours. No API keys, no personal data.

- `data/<name>.csv` — daily closes (finished trading days)
- `data/<name>_latest.json` — latest quote (about 15 minutes delayed)

Sources: Yahoo Finance chart API, with Stooq as a fallback.
