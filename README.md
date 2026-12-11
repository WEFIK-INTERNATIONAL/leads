# WEFIK Lead Engine v2

Finds Indian small businesses that need a website or a better one. It verifies every contact with proof and puts
the results in one Google Sheet, which is the team's only interface.

```
open datasets ──► S0 import ─► S1 dedupe ─► S2 website? ─► S3 contacts ─► S4 audit ─► S5 verify ─► S6 score
(Overture, FSQ, OSM)                                                                    │
                                     Google Sheet ◄── S7 push (batched, team columns never overwritten) ◄─┘
                                          │                 S8 drafts (verified facts only)
                                          └── Apps Script: menu, review helpers, Gmail drafts, gated sending
```

**Priorities, in order:** accuracy and authenticity > volume of verified leads > minimum AI/API spend > simplicity.

## Hard rules (enforced in code and tests)
- **Nothing is guessed.** No guessed emails, owner names or phones. Missing data stays empty with status `Not available`.
- **Evidence or reject.** Every contact value keeps the source URL and the exact snippet. Code confirms that the snippet
  exists in the fetched page or dataset record and contains the value (`src/wefik/evidence.py`). AI proposals go
  through the same gate and are discarded if they fail.
- **Nothing is silently dropped.** Duplicates, closed, failed and DNC records go to the Rejected tab with a reason.
- **Polite crawling.** robots.txt, a per-host delay, a clear User-Agent, no logins or captchas. Google Maps and Facebook
  are never fetched.
- **Licences first.** See [SOURCES.md](SOURCES.md). For Google Places only `place_id` and yes/no check results are stored.
- **Free AI tiers get public business data only.** Claude (Tier 3) is off by default.
- **Sending is OFF** until an admin enables it. Drafts are the default, with a cap of 20 per day and spaced sends. Unsubscribes go to DNC
  (permanent). "DND Checked = Clear" is required before "Ready To Call".
- **Secrets** live in `.env` (git-ignored). The service-account JSON lives outside the repo.

## Quick start
```bash
python3.11 -m venv .venv && .venv/bin/pip install -e '.[dev]'
```
```bash
cp config.yaml.example config.yaml && cp providers.yaml.example providers.yaml && cp .env.example .env
```
```bash
.venv/bin/wefik sheet init
```
```bash
.venv/bin/wefik run --dry-run --limit 20
```
```bash
.venv/bin/pytest -q
```
Full steps: [SETUP.md](SETUP.md). Team guide: [USER-GUIDE.md](USER-GUIDE.md). Tests: [TEST-REPORT.md](TEST-REPORT.md).

## Layout
| Path | What |
|---|---|
| `src/wefik/sources/` | Overture (S3/pyarrow), Foursquare (DuckDB + Hugging Face), OSM (Overpass), category taxonomy |
| `src/wefik/stages/` | `ingest` (S0–S1), `presence` (S2), `extract` (S3), `audit` (S4), `verify` (S5), `score` (S6), `drafts` (S8) |
| `src/wefik/sheet/` | Sheet schema (single source of truth), layout and `sheet init`, views, sync (S7) |
| `src/wefik/ai/router.py` | AI router: tiers, ledger, cache, cooldown/failover, balancing, schema validation |
| `src/wefik/crawl.py`, `evidence.py`, `budget.py` | Polite fetcher, evidence gate, hard caps + dry-run |
| `apps_script/` | Sheet UI (menu, edit helpers, Gmail drafts, gated sending, reply/bounce/unsubscribe) |
| `deploy/` | systemd service + timer, crontab example |
| `tests/` | Offline tests with fixtures (no network) |

## Commands
`wefik sheet init` · `wefik run [--dry-run] [--limit N]` · `wefik stage <import|dedupe|presence|extract|audit|verify|score|places|push|drafts|report>` · `wefik status`

Console output stays short. Details go to `logs/worker-YYYY-MM-DD.log` and the Daily Report tab.

Attribution: contains data from Overture Maps Foundation, Foursquare Open Source Places (Apache 2.0) and
© OpenStreetMap contributors (ODbL).
