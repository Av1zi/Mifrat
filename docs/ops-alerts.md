# Scrape console and daily phone report

What runs where, and the one-time setup only the owner can do (dashboards
and secrets). No secret ever goes into git or a GitHub workflow.

## What you get

- **`/admin/`**: the scrape console on the live site, behind a password
  the Worker checks (no Cloudflare Access, no card). It has these tabs:
  - Tonight: open problems, the last 30 hours of crawls on an Israel-time
    timeline, one card per vendor with a 14-crawl sparkline
  - Calendar: a month grid (‹ › to page through the last 120 days); each
    day is one night with a chip per vendor; click a day for its crawls
  - New: new products, a vendor started selling, back on sale
  - No longer sold: gone everywhere, a vendor stopped, missing once
  - Prices: moves of 5% or more over 14 days
  - Catalog: offers per vendor (fresh vs stale), one card per category
    (how many products 1 / 2 / 3+ vendors sell, vendor split, price range,
    stock), the quality queue
  - Header: **Reload** fetches the newest deployed report; **Rebuild report**
    regenerates it from the latest scrapes (needs `GH_DISPATCH_TOKEN`)
  - Reports: wrong specs and bugs sent by visitors, with a Done button
  - Alerts & runs
- **A daily scrape report at 10:00 Israel time**, one line per vendor. It is
  silent when every line is ✅ and buzzes once when anything is ⚠️ or ❌.
  **This is the only phone message**: problems are included in this report,
  not sent separately, even when urgent. No reminders or "Resolved" pushes.
  If the report data is unavailable, the daily message says so instead.
  If ntfy rejects the push (rate limit, outage), every later half-hour tick
  retries the same day's report, so a rejection delays it instead of losing
  it; a new day never sends the previous day's report.
- **Live problems on `/admin/`**: half-hourly checks and Nano run events
  still update the console without sending extra messages.

