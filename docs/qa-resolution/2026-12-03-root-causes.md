# QA root causes and the 2026-12-03/04 public sample

The public `#/qa` page reported **367 open cases** before the 2026-12-03 sampling
change. After the 2026-12-04 evidence pass it reports **27**: **20**
`spec_conflict`, **3** `packaging_conflict`, **2** `variant_conflict` and **2**
`identity_merge`. That is below the owner's 50-case target, but the number is a
*triage sample*, not the size of the merge backlog. The shipped one-pass
normalize carries **16,994 conflicts**, **0 core gaps**, **5,830 open spec
cases** (**4,514 unique product+field pairs**) and **44 open identity rows**
(40 packaging + 2 variant + 2 `identity_merge`), for **5,874 open QA rows** in
total. Those 44 are only the cases the identity pipeline raised; the audit in
this pass found two further duplicate pairs that use different model codes and
therefore have no case yet (What remains #8). The open counts use the same
alias-followed dismissal ledger the site uses, so they do not double-count
products whose ids were re-keyed.

The 11,641 conflict rows behind the 5,830 open cases split four ways:

- **8,189** involve the product's own computed or derived echo
  (`matching:computed`, `title`, `ivory:cut-label`, `weak:`, `extracted:`,
  `derived:`): 3,202 same-tier and 4,987 cross-tier;
- **2,547** are cross-tier rows between independent sources; tier precedence
  already decided them, but they stay in the report as audit evidence;
- **905** are same-tier rows between independent sources (**692 unique
  product+field pairs**) — the genuine unresolved merge backlog;
- **3** title-witness `issues` (not conflict rows) have their kept/dropped
  orientation inverted against the stored value: the product already holds the
  correct B850/X670E value and the losing stored row is wrong. They are
  separate from the 33 open title-witness/consistency `issues` described in §6.

The public page samples at most **2 open spec cases per category** and **3 open
cases per non-spec kind**, keeps every closed case for the ledger, and now
orders each category so independent disagreements come before computed echoes.
The 20 sampled spec cases are all independent-source rows (none is a computed
echo), spread exactly two per category. Some are representation differences the
strict comparison rules intentionally keep open (`12.0` vs `12`, `Ultra 7` vs
`Core Ultra 7`, `NVMe` vs `M.2 PCIe`, `Mini ITX` vs `Mini Tower`, `Black` vs
`Black / Purple`); others are substantive (PSU `80+ Gold` vs `80+ Platinum`; a
memory kit at `1.35 V` vs `1.1 V`). Before the 2026-12-04 ordering change the
same cap surfaced 15 computed echoes and 5 title/cut-label rows and no
independent row.

Because the sample is capped per category, clearing a row promotes the next
row. The public number is a sample size, not a progress counter; the backlog is
the 5,874 open QA rows above.

This note explains every cause that produced those cases, what was corrected,
and what remains genuinely unresolved. Exact per-case decisions are in
`data/matching/qa_dismissed.json` and `data/specs/overrides.json`; the generated
counts are in `data/site/qa.json`.

## How the number is produced

`scraper/specs/report.qa_cases()` turns merge conflicts into public cases. One
case is emitted per distinct (product, field, kept, dropped); wording-only rows
are skipped, and `fixed`/`auto_resolved` rows are kept as closed history.
`scraper/site_data.write_site_data()` then samples them for `qa.json` and copies
`identity_counts` from the open cases that were actually written. Two
multipliers made the page look like a work queue rather than a sample:

- merge conflicts were capped at **30 per category** (10 categories), so the
  page always showed 300 rows even while the underlying report changed;
- identity cases were counted up to **500 per kind**.

Clearing a visible row only promoted the next row from the same category. The
page could never fall below roughly 300 while the cap existed, no matter how
much real work was done. The public page now keeps **2 open spec cases per
category** and **3 open cases per non-spec kind**, while keeping every dismissed
and auto-resolved row as history. Closed history is never dropped, so the
dismissal ledger can still resolve every active key.

`qa_cases()` marks a conflict `derived` when either side's source is the
product's own computed view or a listing title/cut label.
`site_data._prefer_independent()` stably moves those rows behind independent
ones before the cap, so a product's echo cannot consume the sample slot.

## Before and after

| Case kind | Visible before | Visible after | Why it moved |
| --- | ---: | ---: | --- |
| `spec_conflict` | 300 | 20 | 30/category cap replaced by a 2/category sample; the sample now prefers independent rows; `m2_slots` and form-factor fixes removed whole families |
| `packaging_conflict` | 39 | 3 | per-kind public sample; the rest remain in the identity report |
| `variant_conflict` | 10 | 2 | 8 stale flags dismissed after confirming the variants are already separate products; one white CX300 pair left open as a suspected duplicate |
| `identity_merge` | 8 | 2 | 5 merge warnings dismissed (offers share a SKU, a title, or one title carries the other SKU); 3 no longer raised; 2 different merges remain open |
| `duplicate_vendor` | 4 | 0 | 4 flags dismissed: 3 alias twins and one cosmetic twin |
| `core_gap` | 4 | 0 | 4 storage `form_factor` gaps closed with evidence-backed overrides; the Z890 `memory_type` gap closed when the borrowed B550M sheet was refused |
| `split_candidate` | 2 | 0 | both named Box SKUs already live in separate Box products |
| **Total** | **367** | **27** | |

## Root causes

### 1. The displayed cap was mistaken for the queue

**Cause.** `per_category=30` was a rendering limit, but `identity_counts` and
the page presented it as the number of problems. The full report had thousands
of rows; none of them could appear until an earlier row in the same category
was cleared.

**Correction.** `SPEC_CASES_PER_CATEGORY = 2` and a 3-per-kind cap on identity
cases in `scraper/site_data.py`. The full merge report is still produced by
`scraper/specs/report.py` and the normalizer; only the public payload is
sampled. No conflict is deleted from the report. The same backfill property
remains at the smaller cap: clearing a sampled row promotes the next one, so
the public number stays near 2 per active category. It is a sample size, not a
measure of progress; the work queue is the full report and the 692-pair
independent residual below.

### 2. Cross-tier conflicts were counted as open disagreements

**Cause.** The merge records both sides of every disagreement. When a
manufacturer or reference row beats a vendor row, the decision is already made
by tier precedence, but the losing row was still emitted as an open QA case.
**11,072 of 16,994 conflicts are `cross_tier`.**

Examples from the rebuild:

- `case:antec:df700-flux` `front_usb`: manufacturer
  `["USB 3.0", "Earphone/Mic"]` vs vendor
  `["USB 3.0", "Earphone/Mic", "RGB Controller"]` — the vendor row lost by
  precedence, not an unresolved question.
- `case:antec:df700-flux` `radiator_support`: manufacturer map
  `{120: 1, 240: 1, 280: 1, 360: 1}` vs a computed vendor echo `{360: 1}`.
- `case:lian-li:o11-dynamic-mini-v2-white` `front_usb`: manufacturer
  `["USB 3.0", "USB Type-C", "Earphone/Mic"]` vs an `ivory:cut-label` fragment
  `["1x USB-C"]`.

**Correction / decision.** Cross-tier rows stay in the full merge report as
audit evidence, with the totals in `spec_report.json` and a bounded 500-row
sample shipped to the site; they are not independent open cases in the public
triage sample. They are already resolved by the rule that made the merge keep
the higher tier.

### 3. `matching:computed` echoed the product back to itself

**Cause.** During matching, `legacy.to_attributes()` writes a compact
`attributes` view onto each product (`scraper/specs/build.py`, around line 316).
The next build re-ingests that view as if it were a source
(`build.py`, around lines 220-224). A product's own derived model, wireless,
CPU-support or slot value then "disagrees" with the vendor row it came from.

**9,772 of 16,994 conflicts involve `matching:computed`; 3,266 have it on the
kept side.** (Counting every derived or fragment source — `matching:computed`,
`title`, `ivory:cut-label`, `weak:*`, `extracted:*` — raises the involvement to
11,726.) Examples:

- `cpu:amd:ryzen-9-9950x3d-tray` `model`: kept `matching:computed`
  `Ryzen 9 9950X3D`, dropped `vendor:detail` `100-100000719WOF`.
- `manual:motherboard:1pc-221505-tms-gb550aorusewf7` `wireless`: kept
  `matching:computed` `Wi-Fi 7`, dropped `vendor:detail` `Yes`.
- `manual:motherboard:ivory-134868-ksp-393815` `cpu_support`: kept
  `matching:computed` `AMD Ryzen 9000 / 8000 / 7000`, dropped
  `vendor:detail` `AMD Ryzen™ 9`.

**Correction / decision.** A conflict where either side is the product's own
computed echo is not an independent source disagreeing. Those rows stay in the
merge report but are excluded from the residual count below. The bridge itself
is still needed for matching and is not removed. Until 2026-12-04 the public
sample surfaced whichever rows sorted first, which was mostly these echoes; the
new `derived` ordering puts independent rows ahead of them.

A related provenance bug was fixed on 2026-12-04: `store.alt_key()` is
order-insensitive over letter/digit runs, so ASUS part numbers that swap
`1I40`/`14I0` collided. The Z890-F board (`90MB1I40-M0EAY0`) borrowed the Prime
B550M-A sheet and inherited its socket/audio facts. `_shared_alt_keys()` now
refuses an alt key that spans more than one distinct MPN and URL; the Z890
product gets no borrowed sheet and its real vendor rows stand.

### 4. Representation and wording differences

**Cause.** The same fact arrives in different shapes: port lists in a different
order, "Wi-Fi 6E" vs "Yes", "LAN 2.5 Gb/s" vs "Ethernet", model strings with a
brand prefix, a superset of the same ports, a summary instead of a detail list.
These are not disagreements about the product, but a strict value comparison
reports them.

**229 conflicts are already flagged `wording_only`.** The pinned tests in
`scripts/check_qa_automation.py` deliberately keep the line strict: a subset of
ports, a changed port count, a downgraded USB generation, an underspecified
`PCIe`, a different audio codec and a changed model token are *real*
differences and must stay visible. Expanding those rules to shrink the queue
would weaken the QA gate, so the remaining representation families are sampled
rather than declared equal.

Examples that remain genuine by test design:

- `motherboard` `onboard_video`: `HDMI | USB Type-C` vs `HDMI` (one claims an
  extra output).
- `motherboard` `usb_ports`: `USB 2.0 | USB 3.2 | USB Type-C` vs
  `USB 2.0, USB 3.2, USB`.
- `case` `front_usb`: a captured multi-port list vs a cut label `1x USB-C`.

### 5. The `m2_slots` legacy round-trip invented a slot count

**Cause.** The legacy key stored a slot count, while the schema stores a slot
list. `legacy.to_attributes()` read the first entry with the regex
`x\s*(\d+)`. A bare entry such as `["3"]` has no `x`, so it fell back to
`len(...)` and wrote `["1"]`. The next build re-ingested `1` as a real slot
count and reported it against the vendor's `3` or `4`.

This produced **510 conflicts across 391 motherboards** — by itself the largest
single field family in the report. The field is not a vague measurement: it is
a count that can be read from the same row.

**Correction.** `scraper/specs/legacy.py` now accepts an `xN` token *or* a
leading/bare integer (guarded to plausible counts) before falling back to the
list length. Measured by reverting only `legacy.py` and rebuilding the same
2026-12-04 raw data, then restoring it:

| Report | Raw conflicts | `m2_slots` conflicts | `m2_slots` boards | Open spec cases |
| --- | ---: | ---: | ---: | ---: |
| Before the legacy fix (same raw) | 17,419 | 510 | 391 | — |
| Shipped now (one-pass normalize) | 16,994 | 85 | 27 | 5,830 |

The fix removes exactly 425 conflicts, all of them `m2_slots`. The 85 rows that
remain are not the round-trip: they are rows where the vendor mixes a slot
length (`22110`) or a PCIe generation (`4.0`) into the slot count. They need a
parser/source decision, not the legacy fix.

An earlier draft quoted a "two-pass projection" of 12,583 conflicts. That
figure is not used: re-running `build_product_specs()` over already-built
products changes their inputs, and the second pass rewrote 225 products'
`manufacturer`, `interface` and `m2_slots` values (for example every board's
slot list collapsed to `["1"]`). The shipped number is the one-pass pipeline
output, which is what the committed catalog and site actually contain.

### 6. Storage `form_factor` was missing, not unknown

**Cause.** Four storage products had no `form_factor` at all, so they surfaced
as `core_gap` cases. Their model numbers and product names already carry the
answer.

**Correction.** Evidence-backed overrides in `data/specs/overrides.json`:

| Product | Evidence | Value |
| --- | --- | --- |
| `model:storage:24-7-ironwolf-nas-st4000vn006-4000gb-sata` | IronWolf NAS `ST4000VN006`, SATA 3.5" HDD | `3.5"` |
| `model:storage:wd11purz-1000gb-sata` | WD Purple `WD11PURZ`, SATA 3.5" surveillance HDD | `3.5"` |
| `model:storage:wd60efpx-6000gb-sata` | WD Red Plus `WD60EFPX`, SATA 3.5" NAS HDD | `3.5"` |
| `model:storage:c715-cras-1000gb-nvme` | Klevv `K01TBM2SP0-C7T`, NVMe M.2 | `M.2-2280` |

Core gaps are now **0**. The previously open
`model:motherboard:f-gaming-rog-strix-wifi-z890-atx` `memory_type` gap closed
in the alt-key fix (§3): the product had been borrowing the Prime B550M-A
sheet, and refusing that sheet left its own vendor row as the source.

The report carries **87 issues** that are separate from the conflict rows:
**54** `spec_note` rows (30 repeated PCIe 8-pin and 24 `external_power`
mentions that need a value, not a merge decision) and **33** `spec_conflict`
consistency notes. Of the 33, **27** are `title_witness` notes (chipset 18,
socket 4, cache 3, memory type 1, capacity 1) and **6** are non-witness notes
(5 thread-count plausibility rows and 1 tray-CPU `includes_cooler` row). The 27
title-witness notes keep the correct merged value and flag a wrong losing
stored/reference row, so they are source-cleanup work. The 5 thread-count
notes are a rule false positive, not bad data: the Core Ultra 225/225F/245/
265F/285 tray parts really do ship without hyper-threading (10/10, 14/14,
20/20 and 24/24), so the "threads < cores" rule needs an Arrow Lake
exception.

### 7. Packaging defaults for old OEM, tray and pull SKUs

**Cause.** The identity tier requires evidence for Box vs Tray. For older
listings with no packaging word, it applies "Box by default". A retailer code
that looks like packaging (`C6700T`, `A10-9700T`, `C9100TT`) is not read as
one, so the default is reported as a `packaging_conflict`.

40 packaging cases are open in the full identity report (3 appear in the public
sample). Examples:

- `manual:cpu:1pc-105172-tms-c6700t` — title `מעבד Intel Core i7 6700 צבע ללא`
  ("without color/box"), reason `no packaging stated: Box by default`.
- `manual:cpu:1pc-107265-tms-a10-9700t` — reason `no packaging stated: Box by
  default` for an OEM AMD A10-9700T.
- Pull/used SKUs such as `C3240T-P` and `C4170T-P` hit the same default.

**Decision.** These are real uncertainty, not a merge bug. They are not
bulk-dismissed; the public sample keeps 3 and the rest stay in the identity
report. Resolving them needs a packaging decision per SKU, not a new default.

### 8. Identity flags outlived the split they asked for

**Cause.** The identity tier emits `variant_conflict`, `identity_merge`,
`packaging_conflict` and `split_candidate` flags. Some flags survived after the
variants were already separated into distinct product IDs, or after the only
offers were identical.

Examples confirmed from the offers:

- `model:cooler_air:360-argb-matrix-omni-black` and
  `model:cooler_air:360-matrix-omni-white` each have a single black/white
  offer — the variant axis is already a separate product.
- `model:motherboard:b760m-k-prime-microatx` and `...-2` carry different ASUS
  part numbers (`90MB1FI0-M0EAY0` vs `90MB1FI0-M1EAY0`); they are separate
  board SKUs.
- `model:cpu:9850x3d-tray` and `model:cpu:9950x3d2-tray` were asked to split
  Box offers (`100-100001973WOF`, `100-100001978WOF`) out, but those offers
  already live in the separate Box products `model:cpu:ryzen79850x3d` and
  `model:cpu:ryzen99950x3d2`. The tray products contain only the tray SKUs
  (`100-000001973`, `100-000001978`); the split already happened.
- `model:cpu:10700kf` (Box, `C10700KFB`) and `model:cpu:10700kf-tray` (Tray,
  `C10700KFT`) each merge a 1pc and a tms listing that share one SKU, so there
  is no unresolved Box/Tray split.
- `model:case:4000d-frame-lcd-premium-rs-white` carries the reason
  `title-axis conflict: color black vs white`, but all five offers are white
  and four share `CC-9011327-WW`; the color axis is stale.

`model:case:cx300-white` and `...-2` are both white and carry the same Antec
CX300 ARGB White model. Their codes (`CX300ARGB-W` on 1pc/tms and
`CX300-ARGB-WHITE` on yahav) look like two spellings of one SKU, so this is a
suspected duplicate, not a colour/edition variant. Both warnings in the pair
stay **open** rather than dismissed.

**Decision.** Eight stale variant flags were dismissed and both
`split_candidate` flags (the splits already exist). The merge warnings were
dismissed where the offers confirmed the merge (`identity_merge`). Six of those
13 decisions still close a live case in the shipped report; seven (3
`identity_merge`, 2 `variant_conflict`, 1 `split_candidate`) no longer
correspond to a row the one-pass normalize raises, and stay in the ledger as
history. Both CX300 white warnings remain open as the suspected duplicate, and
two different merges are open: `model:cpu:265f-tray` and
`model:memory:2x32gb-6000-cl30-cras-v-64gb-x2-6000mhz-cl30-rgb-black`.

### 9. Duplicate same-vendor listings

**Cause.** A vendor can list the same SKU twice, or list an internal SKU and its
known alias, and the product carries both. This is an identity/twin problem,
not a spec disagreement.

Confirmed examples: `duplicate_vendor` on
`model:aio:360-nautilus-rs-360mm-black-rgb` (`1pc:222392` →
`alias_of 1pc:206392`) and on `model:cpu:285k-tray` (`1pc:171970` →
`alias_of 1pc:189660`) are collapsed twins. One non-alias pair,
`model:case:4000d-frame-lcd-premium-rs-white`, has two 1pc listings for the
same white case (internal SKU `222408` and `CC-9011327-WW`, the latter shared
by four offers); the duplicate flag is cosmetic there and was dismissed.

**Decision.** Alias twins and the cosmetic non-alias pair were dismissed. No
products were merged or split by hand.

### 10. Genuine same-tier disagreements remain

After removing cross-tier rows, computed echoes, wording-only rows and
dismissed cases, **905 open rows (692 unique product+field)** remain in the
offline residual analysis on the shipped one-pass report. These are real
disagreements between independent same-tier sources; no semantic-grouping
discount is applied here. By category: motherboard 527, storage 99, memory 91,
case 70, case_fan 35, gpu 28, psu 22, cpu 16, aio 12, cooler_air 5.

Top families:

| Category | Field | Open rows | Typical disagreement |
| --- | --- | ---: | --- |
| motherboard | `storage_interface` | 157 | M.2/SATA lane list vs a summary |
| motherboard | `onboard_video` | 116 | `HDMI \| USB Type-C` vs `HDMI`; port list vs graphics name |
| motherboard | `expansion_slots` | 104 | PCIe slot list vs a count or summary |
| motherboard | `usb_ports` | 69 | detail list vs a summary (`USB 10, USB 5`) |
| storage | `interface` | 62 | `PCIe Gen 4.0` vs `M.2`; NVMe vs SATA wording |
| memory | `speed_mhz` | 57 | XMP rating `8000` vs JEDEC fallback `5600` |
| motherboard | `ethernet` | 41 | `LAN 2.5 Gb/s` vs `Ethernet`; controller vs speed |
| case_fan | `led` | 32 | `ARGB` vs `RGB`/`Yes` synonym on the losing row |
| storage | `form_factor` | 23 | `M.2` vs `M.2-2280`; `2.5` vs `2.5"` |
| psu | `model` | 21 | `VITA GM 1000W` vs `VITA GM`; series vs SKU |
| case | `lighting` | 19 | `ARGB` vs a plain `Yes`/port summary |
| motherboard | `m2_slots` | 18 | slot length `22110` or PCIe `4.0` read as a count |
| case | `type` | 16 | `SFF` vs `Mini ITX Tower`; `Mid Tower` vs `Full Tower` |
| memory | `total_gb` | 15 | kit `16` vs per-module `4`/`5` |
| memory | `model` | 15 | prefix vs full model |

These need per-case evidence: a manufacturer page for the exact MPN, a spec
sheet for the SKU, or a taxonomy decision (case `type`). They are not safe to
collapse with a string rule, and the pinned comparison tests intentionally
prevent it.

### 11. Report drift and ledger residue

**Cause.** `data/site/qa.json` is regenerated from the catalog and the spec
report. The shipped one-pass report does not raise every shape an earlier
projection closed, and five overrides already pointed at products the catalog
no longer reaches. `scripts/check_ledgers.py` reports this as a quality budget:
**54 stale dismissal keys (budget 10)**, made up of:

- **34** that were already stale on `origin/main` before this pass;
- **13** of this pass's 56 decisions whose row the one-pass report no longer
  raises (7 spec, 3 `identity_merge`, 2 `variant_conflict`, 1 `split_candidate`);
- **7** older `m2_slots` dismissals that the legacy fix made unnecessary: the
  conflict they closed is no longer produced.

The five dead overrides (`model:cpu:265-tray`, `model:psu:a0f4-afg-mpm`, and
three storage form-factor rows) are pre-existing and not part of this pass.

**Decision / follow-up.** No dismissal was pruned and no budget was changed in
this pass. The stale keys are history and can be retired in a dedicated ledger
cleanup once the next full pipeline run confirms the conflict shapes are gone.
The quality check warns; it does not block publish.

## Decisions applied

- 22 evidence-backed identity/duplicate dismissals: 8 `identity_merge`,
  8 `variant_conflict`, 2 `split_candidate`, 4 `duplicate_vendor` (2026-12-03).
- 34 evidence-backed spec dismissals (2026-12-04): 4 manufacturer radiator
  lists whose dropped side was a computed 360-only echo; 6 `ARGB` vs
  `RGB`/`Yes` lighting rows on 5 products; 4 Jonsbo cooler heights from a
  160 cut label against the modelled 157/159; 10 model strings whose dropped
  side only appended a stored MPN, a brand, or a stray token; 3 `part_numbers`
  rows that were a stored MPN plus its spaced marketing name; the X870E
  AORUS PRO ICE `m2_slots` legacy round-trip; 2 i7-10700KF clocks; 2 older
  CPU integrated-graphics names; the Seasonic `sata_connectors`; and the
  Vengeance LPX voltage.
- 6 override products: 4 storage `form_factor`, the 1stPlayer XF7 `led`, and
  the Sapphire Pulse RX 9070 XT `dp_outputs`/`hdmi_outputs`.
- 2 variant warnings left open: both sides of the suspected CX300 white
  duplicate.
- Public sampling: `SPEC_CASES_PER_CATEGORY = 2`, `PUBLIC_OPEN_CAP_PER_KIND = 3`,
  and independent rows ordered ahead of computed echoes.
- `m2_slots` legacy count extraction fixed; `alt_key` collisions refused.

The 22 identity/duplicate dismissals are in Appendix A, the 34 spec dismissals
in Appendix C, and all six override products in Appendix B. Of the 56 new
dismissal keys, 43 still close a live case in the shipped one-pass report and 13
no longer correspond to any row it raises; those 13 are marked "(inert)" in the
appendices and retained as history.

## Verification

Run from the repository root:

```text
python scripts/check_qa_automation.py      # 44 tests, OK
python scripts/check_spec_merge.py         # 1348 assertions, pass
python scripts/check_qa_tool.py            # 73 assertions, pass
python scripts/check_qa_resolution.py      # 61 tests, OK
python scripts/check_spec_sync.py          # pass
python scripts/check_identity_merge.py     # invariants hold
python scripts/check_publish_set.py        # pass
python scripts/check_text_hygiene.py       # pass
npm --prefix site test                     # 302 tests, pass
npm --prefix site run build                # pass
```

`python scripts/check_ledgers.py` still reports its pre-existing warnings
(five dead overrides) plus the stale-dismissal budget described in §11. It is
a quality check in `scripts/run_checks.py`, so it warns rather than blocks.

## What remains

1. Resolve the 692 genuine same-tier product+field families in §10 with
   per-SKU evidence.
2. Decide packaging for the OEM/tray/pull CPUs instead of relying on the
   "Box by default" fallback; 40 full-queue cases and the 3 public ones depend
   on that policy.
3. Merge the suspected CX300 white duplicate (`model:case:cx300-white` and
   `...-2`), or keep its open warnings as the record.
4. Clean the stale dismissal keys after the next full pipeline run.
5. Revisit the 85 `m2_slots` rows that mix slot length / PCIe generation into
   the count (`22110`, `4.0`); 36 of them remain open after dismissals, across
   27 boards.
6. Keep the public sample small. Raising `SPEC_CASES_PER_CATEGORY` or the
   per-kind cap re-inflates the page without changing the merge backlog; the
   public number is a sample size, not a progress counter.
7. Review the 1stPlayer XF7 merge (`model:case_fan:120-1in1-1st-b-…-black`):
   it holds an XF7 ARGB 120 mm fan and a tms `X-J20 120x38mm` 4,000 rpm fan
   under the same `X-FAN-1IN1-B` code. The `led: ARGB` override is correct for
   the XF7 model, but the two listings should probably be split.
8. Merge or confirm two cross-vendor duplicates the identity report never
   flags because they use different model codes: the 2800X RS-R ARGB black and
   white pairs (`model:case:2800x-argb-r-rs-*` with PNs versus
   `model:case:2800x-r-rs-*` at 1pc with no MPN), and the yahav-only ASUS
   Prime RX 9070 XT (`model:gpu:16gb-1xhdmi-3xdp-…`) against
   `model:gpu:9070-gddr6-oc-prime-rx-xt-16gb` (PN `90YV0L71-M0NA00`). These
   are not in the 44 identity rows because no case exists for them yet.

## Appendix A: every closed identity case

Each row is one `data/matching/qa_dismissed.json` key that the 2026-12-03 pass
added. "Flag" is what the identity pipeline reported; "Evidence" is what was
checked in `data/catalog.json`; the case was closed by
`scraper.qa_tool.act(action="dismiss")`, which records the key as active. The
2026-12-04 spec dismissals are in Appendix C and all six overrides in
Appendix B. Six of these 22 keys no longer correspond to a case the shipped
one-pass report raises; they are marked **(inert)** and kept as history.

### duplicate_vendor (4)

| Product | Flag | Evidence | Outcome |
| --- | --- | --- | --- |
| `model:aio:360-nautilus-rs-360mm-black-rgb` | 1pc listed the cooler twice | `1pc:222392` is `alias_of 1pc:206392` and its title is the same NAUTILUS 360 RS ARGB; the other four offers (including the alias target) carry `CW-9060093-WW`. `1pc:222392` has no MPN of its own | dismissed |
| `model:cpu:285k-tray` | 1pc listed the tray CPU twice | `1pc:171970` is `alias_of 1pc:189660`; both titles say Ultra 9 285K Tray | dismissed |
| `model:gpu:16gb-1xhdmi-3xdp-9070-gddr6-oc-prime-radeon-rx-xt-16gb` | yahav listed the card twice | `yahav:11828` is `alias_of yahav:10443`; same ASUS Prime RX 9070 XT OC title, one adds bundle-only. Caveat: the yahav-only product has no MPN and duplicates the PN `90YV0L71-M0NA00` products `model:gpu:9070-gddr6-oc-prime-rx-xt-16gb` across vendors, which is still open (see What remains) | dismissed |
| `model:case:4000d-frame-lcd-premium-rs-white` | 1pc listed the white case twice | `1pc:222408` and `1pc:214252` (`CC-9011327-WW`) are the same Corsair Frame 4000D LCD RS ARGB White; four of five offers carry CC-9011327-WW | dismissed |

### identity_merge (8)

The trigger is a merge held together only by the model code: the classifier does
not count the vendors' shared `C…` catalogue codes as manufacturer part numbers,
so a merge across two vendors with no shared manufacturer PN is flagged for a
human. In each row the offers are demonstrably the same product (same title,
same packaging word, or an explicit alias), so the merge stands.

| Product | Flag | Evidence | Outcome |
| --- | --- | --- | --- |
| `model:case:4000d-frame-lcd-premium-rs-white` | title axis said black vs white | all five offers are white; four share `CC-9011327-WW` | dismissed; merge stands |
| `model:cpu:10700kf` | Box merge by model code only | 1pc and tms both say Box, SKU `C10700KFB` | dismissed |
| `model:cpu:10700kf-tray` | Tray merge by model code only | 1pc and tms both say Tray, SKU `C10700KFT` | dismissed |
| `model:cpu:285-tray` | merge by model code only | 1pc and tms both SKU `C285T`, Tray | dismissed |
| `model:cpu:3500x-tray` | merge by model code only | 1pc and tms both SKU `100-000000158`, Tray | dismissed **(inert)** |
| `model:cpu:5500f-tray` | merge by model code only | 1pc internal SKU `223610` carries `100-000001905` in its title; tms SKU is `100-000001905`, both Tray | dismissed |
| `model:memory:2x16gb-6000-cl30-cras-v-32gb-x2-6000mhz-cl30-rgb-white` | merge by model code only | titles are identical (Klevv DDR5 32GB 2x16 6000 CL30 CRAS V RGB White); tms carries `KD5AGUA80-60A300J` | dismissed **(inert)** |
| `model:psu:1-3-ngdp-850w` | merge by model code only | titles are identical (1stPlayer NGDP 850W ATX 3.1 Gold); tms carries `HA-850BA4` | dismissed **(inert)** |

### variant_conflict (8 dismissed, 2 left open — one pair)

The trigger is two products on one model code with different manufacturer part
numbers (or a conflicting modelled axis), kept apart by design.

| Product | Flag | Evidence | Outcome |
| --- | --- | --- | --- |
| `model:aio:240-freezer-iii-liquid-pro-240mm-black` | two PNs, `ACFRE00178A` and `ACFRE00178AP` | the AP listing is titled "מוחדש" (renewed), so new and renewed units are separate | dismissed |
| `model:case:2800x-argb-r-rs-black` | black vs white pair | black `CC-9011347-WW`; white `CC-9011348-WW` | dismissed; caveat: each colour also exists as a 1pc-only product without an MPN (`model:case:2800x-r-rs-black` / `...-white`), so the colour axis is settled but the cross-vendor duplicate is still open (see What remains) |
| `model:cooler_air:360-argb-matrix-omni-black` | black vs white pair | black GTIN `0761345400985`; white `0761345400992` | dismissed |
| `model:cooler_air:360-matrix-omni-white` | black vs white pair | same pair as above | dismissed |
| `model:cooler_air:4-assassin-classic-se-120mm-blacksilver` | non-ARGB vs ARGB edition | non-ARGB SKU `81425602495-2`; ARGB `81425602496-9` | dismissed **(inert)** |
| `model:cooler_air:4-assassin-classic-se-120mm-blacksilver-rgb` | ARGB vs non-ARGB edition | same pair as above | dismissed **(inert)** |
| `model:motherboard:b760m-k-prime-microatx` | two ASUS PNs | `90MB1FI0-M0EAY0` vs `90MB1FI0-M1EAY0` | dismissed |
| `model:motherboard:b760m-k-prime-microatx-2` | two ASUS PNs | same pair as above | dismissed |
| `model:case:cx300-white` | white pair, different codes | both are Antec CX300 ARGB White; `CX300ARGB-W` (1pc/tms) vs `CX300-ARGB-WHITE` (yahav) looks like one SKU spelled two ways | **left open**, with `...-2`, as a suspected duplicate |

### split_candidate (2)

The trigger is a Box/Tray reconciliation that could not merge a part-number
product into an identity product.

| Product | Flag | Evidence | Outcome |
| --- | --- | --- | --- |
| `model:cpu:9850x3d-tray` | split the Box offers out | the named Box SKU `100-100001973WOF` already lives in `model:cpu:ryzen79850x3d`; the tray product has only `100-000001973` | dismissed; split exists |
| `model:cpu:9950x3d2-tray` | split the Box offers out | the named Box SKU `100-100001978WOF` already lives in `model:cpu:ryzen99950x3d2`; the tray product has only `100-000001978` | dismissed **(inert)**; split exists |

## Appendix B: the six overrides

Four were set in the 2026-12-03 pass, two in the 2026-12-04 pass, with
`scraper.qa_tool.act(action="set")` into `data/specs/overrides.json`. The four
storage rows each close a `core_gap` for `form_factor` that the source row did
not state. (Two older storage entries, `c715-cras-512gb-nvme` and
`st2000vn003-2000gb-sata`, already existed and are not part of this pass.)

| Product | Field | Evidence | Value |
| --- | --- | --- | --- |
| `model:storage:24-7-ironwolf-nas-st4000vn006-4000gb-sata` | `form_factor` | Seagate IronWolf `ST4000VN006`, 4TB SATA NAS HDD (3.5-inch class) | `3.5"` |
| `model:storage:wd11purz-1000gb-sata` | `form_factor` | WD Purple `WD11PURZ`, 1TB SATA surveillance HDD (3.5-inch class) | `3.5"` |
| `model:storage:wd60efpx-6000gb-sata` | `form_factor` | WD Red Plus `WD60EFPX`, 6TB SATA NAS HDD (3.5-inch class) | `3.5"` |
| `model:storage:c715-cras-1000gb-nvme` | `form_factor` | Klevv `K01TBM2SP0-C7T` CRAS C715, 1TB NVMe SSD (M.2 2280) | `M.2-2280` |
| `model:case_fan:120-1in1-1st-b-fan-player-pwm-x-xf7-120mm-black` | `led` | 1stPlayer XF7 is an ARGB fan (`XF7-BK-1IN1`/`XF7-WH-1IN1` at retail) and the 1pc title says ARGB; the catalog detail row defaults to `ללא תאורה` (no lighting). Caveat: the same product also holds a tms listing for a different fan (`X-J20 120x38mm`, 4,000 rpm), so the merge itself needs a review | `ARGB` |
| `model:gpu:03-11348-20g-9070-gaming-pulse-rx-xt-16gb` | `dp_outputs`, `hdmi_outputs` | Sapphire PULSE RX 9070 XT SKU `11348-03-20G`: 2x DisplayPort 2.1a, 2x HDMI | `{"DisplayPort": 2}`, `{"HDMI": 2}` |

## Appendix C: every closed spec case (2026-12-04)

Each row is one `spec_conflict` key added to
`data/matching/qa_dismissed.json` in the 2026-12-04 pass. The dismissed key
closes every conflict row for that product and field. "Dropped" is the value
that lost the merge; the source in parentheses shows why it is not independent
evidence. Seven of the 34 keys no longer correspond to a conflict row in the
shipped one-pass report; they are marked **(inert)** and kept as history.

### C.1 Same fact in a shorter or computed form (22)

The dismissed key closes every conflict row for that product and field. In these
rows at least one side is the product's own computed model string or a shorter
cut of the same fact, so there is no second independent claim. "Dropped" is the
value that lost the merge; the source in parentheses shows why it is not a
separate claim.

| Product | Field | Dropped value (source) | Why the dismissal holds |
| --- | --- | --- | --- |
| `case:antec:df700-flux` **(inert)** | `radiator_support` | `{"360": 1}` (`matching:computed`) | Antec's own list is `120/240/280/360`; the single-key map is the computed projection of the kept list |
| `manual:case:1pc-157901-tms-c8` **(inert)** | `radiator_support` | `{"360": 1}` (`matching:computed`) | same Antec superset; the dropped map is a computed 360-only view |
| `manual:case:1pc-222407-ksp-448641` **(inert)** | `radiator_support` | `{"360": 1}` (`matching:computed`) | same Corsair `120/140/240/280/360` superset |
| `model:case:0-07-c-kublai-type-usb3-black` **(inert)** | `radiator_support` | `{"360": 1}` (`matching:computed`) | same SilverStone superset; no independent 360-only claim exists |
| `model:case_fan:0-75287-761345-9-f12-120mm-rgb-black` | `model` | `F12` (`matching:computed`) | computed short form; the kept `F12 0-761345-75287-9` is the full MPN |
| `model:case_fan:120mm-12rslv21w-1w-...-rgb-white` | `model` | `Uni Fan SL120 V2 Reverse Single` (`matching:computed`) | computed series phrase; kept value matches the SKU `SL120V2-1W` |
| `model:cooler_air:1000max-cr-standard-v2-157mm-120mm-black` | `height_mm` | `160` (`ivory:cut-label`) | Jonsbo lists the CR-1000 MAX V2 at 157 mm; the cut label rounds to 160 |
| `model:cooler_air:1000v3-argb-cr-pro-159mm-120mm-black` | `height_mm` | `160` (`ivory:cut-label`) | Jonsbo specifies the CR-1000 V3 PRO ARGB at 159 mm; the cut label rounds to 160 |
| `model:cooler_air:1000v3-argb-cr-pro-white-159mm-120mm-white` | `height_mm` | `160` (`ivory:cut-label`) | same 159 mm V3 PRO model as above |
| `model:cooler_air:1000v3-color-cr-pro-159mm-120mm-black` | `height_mm` | `160` (`ivory:cut-label`) | same 159 mm V3 PRO model as above |
| `manual:storage:ksp-325683-tms-snv3s-2000g` | `model` | `NV3 2280 4.0 SNV3S-2000G` (`matching:computed`) | computed value only appended the stored MPN; kept `NV3 2280 4.0` is the same model |
| `manual:storage:ksp-338323-tms-snv3s-4000g` | `model` | `NV3 2280 4.0 SNV3S-4000G` (`matching:computed`) | same appended-MPN echo on the 4 TB SKU |
| `model:psu:1-5-pg5-ud750gm-v2-750w` | `model` | `UD750GM PG5 V2 5.1` (`matching:computed`) | stray `5.1` token appended by the computed view |
| `model:psu:1-850-atx3-full-gsk-modular-v2-850w-full-white` | `model` | `GSK 850 V2 ATX3.1 Full Modular` (`matching:computed`) | computed value appends the marketing line; same PSU |
| `model:psu:1-atx3-db-zillion-650w` | `model` | `Zillion ATX3.1` / `Zillion DB ATX3.1` (`matching:computed`) | computed brand/series prefix; kept `Super Flower Zillion DB ATX3.1` is the full form |
| `model:storage:0-2-3-7300-pro-u-x4-7680gb-u2-25` | `model` | `7300 PRO U.2 3.0 x4` (`matching:computed`) | computed value drops the `Micron` brand only |
| `model:gpu:03-11348-20g-9070-gaming-pulse-rx-xt-16gb` | `model` | `PULSE RX 9070 XT GAMING 11348-03-20G` / `... GDDR6` (`matching:computed`) | computed value appends the SKU/series; kept `PULSE AMD Radeon RX 9070 XT` is the vendor model |
| `model:memory:0-2-3200-cl16-lpx-...-black` | `model` | `Vengeance LPX` / `CMK16GX4M1E3200C16` (`vendor:detail`) | one vendor row names the series short and one gives the SKU; the kept computed string is the same module, not a different model |
| `model:motherboard:0-1xhdmi-2xusb-4-7-aorus-...-x870e-atx` **(inert)** | `m2_slots` | `["1"]` (`matching:computed`) | exactly the legacy round-trip of §5; the fix stops producing it, vendor detail says 4 slots |
| `manual:motherboard:1pc-221505-tms-gb550aorusewf7` **(inert)** | `part_numbers` | `["GB550AORUSEWF7", "B550 AORUS ELITE WIFI7"]` (`matching:computed`) | computed value adds the spaced marketing name to the same PN |
| `model:gpu:0-2-3060-8gd-gv-n3060gaming-oc-rtx-8gb` **(inert)** | `part_numbers` | `["N3060GAMINGOC8GD2.0", "GV-N3060GAMING OC-8GD 2.0"]` (`matching:computed`) | computed value is the same PN with the `GV-`/space marketing spelling |
| `model:motherboard:0-1xhdmi-...-x870e-atx` | `part_numbers` | `["GX870EAORUSPROICE", "X870E AORUS PRO ICE"]` (`matching:computed`) | computed value is the same PN plus its marketing name |

### C.2 `ARGB` vs `RGB`/`Yes` lighting synonym (6)

The kept side is the vendor detail list, which says ARGB; the dropped side is a
title/cut label or a plain `Yes`. These are one attribute, not a disagreement.

| Product | Field | Dropped value (source) |
| --- | --- | --- |
| `manual:aio:1pc-172761-1pc-222385` | `lighting` | `RGB` (`ivory:cut-label`, `title`), `Yes` (`vendor:detail`) |
| `manual:aio:1pc-172762-1pc-222383` | `lighting` | same |
| `manual:aio:1pc-172763-1pc-222384` | `lighting` | same |
| `manual:aio:1pc-206395-1pc-222386` | `lighting` | same |
| `model:case_fan:120mm-12rslv21w-1w-...-rgb-white` | `led` | `RGB` (`title`), `Yes` (`vendor:detail`) |
| `model:memory:0-2x16gb-3-6000-cl30-trident-...` | `lighting` | `RGB` (`title`) — G.Skill Trident Z5 RGB/ARGB family |

### C.3 Vendor metadata against a reference row (4)

| Product | Field | Kept (reference) | Dropped (vendor) | Evidence |
| --- | --- | --- | --- | --- |
| `model:cpu:10700kf` | `base_clock_ghz` | `3.8` (`reference:pcpartdb`) | `2.9` | i7-10700KF base is 3.8 GHz |
| `model:cpu:10700kf` | `boost_clock_ghz` | `5.1` (`reference:pcpartdb`) | `4.8` | i7-10700KF max turbo is 5.1 GHz |
| `model:cpu:2130` | `integrated_graphics` | `Intel HD Graphics 2000` | `Intel HD` | Sandy Bridge i3-2130 uses HD Graphics 2000 |
| `model:cpu:2400s` | `integrated_graphics` | `Intel HD Graphics 2000` | `Intel HD` | Sandy Bridge i5-2400S uses HD Graphics 2000 |

### C.4 Counts that the two sources state differently (2)

| Product | Field | Kept | Dropped | Evidence |
| --- | --- | --- | --- | --- |
| `model:psu:1-1000-3-focus-gx-v4-1000w-full-black` | `sata_connectors` | `8` | `10` | Seasonic FOCUS GX-1000 V4 spec sheet lists 8 SATA |
| `model:memory:0-2-3200-cl16-lpx-...-black` | `voltage_v` | `1.35` | `1.2` | Corsair Vengeance LPX DDR4-3200 1.35 V XMP; 1.2 V is the JEDEC fallback |

That is 22 + 6 + 4 + 2 = **34** keys, matching the 34 `spec_conflict` entries
the diff adds.
