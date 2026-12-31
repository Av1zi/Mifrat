# Mifrat — project overview

Use the [documentation map](docs/README.md) for task guides and the
[archived overview](docs/archive/2026-11-22/PROJECT_OVERVIEW.md) for historical detail.

## 1. What this project is

Mifrat compares Israeli vendors' offers for one physical PC part. Visitors
browse, compare, inspect price history and build a compatible PC in Hebrew or
English without an account. Git stores the catalog; the browser runs the picker.
Worker + D1 handle shared build links and private operations.

## 2. Big picture — capture, merge, serve

```mermaid
flowchart TD
  nano["Home Nano: TMS, 1PC<br/>nano/"] --> spiders
  cloud["GitHub Actions: Ivory<br/>scrape-cloud.yml"] --> spiders
  spiders["Spiders<br/>scraper/spiders/"] --> raw[("Snapshots<br/>data/raw/")]
  raw --> normalize["Normalize<br/>normalize_and_match.py"]
  decisions[("Human decisions<br/>data/matching/, data/specs/")] --> normalize
  sources["Spec sources<br/>mfr, icecat, extract, xref"] --> normalize
  normalize --> match["Group listings<br/>matching.py, identity.py"]
  normalize --> specs["Merge specs<br/>scraper/specs/"]
  match --> catalog[("data/catalog.json")]
  specs --> catalog
  catalog --> trim["Trim for the site<br/>site_data.py"] --> public[("data/site/")]
  raw --> ops["Crawl report and checks<br/>scraper/ops/, run_checks.py"] --> opsdata[("data/ops/")]
  specs -- "schema.py generates<br/>specSchema.generated.ts" --> site
  public --> site["Static site<br/>site/src/"]
  opsdata --> worker
  site --> worker["Cloudflare Worker<br/>site/worker.ts, ops-worker.ts"]
  worker <--> d1[("D1: build links, ops events, counts")]
```