- **An email only when something stays broken.** `problem-alert.yml` checks
  every hour and comments on one GitHub issue when a workflow or the site build
  has been failing for 3 hours, or an active shop has missed two nights. Each
  problem is reported once and recovery is silent. Turn off GitHub's own email for
  every failed run at [notification settings](https://github.com/settings/notifications)
  (Actions). Rules: `scripts/problem_alert.py`.

## How it works

```
data/raw/** + catalog ──normalize-and-deploy──► python -m scraper.ops.report
                                                ──► data/ops/status.json, changes.json, memory.json
site build (copy-data.mjs) ──► /admin/data/{status,changes}.json   (Worker checks ADMIN_PASSWORD)

Worker cron */30 ──► rules.ts evaluate() ──► ops_alerts (D1) ──► /admin/
                └──► 10:xx Israel, once a day ──► daily report ──► ntfy ──► Healthchecks ping
Nano scrape unit ──OnFailure / ExecStartPost──► nano/ops_notify.sh ──► POST /api/ops/event
                                                  (Worker down? local journal only)
```

- `scraper/ops/` records facts only: every crawl (start, end, items, new,
  gone, missing, partial, misfiled, two crawls in one file). "Not scraped" and
  "late" depend on the clock, so `site/src/ops/rules.ts` decides them when
  read. A report that stopped updating is itself an alert.
- An owner-reviewed collection pause is separate from a missed nightly run:
  the console/cards/daily report show the reason and retain stale-crawl evidence.
  Paused home vendors do not contribute to "Nano down?"; blocks, stale reports
  and offers falling out of the stale-forward window remain visible problems.
- Each cron tick also reads the newest completed `normalize-and-deploy` run
  on main from the public GitHub Actions API (no token needed; it uses
  `GH_DISPATCH_TOKEN` when set). A failure opens "Normalize failed" with the
  failed step and the run link. A failed normalize publishes no new
  `data/ops`, so a crawl that landed after the last report is invisible:
  a "not scraped" alert then says it is unverified (2026-11-13: Ivory and
  Yahav were scraped but unpublished).
- Nano events use `ksp_eilat`, `ksp_detail` and `ksp_covers` as phase keys
  in the existing run table. A successful regular snapshot cannot clear an
  optional phase's block. Crawler results, not Scrapy's process exit status,
  identify blocks/crashes. The report tracks regional prices separately from
  regular prices. Ivory retired its Eilat category crawl on 2026-11-25.
  The cloud job checks every current builder listing on its product page.
  The console separates attempts this night, fresh prices and verified
  prices within 72 hours. Older offers keep their stale flags. A mixed-age
  set requires a full pass, an unexpired match for every listing and fresh
  observations this night to clear the warning. Legacy reports without
  attempt counts retain the previous rotation check. Partial coverage still warns.
- Immediate block-event ingestion updates that alert only. Unrelated open
  alerts are resolved only by the cron's full health evaluation.
  Neither ingestion nor evaluation sends individual phone notifications.
- Lifecycle rules (owner, 2026-11-12): a listing absent from one crawl is
  *missing*. One absent from two crawls, at least 36 h apart, is *gone*. A
  partial crawl never counts an absence. The 36-hour clock begins at the first
  valid missing crawl, not the last sighting; a sighting in a partial crawl
  still resets the absence streak.
- A crawl belongs to the night it started in. The file name does not matter
  (the old `run_tms.sh` appended two nights to one file).

## One-time setup

1. **ntfy app.** Install ntfy (iOS/Android) and make a free account on
   ntfy.sh. Reserve a long random topic, for example
   `mifrat-` plus 20 random characters. Create an access token (Account →
   Access tokens). Subscribe to the topic in the app. Anyone who knows the
   topic name can read it, so treat the name like a password.
2. **Worker secrets.** Set these in Cloudflare → Workers & Pages → mifrat →
   Settings → Variables and secrets, all of type *Secret*:
   - `NTFY_TOPIC_URL` = `https://ntfy.sh/<your topic>`
   - `NTFY_TOKEN` = the `tk_...` token. Recommended: Workers share outgoing
     IPs, and ntfy.sh rate-limits anonymous senders per IP.
   - `OPS_INGEST_TOKEN` = a long random string. The Nano uses the same value.
   - `ADMIN_PASSWORD` = the password for `/admin/`. Use a long one; the
     browser remembers it. Any username works. Without this secret
     `/admin/` stays locked for everyone, and 10 wrong tries lock an IP out
     for 10 minutes.
   - `GH_DISPATCH_TOKEN` = optional, for the **Rebuild report** button.
     On GitHub go to Settings → Developer settings → Fine-grained tokens →
     Generate. Repository access: only `Av1zi/Mifrat`. Permissions:
     Actions → Read and write (nothing else). The button starts the
     `ops-report` workflow, which regenerates `data/ops` and redeploys the
     site; the page waits and reloads itself (about 3-5 minutes). Without
     the token the button says how to set it.
   - `HEALTHCHECK_URL` = optional, from step 5.
3. **D1 tables.** From `site/`, with your own wrangler login, run
   `npx wrangler d1 migrations apply mifrat-lists --remote`. This applies
   `migrations/0002_ops.sql`. The tables go in the existing short-link
   database.
4. **Log in.** Open `https://mifrat.me/admin/`. The browser
   asks for a username and password: type anything as the username and
   your `ADMIN_PASSWORD`. Add it to your phone's home screen. (Cloudflare
   Access was the first plan; Zero Trust asks for a card, so the Worker
   does the login itself.)
5. **Healthchecks.io (optional).** Free account. Create a check with period
   1 day and grace 1 hour. Put its ping URL in `HEALTHCHECK_URL` to record
   daily delivery, but do not attach an ntfy integration for daily-only messages.
6. **Uptime (optional).** In UptimeRobot (free), add an HTTP monitor on
   `https://mifrat.me/data/site/meta.json` every 5 min, with
   no ntfy webhook. This tracks outages independently without extra phone pushes.
7. **Other notification sources.** If previously enabled, disable the ntfy
   integrations in Healthchecks/UptimeRobot/Cloudflare and GitHub Mobile
   Actions notifications. These are separate services, not controlled by the
   Worker; changing this code cannot silence them.
8. **Nano.** See `nano/NANO_README.md`, "Phone alerts".

## Test it

- Daily report text from real data, without sending: from `site/`, run
  `npx tsx` with a small script calling `dailyReport(status, evaluate(status,
  now), now)`.
- Send a test push: in the Worker dashboard (Settings → Triggers → Cron),
  use "Trigger". From 10:00 Israel it sends the day's report unless it was
  already delivered; before that it updates console findings only and sends
  nothing.
