# Prevent recurring catalog QA errors

**Plan of 5 December 2026, baseline `20e7860d`.** Measure the full queue and
reproduce a wrong published answer before changing rules. The [first replay](qa-resolution/2026-12-06-prevention-replay.md)
covers reporting, dismissals and M.2 counts; the [completion and Dec 8 release
replay](qa-resolution/2026-12-07-prevention-completion.md) records what shipped.
The [full dated proposal](https://github.com/Av1zi/Mifrat/blob/3dd9e0eb9b9da1d72d0ce72f8b20ab9564748bcb/docs/qa-prevention-plan-2026-12-05.md)
retains the original examples and source pointers. Later rollout requires its own review.

## Evidence and baseline

| What the reviews found | Consequence for verification |
|---|---|
| [Nov 13](qa-resolution/2026-11-13.md) and [Nov 14](qa-resolution/2026-11-14.md): a valid override could lose to kit arithmetic or name recomputation. | Assert the final product, exported value, provenance and builder input. |
| [Nov 22](qa-resolution/2026-11-22.md): only 197 of 203 actions remained fully verifiable; a 7980X case reappeared. | A receipt proves a decision on particular inputs. Keep expired listings as fixtures. [Verification exceptions](qa-resolution/2026-11-23-publish-verification.json). |
| [Nov 29](qa-resolution/2026-11-29.md) and [follow-up](qa-resolution/2026-11-29-followup.md): a curated PA602 mixed panels, exact-code candidates met human vetoes, two Kingston overrides had no effect. | Verify both sides of a group, actual fuzzy listing keys, and the effect of a decision. |
| [Nov 30](qa-resolution/2026-11-30.md) and [continuation](qa-resolution/2026-11-30-continued.md): 13 invalid bus values became unknown; fixing 42 USB specs left the open-row count unchanged. | Compare corrected, newly unknown and unchanged fields on identical inputs. [Release reconciliation](qa-resolution/2026-11-30-release.md). |
| [Dec 3–4](qa-resolution/2026-12-03-root-causes.md): wrong manufacturer join, lossy slot counts, missed cross-code duplicates; a second spec pass rewrote 225 products. | Verify the join, projection and unflagged neighbours. Build once from original inputs. |

The Dec 3–4 one-pass audit had **16,994 raw conflicts**, **5,874 open rows**
(5,830 spec, 44 identity), **27 public examples** and 905 independent same-tier
rows across 692 product/field pairs. At `20e7860d` the checked-in build (source
`2a22e24b`, 2026-12-04 21:43 UTC) had 17,006 raw conflicts and 28 public examples; both
builds had zero core gaps and 87 issues. The newer uncapped totals cannot be
inferred from its 500 conflict examples or the public QA sample. A same-tier
disagreement may compare different metrics; a wrong high-tier join may raise none.

## Work order and acceptance

1. **Measure before sampling.** In the normalizer, count after aliases and final
   identity vetoes and before public caps. Preserve full evidence, build time,
   revision and input hashes in an ignored replay. Operations and the workbench
   need the full backlog; label the public sample. Separate raw observations,
   distinct disagreements, product/field decisions, wrong shipped answers, reopened
   reviews and sampled cases. Include identity, duplicate and deal cases. Prove
   the totals and ordering with three disputes on one field, one dismissed, and
   more open cases than fit the sample.

   **Dismissal scope:** the old `kind|product_id|field` key covered unrelated
   disputes. Shadow a versioned record of values, metric, sources, listing keys
   and reviewed scope. After alias resolution, unchanged evidence or a harmless
   re-key retains review; a different value or new equally qualified contradiction
   reopens it. Mark expired listings inactive. Read legacy decisions, show missing
   proof for review, and preserve the ledger and its archives.

2. **Prove the source join.** Carry exact SKU/variant, match method, raw label,
   value/unit, origin and fingerprint through the final decision. Keep the existing
   [fan-resolution rule](qa-automation-plan-2026-11-23.md) and CPU platform-memory
   quarantine. Test the ASUS Z890-F/B550M-A alternate-key collision, BL122 vs fan
   family, and black/white HAF 500: an exact join succeeds, an ambiguous sheet
   lends no variant-specific facts, a supported vendor value survives refusal, and
   shared facts need proof for both SKUs. `matching:computed` and copied supplier
   claims add no independent witness. Missing proof prevents automatic closure.

3. **Fix one measurement at its first wrong step.** Start with motherboard M.2:
   527 of the 905 historical same-tier rows were motherboard fields. Trace label →
   typed fact → legacy projection → site. Keep the raw and rejected observations.

   | Family | Positive and negative fixtures |
   |---|---|
   | M.2 | Three explicitly counted slots survive every projection. `22110` (length) and `4.0` (PCIe generation) are not counts; reject them without erasing a sourced count. |
   | Buses and ports | Separate eGPU host Thunderbolt, internal PCIe and display. Preserve counts, front/rear and generation. HDMI is not storage; USB-C alone does not establish display support; a partial list cannot contradict a longer one. |
   | CPU and memory | Bind P/E base and turbo clocks to their metrics; XMP is not JEDEC. `2×24 GB` totals 48; `96 GB (2×24 GB)` stays disputed and unknown ECC stays unknown. Core/thread equality is valid: the 225/245 Tray fixtures reject six threads and finish at ten/fourteen. Test candidate, rejection and final value separately; retain sourced overrides. |
   | Dimensions, power, lighting, applicability | Match the measurement to its object/revision. A 160 mm cut label cannot settle 157 vs 159; installed fans differ from fan capacity, lighting presence from protocol, Gold from Platinum. External drives/heatsinks need no guessed internal form factor. |

   Compare only proven equivalents; retain compatible partial descriptions. Add a
   schema field only with a defined consumer and backward-compatible export. Show
   actual witness effects: a single title witness may flag a value without replacing it.

4. **Review identity before transferring specs.** Surface XF7/X-J20, white CX300,
   both same-colour 2800X pairs and the Yahav Prime RX 9070 XT, including differing
   model codes outside QA. Attach each number and physical axis to its *own* listing
   (the Nautilus alias had no PN). Keep OEM/pull packaging ambiguity flagged;
   retailer codes and prices cannot prove Box/Tray. Respect curated groups and
   blocked pairs; fuzzy candidates stay review-only. Negative controls: 9070/XT,
   PA602 glass/metal and Box/Tray. Unresolved grouping vetoes automatic spec closure
   on **every** implicated product. For approved changes enumerate moved keys,
   surviving evidence, observations, ids, aliases, best offers, compatibility and
   history; ambiguous splits cannot acquire an automatic alias.

## Release gate for each rule family

- **Pin and repeat.** Baseline/candidate each use one normal-entry build from the
  same raw/detail/external data, ledgers, previous catalog/aliases/history and clock.
  Repeat from fresh inputs under another hash seed. Re-pin if a new snapshot lands.
- **Prove the result.** In fixture copies remove the targeted workaround; assert
  final field, source, group, public answer and QA state. Replay separately with
  real ledgers. Include a known-good unflagged SKU and a near neighbour that must
  differ. Missing evidence stays unknown or disputed.
- **Reconcile every delta.** Preserve exact observations by listing: membership,
  regular/Eilat stock and prices, regional-only offers, freshness, dates, title,
  URL, SKU, promotions and bundles. Eilat stays outside regular totals and history.
  Spec-only changes preserve assignments, aliases, best offers and history;
  reporting-only changes preserve every product and offer. Explain every changed
  value/source, unknown, compatibility result and closed case with evidence.
- **Review shadow output.** Inspect every proposed closure, including those with
  old dismissals, plus a stratified sample of unaffected/unflagged neighbours. A
  false closure/merge, lost observation or unexplained change stops promotion.
  Compare parsers offline first. If a family regresses, disable that family and
  rebuild on current valid inputs, retaining new observations and human decisions.
- **Run the existing checks.** Extend affected QA, spec, reference, identity,
  ledger and site fixtures. Use isolated normalize, code/publish suites, site
  tests/build and a [policy-permitted spider test](../README.md#scraping-rules)
  to `*_test.jsonl` (paused sources offline). [Check levels](../scripts/run_checks.py)
  and quality budgets stand; ledger retirement needs separate owner approval.

The first review owes three results: full-to-sample reconciliation, a changed
disagreement that reopens, and an explanation for every changed M.2 board.
In [private operations](ops-alerts.md), measure new/recurring/reopened decisions
per 1,000 applicable products with denominators, newly unknown fields, audited
wrong published facts, false closures and missed/wrong merges. State how many
decisions were actually reviewed. Critical findings use the existing daily report.
