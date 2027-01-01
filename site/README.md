# Mifrat site

Static Vite + TypeScript, no UI framework. Browsing, filtering and compatibility
run in the browser over `data/site/*.json`. Worker + D1 handle short build
links and private operations—not a dynamic catalog. [System map](../PROJECT_OVERVIEW.md)
and [operations setup](../docs/ops-alerts.md) explain those boundaries.

## Local development

From the repository root:

```bash
npm --prefix site install
npm --prefix site run dev
npm --prefix site run build
```

Dev/build copy `../data/site/` and referenced images into `public/`; build
typechecks and writes `dist/`. A normal clone includes catalog data. If absent,
obtain current data or run normalize in an appropriate validation environment.
Do not regenerate a production catalog just to start the frontend.

## Data and behaviour contracts

- Fetch same-origin category JSON lazily; schema metadata is generated from
  `scraper/specs/schema.py`, not discovered by the UI. New public fields need
  `scraper/site_data.py`'s trimming allowlist.
- `scripts/split-data.mjs` splits two files at build time: the retired-id map
  leaves `meta.json` for `aliases.json`, and `history/recent/` holds the weeks the
  price-drop signals read. `data/site/` itself keeps its format.
- Browsers may reuse catalog JSON for 5 minutes, then revalidate it (a 304 costs
  nothing), so a visitor never sees yesterday's prices after a deploy.
- Vendor images are local white-composited WebP; thumbnails are build-derived,
  never committed. The UI does not hotlink vendor hosts.
- In regular mode, category and vendor tables have a separate Eilat price
  column. Compact views, including mobile buy bars, store popovers and search,
  show a highlighted Eilat line. Only observed prices are displayed; regular
  sorts, filters and build totals are unchanged.
- Opening a shared build is view-only until the visitor edits it; it must not
  overwrite their draft. Old product ids resolve through aliases.
- Every page has a real address (`/c/cpu`, `/p/cpu/mpn~cpu~x`, with `~` for the
  `:` of an id), because search engines ignore anything after `#`. After the
  Vite build, `scripts/build-pages.mjs` writes an HTML file for each one with its
  own title, prices and specs (`src/staticPages.ts`), and the sitemap. `app.html`
  is the empty app: the Worker serves it for `/list/<id>` and, as a 404, for
  addresses with no file. It also sends retired product ids on to their new
  address. Links from before 2027 (`/#/p/...`, `/#/build?...`) are converted in
  the browser (`adoptLegacyHash` in `src/state.ts`) and must keep working.
- A deploy may hold 20,000 files on the free plan. The build prints the count.
- Compatibility uses known product facts in `src/build.ts`; unknowns are not
  conflicts. Currency conversion in `src/format.ts` is best-effort and cached;
  failure falls back to ILS.
- QA writes and review decisions remain local. The Worker serves the read-only
  `/admin/#quality` view, with full and sample counts, to authenticated admins.
  Reports are removed from public site paths. Public git files and history
  remain public. A local static server is not access control.

## Checks

```bash
npm --prefix site test
npm --prefix site run lint
npm --prefix site run format:check
npm --prefix site run build # includes typecheck
```

Tests use Node with browser globals stubbed where needed. ESLint has a separate
`tools/lint/` package because it needs the TypeScript JS API absent from the
site compiler; the lint script installs it as needed. Formatting is scoped to
tests/tooling, not a bulk reformat of existing `src/`. CI definitions live in
`.github/workflows/site-checks.yml` and Python checks in `scripts/run_checks.py`;
do not keep a second enumerated CI list here.

### Local browser checks

Install Playwright Chromium for these local-only checks, then build the site:

```bash
pip install playwright
python -m playwright install chromium
npm --prefix site run build
npm --prefix site run smoke
python site/scripts/builder_smoke.py
python site/scripts/eilat_smoke.py
python site/scripts/admin_smoke.py
python site/scripts/header_smoke.py
```

- Route smoke checks bilingual mobile/desktop routes for console errors,
  overflow, empty pages and unexpected 404s. `scripts/screenshots.py` without
  `--smoke` captures the screenshot matrix; its CLI narrows routes/languages/widths.
- Eilat checks both regions and bilingual mobile/desktop markup.
- Admin checks all tabs, layout, search, reload and rebuild/poll interactions
  with stub APIs and a fixed clock: no live dispatch or admin password.
- Header checks glyph proportions, menu bounds and keyboard selection across
  languages/themes/widths; `--out <directory>` saves review screenshots.

