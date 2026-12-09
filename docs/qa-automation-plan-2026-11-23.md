# Evidence-backed QA automation plan

**23 November 2026 · evidence baseline `541cc6d6`.** The [review](qa-resolution/2026-11-22.md)
produced [203 evidence records](qa-resolution/2026-11-22.jsonl), including 115
dismissals and 80 spec corrections; [verification exceptions](qa-resolution/2026-11-23-publish-verification.json)
distinguish current from expired evidence. The first rollout was published Nov 24
(`b347b1be`). The [full Nov 23 plan](https://github.com/Av1zi/Mifrat/blob/b347b1be55aa99b985cd28d4f07e75a4fd6b709a/docs/qa-automation-plan-2026-11-23.md)
records the original scope. For subsequent work see the [Dec 5 plan](qa-prevention-plan-2026-12-05.md)
and [release replay](qa-resolution/2026-12-07-prevention-completion.md).

## What shipped first

- [Pipeline fixtures](../scripts/check_qa_automation.py) exercise the BL122
  manufacturer sheet through matching, final specs and QA without a human workaround.
  Field-aware comparisons preserve explicit negatives, vector order and model suffixes.
  A title or a model with more digits cannot outrank qualified evidence by itself.
- Ambiguous fan sheet matches are refused. Only exact-key manufacturer fan-performance
  facts could close a case in this rollout. [Resolution](../scraper/specs/resolution.py)
  runs off/shadow/enabled; final identity uncertainty, equally qualified disagreement,
  validation issues or a changed/unknown answer veto closure. The decision recomputes
  each build and stays distinguishable from a human dismissal.
- CPU platform-memory inference was quarantined: it contradicted 13 of 60 sourced
  overlaps. Keep sourced answers and the rejected-rule diagnostics; unsupported
  exact-model limits stay unknown.

On the Nov 23 offline replay, 18 fan product/field decisions had proof (15 open,
three previously dismissed). Across hash seeds, 7,031 listings and 4,230 products
retained offers, assignments and aliases. The only selected-spec changes were
106 unsupported CPU memory values becoming unknown and eight sourced model names.
Publish checks: 51 passed, three quality warnings, zero blockers. These are pinned
measurements, not live-source validation.

## Proposed sequence and proof required

1. **Reproduce the shipped answer.** Pin original listings, exact SKU/variant,
   source, expected grouping/value and why the competing claim fails. Exercise
   normalization → matching → specs → QA without the target override/dismissal;
   separately prove the real manual entries still win. Negative neighbours include
   245K/KF, RX 9070/XT, 7980X/7960X, Box/Tray, FT/FT ARGB and glass/metal.
   An expired historical listing belongs in a fixture, not a fresh offer.
2. **Compare like measurements.** Unknown/No/Yes are distinct. Socket sets may
   reorder; unlabelled dimensions and timings may not. Preserve editions (`XT`,
   `redux`), numbers and protocols: lighting presence does not establish ARGB.
   Convert units, not differences (158 mm ≠ 160 mm). Require the positive and
   negative examples to pass with unrelated specs unchanged.
3. **Qualify the source before ranking it.** Extend the existing merge interface
   with match method/key, exact variant, URL/fingerprint, original metric/unit,
   completeness and origin. A family-level RPM range cannot displace the exact fan
   sheet; duplicate supplier text is one witness; an ambiguous cache key is not a
   match. Old data without proof remains readable but cannot authorize closure.
   Breaking schema changes require migration and frontend export.
4. **Parse the fact the source states.** For cached, approved Intel evidence,
   keep core cluster vs total counts, P/E base vs maximum turbo, exact iGPU, ECC,
   memory limits and ordering/shipping codes distinct. One kit parser should read
   `2×24 GB` as 48 GB while leaving `96 GB (2×24 GB)` disputed. Separate XMP from
   SPD, included from supported fans/lighting, product from package dimensions,
   and socket support from supplied hardware. Verify the native result without
   overriding a human correction. [Source rules](../scraper/mfr/README.md) still apply.
5. **Resolve after final validation.** Require the sold SKU, the right metric,
   evidence for the actual published value and no unresolved qualified contradiction.
   Keep open, auto-resolved, human-fixed, human-dismissed and inactive distinct
   across the workbench, ops and public sample. Count before sampling, retain raw
   disagreements and reasons privately, and reopen on changed evidence. Automatic
   closure never writes a human ledger or consumes an open-case display slot.
6. **Keep assignment changes last.** Annotate ordering numbers, spec/revision codes,
   barcodes and retailer SKUs *before* grouping. Split Intel `CM8071504821014S RN42`
   into `CM8071504821014` and `SRN42` only with manufacturer ordering evidence;
   generic suffix stripping can erase an edition. Promote grouping changes only
   after I1–I6, surviving-evidence connectivity, full assignment deltas, unambiguous
   aliases, history and preserved prices/stock/URLs pass. Proven uncurated splits
   and owner-approved repartition of a curated group are separate decisions.

## Promotion gate

One family at a time: **off → shadow → reviewed enablement**. Compare fresh,
fixed-input builds under multiple hash seeds. Require zero unexplained spec or
assignment changes and exact preservation of vendor observations; check schema,
QA, site, publish integrity, runtime, memory and payload size. A trusted
counterexample disqualifies the rule rather than loosening budgets. Missing proof
leaves a case open. Later collection, ledger retirement and publication need their
own authorization. Success is a correct published answer without a manual workaround.
