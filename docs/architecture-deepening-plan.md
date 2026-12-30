# Plan: deepening the most-churned modules

**Design approved 2026-11-09.** Only §0 was recorded as shipped at the time.
Recheck each proposal against current code before separately taking it up; the
counts below describe the review baseline. The [original plan](https://github.com/Av1zi/Mifrat/blob/4683c04fcfea6063fcd6152dc90ccbf9f8adf041/docs/architecture-deepening-plan.md)
preserves the measurements, call sites, fixtures and proposed interfaces.

## Build order

After §0: **§2 durable keys → §1 membership → §5 sockets → §7 compatibility →
§8 lookup → §6 identity cases → §3 evidence/veto → §4 spec resolution → §9 site
contract → §10 publish checks.** The grouping ledger supplies the retirement
history needed by later consumers.

For each refactor, compare `data/catalog.json`, `data/review_queue.json`,
`data/spec_gaps.json` and `data/site/**` byte-for-byte against the same inputs
under the default hash seed and `42`. Keep ids stable. Test at the interface
with Python `scripts/check_*.py --self-test` or site Vitest; wire checks into
both relevant CI suites. Record each separately shipped behavior delta in local `decisions.md`.

## 0. Product id length (done 2026-11-09)

305 of 4,409 ids exceeded the site's 80-character limit (maximum 141). Builds
could not save them. Raising the short-link input limit to 200 kept the same
character allowlist and all existing product ids.

## 1. Grouping ledger (module done 2026-12-30: `scraper/grouping.py`)

Still open: aliases for the part-number, barcode and model-code merges.

One module owns listing membership, reverse index, metadata, moves, releases,
retirements and alias resolution from current retirements plus prior listing
assignments. Tiers still choose evidence, order and survivor; `match_listings`
keeps its return shape. Check blocked pairs on every move, reject retired
destinations and refuse merges of two manual products. Curated products survive.
After byte parity, test dropped QA cases, missing in-run aliases and the tier-6
veto independently. Baseline: one Z890 case lost and 58 unpublished aliases.

## 2. Part-number keys, product id format, durable lookups

Give one module ownership of part-number normalization, product-id minting/parsing
and durable lookup: exact id → alias chain → part-number keys. Nine readers agreed
on 5,017 values except 55 Gigabyte `GV` spellings. Preserve named exceptions if
unifying them would change ids; test Unicode and digit boundaries. Use explicit
SKU fields on the site and actual manual membership for legacy ids. Of 1,107
cached extraction entries, 46 were alias-only and 79 orphaned at the baseline;
verify reachability across extraction, overrides, dismissals and golden fixtures.

## 3. Merge evidence and veto

Expose one relation for positive evidence (model, manufacturer number, verified
retailer bridge, EAN) and vetoes (axis, different maker numbers, critical spec,
blocked pair). Tiers choose when to ask. Test I1 against it but keep I2/I3
independent. [Duplicate fixtures](duplicate-groups-audit.md) cover suffixes,
board editions, fan packs and Box/Tray.

## 4. Spec resolution

Resolve a product and its listings with a list of source adapters; return
specs, provenance, conflicts, issues and gaps. Own provisional merge/anchors,
final merge, fill, cross-check, inference and validation in one place. Preserve
tier exceptions and fuzzy-reference provenance. Backtests and reference audits
should use the same public interface. Prove byte parity with the existing build.

## 5. Socket knowledge

Share canonical socket recognition, chipset/memory tables and validation across
readers. Pin `LGA2011-v3` → `LGA2011-3`, case-sensitive `sTR5`/`sWRX8`/`sTRX4`
lookups and plain LGA2011 DDR3. These were latent fixes: verify the expected
zero catalog delta independently of the refactor.

## 6. Identity case catalogue

Give each identity, duplicate-vendor and naming case one offer shape, emission,
alias remap, public cap and review action. Review the uncapped list; act only on
the implicated listing pairs. The old generic split blocked all pairs in the
product. Current packaging and QA behavior is in the [overview](../PROJECT_OVERVIEW.md#6-normalize-and-match).

## 7. Build compatibility rule table (site)

Drive builder verdicts, passed checks, picker visibility and implied filters
from one rule table. A hard incompatibility hides a part; a warning leaves it
selectable. Proposed alignment: cooler socket and physical fit are errors;
RAM overspeed and PSU headroom are warnings. Test builder/picker agreement for
every rule. `i18n.ts` supplies the text, not the severity.

## 8. Product lookup on the site

Resolve ids through the index and aliases, fetch only needed categories and
return missing ids consistently. Exercise saved parts/builds, compare, home,
product, builder and category compatibility against fixture JSON; a retired id
should not disappear on some pages while resolving on others.

## 9. Site data contract and roster

Extend the schema export to generate public payload types, QA kinds, the
`aio`/`cooler_air` → `cpu_cooler` map, and category/vendor display rosters.
Declare payload shape beside the Python producer; use `check_spec_sync.py`
for drift. UI translations stay in `i18n.ts`.

## 10. Publish run out of workflow YAML (smallest slice only)

The proposal had two parts: make cover backfill return whether it fetched
anything rather than grep logs to decide on re-normalization; share code and
publish check suites with the golden 0/2/1 contract. [The check runner](../scripts/run_checks.py)
now owns suite membership and levels. Preserve narrow publish paths,
`REQUIRE_CLEAN_TREE` and the night window.

## Not chosen

Naming extraction awaited §§1/4; pipeline-wide pytest and shortening product
ids were rejected. Those were review decisions, not new implementation tasks.