## Deploying

Cloudflare Workers Builds deploys every `main` push, code or data. Dashboard
root directory is `site`; `site/wrangler.jsonc` is the **only** config. Run
Wrangler from `site/`, never add a shadow root config.

Static assets serve directly. Only `/api/*`, `/list/*`, `/admin` and `/admin/*` run
the Worker, which the free plan limits to 100,000 requests a day (D1: 100,000 row
writes a day). Browsing keeps working if either runs out; short links do not. Do
not add a route or a per-view write that every visitor triggers without recounting
this. The operations cron runs every half hour. Public
browsing needs no credential; private admin/event ingestion/notifications need
Worker secrets, described in [operations](../docs/ops-alerts.md). The Worker
stays locked without `ADMIN_PASSWORD`. Resource identifiers in config are public;
credentials/session state are not.

## Build sharing

Permanent six-character `/list/<id>` links need a server-side lookup; the codec
in `src/lists.ts` validates/canonicalizes builds and D1 stores insert-only
snapshots. The builder page makes the link only when the visitor asks for it, with
Create link or an export, so unshared builds are never stored; the full URL is the
fallback when the API fails. API security covers same-origin JSON, body/id
bounds, rate limiting, dedupe and daily/lifetime growth caps. Fixed short ids do not replace legacy
long links or shorten product ids.

## Link previews

Chat apps show a picture, a short title and the site's tagline under a `/list/<id>`
link. They read them from the page's HTML, so the Worker (`preview-worker.ts`) fills
in the Open Graph tags for that build. The text does not list parts: the picture does. It also puts the build into the page, and the app
then skips `GET /api/lists/<id>`: opening a link still costs one Worker request.

The picture is `/api/preview/<id>.jpg`. Drawing it on request would exceed the free
plan's 10 ms of CPU, so `scripts/build-previews.mjs` draws every part's card, the
digits and the labels during `npm run build` (about 40 seconds on 4 cores), and the
Worker only joins them (`scripts/preview-jpeg.mjs`). To change the look, edit
`build-previews.mjs`; positions and sizes are in `preview-layout.mjs`, in steps of 8px.

- The regular and Eilat totals match the builder's. A total that leaves out parts
  with no price says how many it covers.
- The picture's address contains the prices, so a price change makes apps fetch it
  again for new messages. Old messages keep the old picture, which shows its date.
- Each part adds one file to the build. The free plan allows 20,000 files; there are
  about 9,200 at 3,040 parts.

## Site statistics

`stats-worker.ts` keeps aggregate counts only. `POST /api/visit` adds one to the
day's row in `ops_meta`; month and all-time totals are sums of those rows. The
browser decides whether it was already counted from the date in `mifrat:visit`,
so no identifier is sent. Browsers matched by `optedOut` (`src/visit.ts`) are
skipped: tracking signals, Claude's test browsers, and any browser left out with
the button on the console's Metrics tab, which shows the totals.
`GET /api/popular` (off, `POPULAR_ENABLED` in `src/popular.ts`) ranks parts
across builds with a link.

`activity-worker.ts` holds the Metrics tab's live, weekly, hot-part and hot-build
counts, also as totals in `ops_meta` (key names in its header). `src/activity.ts`
sends one `POST /api/activity` per 5 minutes while the page is visible, plus one
on leaving when views are waiting; each part or link counts once per browser per
day. View writes stop at 10,000 a day to leave D1 quota for build links, and the
cron deletes live windows after 2 days and views after 90. If any of this changes
what it collects, update the privacy and cookie pages in both languages in the same change.

## Visitor reports

`POST /api/report` stores a wrong or missing spec with the visitor's suggested fix
(the flags on a product's spec sheet) or a bug (footer). `report-worker.ts` keeps each
one as a row in `ops_meta`, with nothing about the sender: 30 a day per address, 200 a
day in all. The console's Reports tab lists them and marks them handled; the daily
phone report says how many are waiting. A suggestion never changes the catalog by
itself: check it, then record it as a cited override in `data/specs/`.

To provision a new environment, from `site/` with the owner's Wrangler login:

```bash
npx wrangler d1 create mifrat-lists
# Put the returned public database id in wrangler.jsonc, then:
npx wrangler d1 migrations apply mifrat-lists --remote
```

The production database already exists; do not recreate it for normal
development or deployment. Applying migrations also provisions ops tables.
Credential setup and production changes require separate owner authorization.
