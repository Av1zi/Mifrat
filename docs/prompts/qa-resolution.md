# Resolve catalog QA cases

For an owner-requested **ledger pass**: correct or dismiss every case the evidence
settles. Leave the rest open with the specific fact the owner needs to decide it.
For the Windows helper workflow use the [Haiku prompt](qa-resolution-haiku.md).

## Establish the queue

Read local `AGENTS.md` and `decisions.md`, the [glossary](../../GLOSSARY.md),
[scraping rules](../../README.md#scraping-rules) and [QA tool](../../scraper/qa_tool.py).
Record git status and preserve existing work. Use a single writer for ledgers;
any independent reviewers return evidence. Use an isolated checkout for rebuilds.

Count open workbench cases by kind/category and save `python scripts/report_identity_delta.py`
before editing. The workbench reads the matching run's `tmp/qa-replay.json` and
real pairs from `data/review_queue.json`. The public sample is read-only in the
workbench. Rebuild in isolation for a full pass. Use the actual
case id, product id and `offers[].key` to find original listings in `data/catalog.json`.

## Evidence standard

- **Identity:** read each listing's own maker part number or EAN; verify the exact
  SKU and axes on the manufacturer's page or datasheet. Check suffix, packaging,
  colour, edition, revision, capacity and pack/kit count. Distinct maker numbers
  under one model, or distinct EANs listed separately by one vendor, distinguish
  variants. A maker number outweighs a stray title word; a 13-digit 1PC `מק״ט` is a barcode.
- **CPU packaging:** own title, then own attribute, then supported maker number
  (Intel `BX`/`CM`, AMD ordering code). Default Box is identity-only and flagged.
  A copied TMS C-code or equal price is not evidence. Keep Box and Tray separate.
- **Spec:** require the manufacturer's exact-SKU value, or two independent sources
  that print that SKU and agree. Cite the label, metric, value and source. Leave
  family-only, contradictory or unverified evidence open; name the missing proof.
- **Sources:** use local listings, `data/raw/detail/`, `data/detail_scraped/` and
  manufacturer/Icecat/xref/reference/extraction stores first. For permitted web
  checks, use the catalog URL or exact maker number and read the actual page.
  Snippets are leads. A gone vendor page can still be checked against a maker sheet.

## Live verification

Follow current source permission, location, window and block rules. **KSP and
other paused sources stay offline.** For eligible home vendors use only catalog
listing URLs, one at a time, 5–15 s apart, at most about 150 pages/vendor/day or
the lower applicable limit. Pace cloud vendors; manufacturers get at most one
request/s under their [source rules](../../scraper/mfr/README.md). First block,
403, 429 or challenge ends access to that host. No endpoint probing or retries.

## Decisions by case kind

Use `scraper.qa_tool.act` with the current case and edit token. Review the full
`preview_set` response before applying a typed correction with its signature.
Include the exact variant, label, unit, conditions, reason and source URL or
`listing:<listing key>`. Scoped confirmations include an independent source URL
and what it confirms. Check the result after normalize.

| Case | Action when proved |
|---|---|
| `spec_conflict`, `core_gap` | `dismiss` the current case id if the kept answer is correct; otherwise `set` its `product_id`, `category`, `field` and typed `value`. Overrides must change the final answer. |
| `identity_merge`, `split_candidate`, `variant_conflict`, `packaging_conflict` | Dismiss a correct grouping/distinction. For a wrong merge, `split` **one wrong pair** of listing keys at a time: the tool blocks every combination passed. For a proved merge outside the fuzzy queue, use a manual group only when the pass authorizes it. Respect existing manual groups and vetoes. |
| `duplicate_vendor` | Dismiss a verified relisting, bundle or clearance twin; split only distinct physical SKUs. |
| Fuzzy pair | Decide by **both listing keys**. Use `match` on verified common maker part number or EAN and variant axes. Use `not_match` on a demonstrated difference. The workbench writes the resulting manual group or blocked pair. |
| `unflagged_deal` or other code defect | Leave open; report the module, rule and example ids for a later fix. |

The tool writes overrides, manual groups, blocked pairs and scoped confirmations
under `data/specs/` and `data/matching/`. Keep the legacy ledger and existing human
decisions. Check hand-edited overrides with `python scripts/check_ledgers.py
--override-base <reviewed-revision>` after the isolated normalize. [Ledger and replay
rules](../ops-alerts.md#addressing-open-check-warnings) cover changed or expired cases.

## Verify each round and hand off

1. Work in batches of about 50. Rebuild via `python -m scraper.normalize_and_match`
   in isolation, recount the full queue and review newly exposed cases. Finish
   when a full round yields no further evidenced decision.
2. Run these Python checks in `scripts/`: `check_ledgers.py`, `check_identity_merge.py`,
   `check_publish_set.py`, `check_spec_invariants.py`, `check_spec_merge.py`,
   `check_qa_tool.py` and `check_categories.py`. Run `npm --prefix site test` and `npm --prefix site run build`.
   Compare the identity delta, offers and best prices against the baseline. Undo
   only a failing decision from this pass; report independent failures.
3. In `docs/qa-resolution/<date>.jsonl` record each `case_id`, `kind`, `product_id`,
   `action`, `value`, `evidence_urls` (or local path and listing key) and one-line
   `reason`. The companion `.md` gives start/resolved/open counts by kind, gate
   results, systemic fixes with examples, blocked vendors and every remaining case
   with evidence checked and what's missing. Add a short dated local `decisions.md` entry.
4. Changes belong only to the authorized ledgers and reports; generated outputs
   stay in the validation checkout. Where local commits are requested, commit small
   verified batches by exact path with owner-only attribution. This pass does not push.