- A report that did not arrive: the Worker logs `ntfy rejected the push:
  <status>` (run `npx wrangler tail`). Status 429 with body code `42908`
  means ntfy.sh's free daily message quota for the shared visitor IP is
  spent; later ticks keep retrying, but the free tier can stay blocked for
  hours. ntfy Pro or a self-hosted ntfy removes the shared-IP quota.
- Nano: `nano/ops_notify.sh pc-parts-il-ksp.service success` posts an `ok`
  run, which then shows under Alerts & runs.

## Gates

### Addressing open check warnings

Operations counts the full catalog QA backlog from the latest normalize.
The public QA page shows a bounded sample. To review the full backlog
locally, run normalize and open the QA workbench in the same checkout.
It reads the matching run's ignored `tmp/qa-replay.json`, with build inputs,
raw conflicts, rejected values, open and closed cases, and dismissal evidence.
Copy that file to an ignored path before a rebuild to keep the previous replay.
The workbench's **audit only** filter shows comparisons that do not add an
open question: a losing copy from matching, an inferred model string, a port
filter already covered by the list, or a lower-ranked observation where the
reported spec has qualified source evidence.
The raw evidence remains in the replay, and the admin panel counts these
comparisons separately from open cases and audited automatic closures.

New spec dismissals record the displayed disagreement, its field evidence,
and the published value in `data/matching/qa_dismissal_evidence.json`. A
changed disagreement reopens for review. Existing spec dismissals retain
their effect, and the workbench flags their missing evidence. Review the
field before reopening a legacy dismissal, which covers all its disagreements.

The private quality panel shows new, recurring and reopened product–field
decisions and newly unknown applicable fields. Counts are paired with their
applicable-product denominators and rates per 1,000. Audit totals apply to
the reviewed sample. Critical identity or compatibility findings appear
with the usual findings and in the existing daily report.

Read the full detail in `data/ops/checks.json`, then reproduce it using the
named check under `scripts/`. Fix the source rule or the affected data,
not the check level, budget or alert state. A quality warning does not stop
other vendors' fresh prices from publishing.

Run the ledger check against the catalog and QA output from the same
normalize run (`--catalog` and `--qa` for an isolated replay). The check
reports exact listings that are temporarily missing or backed by an expired
snapshot from a reviewed pause separately from orphaned entries.
The workbench records current listing keys when saving an override so the
checker can verify a temporary absence if the product later disappears.
New dismissals require a case that still exists in the workbench.

For owner-reviewed decisions that should keep working when a gone listing
returns, record the exact decision and review time in
`data/matching/ledger_retention.json`. The checker replays the saved snapshots at
that time and requires a confirmed gone state. A retained blocked pair stays in
the matching ledger. Only the reviewed gone endpoints are outside the existing
budget. The budget counts pairs, so a single listing with several vetoes can
produce several findings when it ages out of the freshness window. Add a review
for the newly confirmed endpoint if the other endpoint already has a review.
The checker combines evidence from the separate review dates. A retained override stays in the overrides ledger and follows its
returning listing across product IDs when the category and part number agree.
If the listing reappears in the crawl but fails to reach its correction, the
checker reports it again.

For historical QA dismissals whose cases no longer exist, the ledger is
human-owned: obtain owner approval before cleanup. Normalize first, then
preview `python scripts/clean_qa_dismissals.py`. With approval, apply using
`--apply --archive <new-json-path>` and use repeatable `--key` for a reviewed
subset. The tool requires the uncapped replay for the exact catalog and checks
that its inputs still match before taking an archive. It saves the archive
before replacing the ledger. Current cases (including dismissed ones), pid aliases,
fuzzy decisions and inactive entries are preserved. Re-run normalize and
`scripts/check_ledgers.py` afterwards. Never bulk-dismiss current cases to
clear an operations warning.

`python scripts/check_ops_report.py --self-test` (lifecycle rules,
mutation-checked), `python scripts/check_ops_report.py` (file budgets,
one run), `bash scripts/check_ops_notify.sh` (Nano notifier, stubbed),
`site/test/ops.test.ts` and `site/test/ops-worker.test.ts` (rules, report,
daily-only delivery, dedupe, DST, auth).