Every push to `main` makes Cloudflare build and deploy the site.
[AGENTS.md](AGENTS.md#if-you-change-this-also-change-that) lists what must change together.

Ivory/YahavPC run in Actions; TMS/1PC use the home Nano. KSP is a paused home
vendor; Plonter is unscheduled. Spiders are independent of their runner.

## 3. Repository map

| Change | Start here |
|---|---|
| Capture or scheduling | `scraper/spiders/`, `nano/`, `.github/workflows/` |
| Catalog orchestration, grouping | `scraper/normalize_and_match.py`, `scraper/matching.py` (what one listing says), `scraper/grouping.py` (which listings are one product), `scraper/identity.py` |
| Spec facts and source joins | `scraper/specs/`, `scraper/{mfr,icecat,extract,xref}/` |
| Public projection and UI | `scraper/site_data.py`, `site/` (Vite + TypeScript, Worker, migrations) |
| Checks and operations | `scripts/run_checks.py`, `scraper/ops/`, `site/src/ops/` |

## 4. Collection and scheduling

`scraper/run_spider.py` installs one atomic vendor snapshot per scrape night
(21:00 UTC to the next 21:00, named by ending date). Legacy UTC folders remain
readable. A missed night stale-forwards visibly for up to 14 days, then the vendor
is skipped. [Raw storage](data/raw/RAW_README.md) owns snapshot/cover retention.

The [scraping rules](docs/scraping.md#scraping-rules) govern permission and block stops.
[Home runs](nano/NANO_README.md) are sequential in a randomized night window, with
no downtime catch-up; scheduled cloud starts have a hard 09:00 Israel cutoff.
KSP's recovery attempts are consumed and listing/detail timers disabled;
[KSP status](docs/ksp-stream-transport.md) governs further work.

## 5. Detail enrichment

Append-only detail observations add specs and images to listings. Only usable
specs mark a listing complete. `scraper.run_cloud_detail` isolates vendors:
on a first block, stop that vendor, skip images and retain captured specs before
reporting failure. Home detail follows the same source rules; KSP detail exists
but is paused. [Source status](docs/scraping.md#pipeline-and-current-source-status)
explains Ivory's nightly price check for every builder listing and TMS's regional pass.

## 6. Normalize and match

Normalize selects recent snapshots, deduplicates by newest observation, attaches
details, groups listings, builds specs and writes one catalog and its projections.

### Identity and offers

A product is a category, canonical model code and physical variant axes. Compare
full CPU suffixes (`245K` ≠ `245KF`); keep Box/Tray with each listing's own evidence.
A copied retailer C-code or equal price cannot determine packaging. Manual groups
and blocked pairs govern grouping. Maker numbers can distinguish variants; a
retailer SKU alone cannot establish identity. After a split, surviving members
still need connecting evidence. Flag permitted ambiguous joins; fuzzy pairs are
review-only. Names come from identity and validated specs. Retired ids alias to
live successors for links, builds, extraction and history. [Design rationale](docs/merge-identity-plan.md).

Decorated vendor twins can share one displayed offer while retaining aliases and
deal/clearance labels. Plain offers outrank bundle-only ones, even out of stock;
exclude bundle-only history when a plain priced offer exists. An ordinary sale
is not a new-PC deal.

### Specs and prices

[Typed specs](scraper/specs/README.md) own facts, source tier, witnesses and
inference. Unknown stays null; legacy `attributes` are derived. Eilat prices
are observed, never calculated. Inline and legacy separate observations have
their own freshness; they never set regular minima, sorts, totals or history.

## 7. Data artifacts

| Role | Paths |
|---|---|
| Inputs | `data/raw/` observations, cached enrichment, `data/images/` local cover and runner-up |
| Human decisions | `data/matching/` groups/vetoes/dismissals; `data/specs/` overrides |
| Internal output | `data/catalog.json` with listings, products, specs and provenance |
| Public and private outputs | `data/site/` trimmed categories, index, meta, QA sample, spec report and history; `data/ops/` crawl facts, changes and checks |

Generated outputs share a product set and build timestamp where required.
Resolve conflicts by regenerating from merged code and inputs, never by merging
JSON text. Raw observations and images are inputs to that rebuild.

## 8. Website

The [site](site/README.md) loads metadata, search index and just the categories
and history a visitor opens. Schema metadata drives labels, filters and order.
Compare up to four parts within a category; compatibility warns only on known
conflicts. Keep drafts and saved parts local. Most routes use hashes; creating
a `/list/<id>` in D1 requires an explicit action. Opening a shared build preserves
the visitor's draft until they edit; legacy links and aliased ids still resolve.
The API validates origin, body and shape, limits requests, deduplicates and caps
growth. Photos are same-origin white-composited WebP with derived thumbnails;
fetches bound host, redirects, size, time and pixels. Currency falls back to ILS.

## 9. Operations and automation

New raw inputs, cloud-scrape completion and selected catalog code changes trigger
normalization; unchanged inputs can skip it. Publishing workflows separate
read-only builds from narrow write jobs via validated short-lived bundles.
Workers Builds deploys every `main` push. Verify push, CI and served deployment
separately. Code-only checks can run without rebuilding production data.

The [private console](docs/ops-alerts.md) combines crawl and Nano phase events,
lifecycle, full QA backlog and checks. Gone requires two valid absences at least
36h apart; partial crawls never establish absence. The sole phone push is the
10:00 Israel daily report, silent when all is well. On Worker outage the Nano logs locally.

## 10. Constraints to preserve

- `TWISTED_REACTOR` stays first in `scraper/settings.py`; keep both `start()` and `start_requests()`.
- New frontend fields must survive the `site_data.py` trimming allowlist.
- `site/wrangler.jsonc` is the sole Worker config; run Wrangler from `site/`.
- Worker/D1 identifiers are public. Keep credentials and sessions out of git and logs; rotate on exposure.

## 11. How to verify changes

**Launch baseline.** In a clean checkout, record `git rev-parse HEAD` and run
`python scripts/launch_baseline.py` (or add `--json`). This reads committed
reports without crawling, rebuilding or writing results. The catalog source
revision can precede the commit containing its generated files. Compare the
report times and source revision before interpreting a change. The full QA
count includes the public sample. Review candidates can overlap both.
Exit 1 means the recorded publish checks blocked, exit 2 means inconsistent
or missing inputs. A warning alone returns 0. Test the reader with
`python -m unittest scripts.test_launch_baseline`.

**Replaying a catalog.** Use a disposable checkout. CI builds the ignored
`data/pcpartdb/index.json` from a pinned GitHub dataset with
`python -m scraper.pcpartdb refresh`. For an offline replay, supply a verified
copy of that index before normalization. A missing index disables reference
matches and can change QA and ledger findings even when product counts match.
Compare reference coverage before proposing any ledger cleanup.

1. **Collection/pipeline:** one policy-permitted test crawl to ignored `*_test.jsonl`,
   then normalize in isolation. Use fixtures for a paused source and disclose the live gap.
2. Run affected checks and `python scripts/run_checks.py --suite code`. The publish
   suite follows isolated normalize and writes `data/ops/checks.json`. Code/integrity
   failures block; quality warns, escalating after three nights but never to a blocker.
   [Golden fixtures](scraper/specs/README.md#golden-fixtures) distinguish failure
   from churn; both warn centrally. Population loss from a reviewed pause requires
   raw-loader evidence of the skip and prior snapshot age; remaining integrity checks stand.
3. Run `npm --prefix site test`, `npm --prefix site run lint` and `npm --prefix site run build`.

**Docs only:** verify pointers, preserved rules and archives. No crawl or catalog rebuild is needed.

## 12. Glossary

[GLOSSARY.md](GLOSSARY.md) defines the project terms.
