# Upstox API access and fundamentals refresh

This guide covers the read-only Upstox Company Fundamentals API used by
`value.upstox_loader`. It does not cover order placement or trading APIs.

## Configure access

The loader reads `UPSTOX_ACCESS_TOKEN` from the process environment or the
project-root `.env` file. Store the token there; never paste it into source,
reports, terminal logs, or chat, and do not commit `.env`.

```dotenv
UPSTOX_ACCESS_TOKEN=your_current_access_token
```

Requests use `Authorization: Bearer <token>`. Upstox's token documentation says
an authorization-code access token expires at **3:30 AM the following day**;
the loader does not create or renew tokens. Generate/refresh it through the
registered Upstox app flow when needed. See [Get Token](https://upstox.com/developer/api-documentation/get-token/).

## Fundamentals collected

The API is keyed by company ISIN. The loader gets ISINs from NSE's current
equity master and calls Upstox fundamentals endpoints for profile, key ratios,
income statements, balance sheets, cash flows, share holdings, and corporate
actions and competitors. It requests consolidated and standalone statements;
income statements are requested yearly and quarterly. Detailed full statements
are retained in the raw payload. Competitor data is not a ranking input, but
the full loader requests it by default to preserve available API data. Use
`--skip-competitors` only for ranking-only backfills. A 404 or the documented
invalid-ISIN error `UDAPI1206` marks competitor data unavailable for that stock
and processing continues. The official [Company
Fundamentals API overview](https://upstox.com/developer/api-documentation/announcements/company-fundamentals-api/)
describes the suite. Its Key Ratios endpoint provides P/E, P/B, ROA, ROE, ROCE,
and EV/EBITDA.

Responses are archived in `upstox_fundamentals_history` in
`nse_stock_prices.sqlite3`. Ranking inputs use Upstox only as the fallback after
NSE-derived values and verified staged BSE values. Each source remains marked
in the inventory; vendor values are not promoted to accepted filings.

### What feeds the nine ranking columns

The preview scores P/E, P/B, EV/EBITDA, FCF yield, OCF/EV yield, ROE, ROCE,
debt/equity, and earnings growth. Upstox key ratios can directly supply P/E,
P/B, EV/EBITDA, ROE, and ROCE when higher-priority sources are missing. Annual
PAT history can supply earnings growth; the balance sheet can supply
debt/equity when debt and equity are both present. ROA is downloaded and stored
but is not one of the nine preview metrics.

The loader also archives profile data, quarterly statements, shareholdings,
corporate actions, and statement line items beyond the PAT, operating cash
flow, CapEx, debt, equity, and cash candidates extracted by the inventory.
Those raw fields are available for later analysis but do not each map to a
ranking column. The competitors endpoint is excluded by default and is not used
by Value ranking.

FCF yield and OCF/EV yield are not supplied by the Key Ratios endpoint. The
ranking currently derives them from aligned NSE TTM filings and market inputs.
Although the Upstox quote module has a yield calculator, its current collector
passes no shares-outstanding value into market-cap calculation, so that path
does not currently fill those two Upstox yield fallback columns.

## Rate limits and retry behavior

Upstox documents Standard API limits of **50 requests/second, 500/minute, and
2,000 per rolling 30 minutes**, per API and user. HTTP 429 (`UDAPI10005`) means
the limit was exceeded. Upstox says to stop requests, wait for the window to
reset, use backoff, and avoid repeated breaches, which can temporarily suspend
API access. See [Upstox Rate Limits](https://upstox.com/developer/api-documentation/rate-limiting/).

This loader uses safety ceilings of **45/second, 450/minute, and 1,800 per
rolling 30 minutes**, persists its request-start timestamps in SQLite across
loader runs, and defaults to one worker with a 1.25-second request gap. The
persistent limiter covers requests made by this loader; other tools using the
same Upstox user/API should be kept within the remaining shared allowance.

The loader stops starting requests after HTTP 429 and saves any responses
already received. It records endpoint errors on the symbol status row and marks
the stored payload partial. After the limit window has reset, rerun with
`--resume`; that skips only complete payloads for the current snapshot date.
`Retry-After`, when returned by Upstox, is written into the error message.
Always read the printed `partial`, `rate-limited`, `paused`, and `failed`
counts; a saved database row does not by itself mean every endpoint succeeded.
The first run after introducing this persistent limiter cannot account for API
requests made by older loader versions. After the earlier HTTP 429 batch, wait
at least 30 minutes from its last request before starting a retry if Upstox did
not provide a longer `Retry-After` value.

## Run commands

From the project root:

```bash
# Small pilot, at the documented-safe defaults
python3 -u -m value.upstox_loader --limit 5

# Inspect the ranking-focused resume scope, then run it (competitors excluded)
python3 -u -m value.upstox_resume_incomplete --dry-run
python3 -u -m value.upstox_resume_incomplete
```

The resume helper is for ranking fields and skips competitors. The full loader
includes competitors by default; use `--skip-competitors` only for a
ranking-only backfill. Do not run the helper while another fundamentals load
is active.

Each company currently requires up to 13 endpoint requests by default, or 12
with `--skip-competitors`, so a full-universe refresh spans multiple rolling
windows. Start with a pilot and monitor the terminal progress output. Do not
start parallel fundamentals refreshes with the same Upstox user/API token.

The loader archives data only. To make newly archived values available to the
review ranking preview, rebuild the input inventory and then the preview:

```bash
python3 -u -m market_analytics.value.population_pipeline --step normalize
python3 -u -m market_analytics.value.population_pipeline --step rank
```

These commands write the provisional review preview; they do not publish
production ranks.
