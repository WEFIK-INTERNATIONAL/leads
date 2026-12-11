# SETUP.md — install the worker on your machine

Time: about 45 minutes. You need a Linux or macOS machine that is on for the scheduled runs, Python 3.11+, and the
Google account that owns the Sheet. Optional: Node.js 18+ for Lighthouse.

## 1. Get the code and install
```bash
git clone https://github.com/<your-org>/wefik-lead-engine.git ~/wefik-lead-engine
```
```bash
cd ~/wefik-lead-engine && python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
```
Optional extras:
```bash
.venv/bin/pip install -e '.[claude]'
```
```bash
npm install -g lighthouse
```

## 2. Configuration files (never commit them; they are git-ignored)
```bash
cp config.yaml.example config.yaml && cp providers.yaml.example providers.yaml && cp .env.example .env && chmod 600 .env
```
- `config.yaml`: Sheet id, pilot cities and categories, caps, weights. Set `bot_contact_url` to a page or `mailto:` where site
  owners can reach you; it goes in the User-Agent.
- `providers.yaml`: AI providers and limits. Check the live limits in each console. Limits are per
  organization or project, so extra keys from the same account **do not** add capacity. Never create extra accounts to
  get around limits.
- `.env`: keys, one per line. Leave a key empty to switch that feature off.

| Key | Where to get it | What happens without it |
|---|---|---|
| `HF_TOKEN` | huggingface.co → Settings → Access Tokens (read). Accept the terms on the `foursquare/fsq-os-places` dataset page first | Foursquare import is skipped (Overture + OSM still run) |
| `BRAVE_SEARCH_API_KEY` | api-dashboard.search.brave.com | Leads without a website stay "No website in dataset (not fully confirmed)" |
| `GOOGLE_PLACES_API_KEY` | Google Cloud console → enable *Places API (New)* → restrict the key to that API | No live Places check (confidence relies on site + datasets) |
| `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` | Their consoles (free tiers) | The AI fallback is skipped; deterministic extraction still runs |
| `ANTHROPIC_API_KEY` | console.anthropic.com | Tier 3 off (it is also off by default) |

## 3. Service account for the Sheet
1. In Google Cloud console create a project (or reuse one), enable **Google Sheets API**.
2. IAM → Service accounts → Create. No roles are needed. Keys → Add key → JSON.
3. Store the JSON **outside the repo**:
   ```bash
   mkdir -p ~/.config/wefik && mv ~/Downloads/<key>.json ~/.config/wefik/service-account.json && chmod 600 ~/.config/wefik/service-account.json
   ```
4. Open the Sheet → Share → add the service account's email (`…@….iam.gserviceaccount.com`) as **Editor**.
   Share the Sheet only with named people. Keep "General access" set to **Restricted** (no link sharing).

## 4. Build or repair the Sheet
```bash
.venv/bin/wefik sheet init
```
This creates or repairs all 23 tabs with formatting, dropdowns, protections, views, charts and sample rows. It is safe
to re-run, and it never deletes your data rows. The `SAMPLE-xx` demo rows are removed automatically on the first real push.

## 5. Apps Script (the Sheet's menu)
1. In the Sheet: Extensions → Apps Script. Delete the default `Code.gs` content.
2. Paste `apps_script/Code.gs`. Project Settings → tick "Show appsscript.json", then paste `apps_script/appsscript.json`.
3. Save, reload the Sheet, open **WEFIK → Install edit helper**, and accept the permissions. Every team member does
   this step once.
4. On the Config tab, an admin fills `SENDER_NAME` and `SENDER_ADDRESS` (both are required before any email) and lists
   `ADMIN_EMAILS`. `SEND_ENABLED` stays FALSE until you are ready. Before that, only Gmail drafts are made.
   (With clasp instead: copy `apps_script/.clasp.json.example` to `.clasp.json`, then `clasp push`.)

## 6. Try it, then schedule it
```bash
.venv/bin/wefik run --dry-run --limit 20
```
```bash
.venv/bin/wefik run --limit 50
```
```bash
.venv/bin/wefik status
```
Then schedule it with systemd (recommended):
```bash
mkdir -p ~/.config/systemd/user && cp deploy/wefik-worker.* ~/.config/systemd/user/
```
```bash
systemctl --user daemon-reload && systemctl --user enable --now wefik-worker.timer
```
```bash
loginctl enable-linger "$USER"
```
Or use cron: see `deploy/crontab.example`.

Logs: `logs/worker-YYYY-MM-DD.log`. Each run's summary is also written to the Daily Report and AI & Cost Usage tabs.

## 7. Before going wider than the pilot
Pilot scope: Salons & Beauty, Healthcare and Education in Pune, Bengaluru and Hyderabad. Spot-check 100 Auto-Verified
leads by hand (call or open the site). When at least 95% are correct, add cities or categories in `config.yaml`.
