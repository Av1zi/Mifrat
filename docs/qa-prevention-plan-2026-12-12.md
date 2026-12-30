# Prevent repeat spec errors and misleading ledger warnings

**Proposal · 12 December 2026 · tested against `6d6df189`**

**Fix the checker before touching the ledgers.** Removing the 194 entries it
labelled ineffective changed 16 products’ specs in a controlled replay,
including a motherboard’s memory type. Enforce the existing distinction
between correcting a value and confirming an answer. Develop the two
reproducible parser fixes below in parallel.

The goal is fewer wrong answers reaching the picker, fewer repeat decisions
on unchanged evidence and prompt review of genuine new conflicts. A smaller
queue alone cannot establish any of those outcomes.

## What the backlog tells us

The [December 9 investigation](qa-resolution/2026-12-09-spec-backlog.md)
describes several different problems. Showing the full queue exposed an
existing backlog. At `94122cb0`, 2,306 comparisons had moved to audit history
and 64 false RAM disputes had gone away. The next same-input comparison
retired 1,233 pairs and raised 78. In the later cooler-clearance batch, 24
corrections touched only four open comparisons. A value can be wrong even
after automatic resolution.

The [December 5 plan](qa-prevention-plan-2026-12-05.md) and its
[implementation](qa-resolution/2026-12-07-prevention-completion.md) already
give us uncapped QA, scoped spec reviews, independent witnesses, exact
manufacturer proofs, trends and replay evidence. Keep them. Between
`94122cb0` and the 19-case build `0b1cf571`, override entries grew from
132 to 452 and fields from 187 to 569. Several batches confirmed an already
selected value by overriding it. That converts a review into a standing
instruction to keep choosing that value, even if the evidence changes.

At `6d6df189` there are 5,991 listings, 3,563 products, 447 override entries
and 558 field assignments on file. The full queue is **26**, including 11
spec comparisons, 14 packaging cases and one duplicate-vendor case. The public
sample shows **12** open examples. The 6,171 distinct spec comparisons
reconcile to 4,514 audit-only, 1,068 dismissed, 577 fixed, one automatically
resolved and 11 open. These are dispositions after deduplication. The 872
unverified legacy spec keys count distinct product fields. The independent
audit covers four published fields, one automatic closure and one identity
pair. Its zero errors say little about unreviewed products.

## What the 200 ledger failures actually mean

`python scripts/check_ledgers.py` returned 1. Its 200 failures are **194
override effect flags, four unreachable overrides and two exceeded budgets**.
Each exceeded budget contributes one failure. This is one quality warning in
[the central runner](../scripts/run_checks.py).

### A controlled removal test

I ran [build_catalog](../scraper/normalize_and_match.py) and
[collect_qa](../scraper/site_data.py) in memory at the catalog clock
`2026-12-11T01:06:59.203096+00:00`, using the prior catalog and site metadata
from `1fee96af`, the same cached references, observations and decisions, and
hash seed 7. The baseline matched the checked-in specs, sources, offers,
canonical names, aliases, public QA and uncapped counts. The local workbench
replay dated December 10 was stale.

I repeated the build with only the 194 flagged entries withheld together.
**Open QA rose from 26 to 208.** All 11 prior spec disagreements remained,
and 182 more appeared across 181 product fields. Offers and aliases matched.
Two names changed. Among the 194 entries, 191 were selected for distinct
products and three were already hidden by another entry.

| Result for the 191 selected products | Products | How to handle it |
|---|---:|---|
| A shipped spec changed | 16 | Keep protected. Fifteen also gained open QA. Verify the natural source and exact variant before replacing any correction. |
| Specs stayed the same and QA opened | 148 | Review the underlying disputes for scoped confirmation or a proven parser rule. A same-value override can mask later changes. |
| Specs stayed the same and no QA opened | 27 | Check provenance and proof. For 23, existing automatic rules covered at least one affected field. |

These are **joint removal** results. Source attribution changed for all 191.
They establish the risk of bulk cleanup. Each individual change and the
proposed final set still need separate tests.

I varied inputs to [the checker's rebuild](../scripts/check_ledgers.py) to
isolate the 16 value changes.

- **Ten** reappeared when the checker used the name from matching. The
  shipped name had already been rebuilt from validated specs. Feeding that
  name back changes reference matching. One B650 board went from 256 to
  192 GB without its correction.
- **Five** reappeared when the original PC Kombo data was restored.
  [Spec building](../scraper/specs/build.py) consumes and removes it. The
  B760-I reverted from DDR5 to DDR4 and Define 7 Compact GPU clearance
  changed from 341 to 360 mm. Both feed [build compatibility](../site/src/build.ts).
- **One** involved two retired 14600KF Tray product ids supplying the same
  part number. Removing either alone left the other. Removing both changed
  the identifier. This is why even individually neutral edits need a combined replay.

## 1. Make the ledger checker trustworthy

### Measure effect inside the normal build

1. Extend [override_entry_for](../scraper/specs/resolvers/reference.py) to
   explain which key won, how it matched and which other entries it shadowed.
   Have the checker and workbench consume that same result. Today the checker
   counts 31 alias routes as reached. The build selected 404 exact keys and
   28 aliases. Test exact, alias chain, multiple aliases, part-number fallback,
   one entry reaching several products, a split, a returning id and collisions.
2. Capture the pristine matched product, original listings, current alias
   context and complete facts before overrides. Extract the existing resolution
   sequence in `build.py` behind one interface. Use it for the real answer and
   a shadow answer omitting one field. Preserve the current ordering of
   validation, witnesses, derivation and inference. Re-run lookup when removing
   an entry so another alias can become effective. Record invalid, rejected
   and overwritten fields separately. One effective field must never hide an
   ineffective sibling in a multi-field entry.
3. Compare after name and manufacturer corrections, spelling normalization,
   final identity vetoes and QA reconciliation. Record the typed value, source,
   downstream fields, exported value, picker inputs and exact QA pairs gained
   or lost. Distinguish a correction, a review-only effect, a provenance-only
   change, a shadowed entry and an unreachable entry. Compare all affected
   products together for aliases, shared lookups and catalog-wide operations.
4. Compute local comparisons from the captured inputs once. Verify ambiguous
   results and every proposed migration with fresh isolated full builds. Keep
   the detailed result in the ignored same-run replay. Match revision, build
   time and input fingerprints, including prior alias metadata and the actual
   optional reference index. Missing or inconsistent evidence yields
   **unverified** and a diagnostic. It cannot justify cleanup. Retire
   `_rebuilt` as a source of removal advice once parity is proven.

**Acceptance.** First land a behaviour-preserving extraction. Require
equivalent catalog, public files and QA on the pinned baseline. Then reproduce
the 16 changes, 182 additional pairs, alias collision and a true no-effect
control in the shadow check. Measure runtime against the current publish job.
Avoid one full catalog build per field. Keep the existing ledger warning
and thresholds during comparison.

### Reconcile reachability with the actual observations

| Evidence at the pinned build | Change and test |
|---|---|
| Four unreachable overrides | Three were single-listing Ivory products in `7f8e4195`. Their keys `85533`, `133389` and `67856` each had one valid absence and no saved anchor. The fourth, `80279`, had three absences and was gone. Reconstruct candidate anchors only from verified historical assignments. Require review for ambiguous mappings. Keep eight separately verified paused-source entries deferred. |
| 11 blocked pairs vs budget 8 | `_seen_recently` constructs a key from the vendor SKU. [Matching](../scraper/matching.py) uses URL ids for Ivory and 1PC. Using cleaned listing keys on the same window found three recently seen Ivory ids covering four pairs. The count fell to **7** with no deleted pair. Pin the inclusive cutoff and test repeated barcodes, changed SKUs and invisible characters. |
| 11 dismissal keys without a case vs budget 10 | Seven still resolve to live products. Identify whether the dispute disappeared, a product moved, or a listing is missing. Check the full case set, including closed history and aliases. The public export retains dismissed rows but omits audit-only rows. Require individual review before archival. |
| 10 detail discrepancies vs budget 40 | Nine SKUs had only unusable specs. The tenth had a usable row and a ledger SKU prefixed by U+200E, stripped on only one side. Share [detail acceptance and key handling](../scraper/make_detail_pending.py) across mark, pending and check. Separate price refreshes, unusable attempts and actual missing records. Test Ivory catalog ids and the unique legacy barcode fallback. |

Use [lifecycle replay](../scraper/ops/lifecycle.py) as of the catalog clock,
including the 14-day freshness window. The current [snapshot reader](../scraper/ops/snapshots.py)
loads vendor files but misses separate `tms_partial.jsonl` observations.
Feed verified regular partial sightings into lifecycle as positive evidence
only. A sighting resets misses. A partial never establishes absence, counts
as a complete crawl or creates a regional pair. Test missing → partial sighting
→ missing, two valid absences at least 36 hours apart, return, pause and
a newer snapshot present during replay of an older catalog. A gone listing
can return. Its blocked pairs still protect future grouping.

Keep the other budgets visible. Five manual groups lack a live listing
(budget 6), 1,618 enrichment entries lack a matching code (1,700), 407 covers
are unused (900) and one image block matches nothing (3). Separate unused
cache inventory from a failed join on a live SKU. Never prune by count.

## 2. Prevent new ledger debt at the point of review

The [review instructions](prompts/qa-resolution.md) already distinguish
a correct answer from a correction. Enforce that distinction in
[the workbench](../scraper/qa_tool.py) and in a diff check for hand edits.

| Situation | Proposed action |
|---|---|
| A parser confused two measurements or a filter with a fact | Fix the earliest reader. Add a failing fixture without the workaround, then replay with real decisions. |
| The exact product has the wrong answer or a missing applicable fact | Preview a typed override. Require a changed final answer, listing anchors, exact variant, source URL or local observation, label, unit, conditions and reason per field. Verify the answer after rebuilding. |
| The natural answer is right and a specific disagreement is settled | Save an evidence-scoped confirmation using [review_record and reconcile](../scraper/qa_reporting.py). Include the independent source that justified the decision. If replacing an old override, construct the receipt **without** that override so the published source, value and rivals match. |
| The disputed facts describe different products | Resolve membership first. Escalate conflicts with curated groups or vetoes. Re-evaluate affected specs and aliases after matching. |
| Evidence is insufficient or authorities disagree | Keep the decision open. Group unchanged cases by missing evidence and show new or changed ones first. Keep every case in the uncapped count. |

**Write safety.** A stale replay currently falls back to the public sample.
Label that view explicitly and make it read-only for evidence-dependent
actions. Bind writes to the build, exact evidence and current ledger digest.
Validate and preview the whole change, serialize writers, use atomic file
replacement and verify the resulting diff. Fail visibly on malformed input.
The current `set` writes to a live id even when the effective entry is an
alias. Preview all fields that would lose precedence. Refuse accidental
shadowing, duplicate manual membership and stale clicks. Test
`tms:C14600KT`, currently in two manual groups. Keep fuzzy actions keyed by
both listing keys.

**Decision scope.** Seven identity-merge ids each cover two different sets
of offers today. All 14 rows are dismissed. A dismissed identity flag can
also remove the veto on manufacturer-backed spec resolution. For new
identity, packaging and duplicate reviews, fingerprint the involved listing
keys, relation, relevant identifiers, variant axes and packaging evidence.
Exclude volatile price and clock changes. Use the same evaluation in final
identity vetoes, operations and the workbench. A changed member, conflicting
part number or changed axis requires review on all implicated products.
Test harmless re-keying and changed evidence under the same product id.

**Existing decisions.** Preserve legacy behaviour and scoped receipts during
shadow evaluation. Flag changed evidence under a legacy key or override
independently, even if its current disposition is fixed or dismissed.
Prioritize compatibility fields, identity collisions and then high-volume
families. Only 12 of the 447 entries have listing anchors. Recover historical
evidence before proposing a migration. Never infer approval from today’s
winning value. For each owner-approved batch, archive original records first,
replay individually and together, verify the new receipts, and retain a
reversible mapping. A cleanup tool must check the same full evidence and
ledger digest as its preview. No automatic deletion or mass conversion.

## 3. Catch wrong values before they reach matching

The increase from 19 to 26 cases consists of six additional spec comparisons
and a duplicate-vendor review. These builds include both code and observation
changes. Use the examples below as regression inputs.

### Two fixes to develop separately

- **Unknown colours.** [clean_detail_value](../scraper/specs/labels.py)
  treats the first word of `לא ידוע` (“unknown”) as a negation. The colour
  reader passes `no` through. That value appears in **13** public memory
  products, with only one open colour dispute. Recognize the complete unknown
  phrase first. Reject boolean tokens in colour fields before listing
  attributes enter matching. Preserve explicit negatives on applicable
  boolean fields and real two-tone values. Test `tms:D432G3200SA3RD` with
  and without the black title on `1pc:153135`.
- **GPU dimensions.** [The GPU reader](../scraper/specs/resolvers/vendor_struct.py)
  falls back to the first number when it cannot find length. For
  `tms:11350-04-20G` it reads `W=111 H=46 D=244mm` as 111 mm. Ivory
  `133692` explicitly labels 244 mm as length. Preserve the labelled axes
  and units. Prefer explicit length, accept a vendor layout only with
  verified examples and keep unsupported or conflicting axes for review.
  Test both width-first and length-first layouts, missing axes, bracket vs
  board dimensions and disagreeing explicit measurements. Never default to
  the first, largest or D axis across vendors.

**Stress test.** In a separate in-memory build I suppressed that Hebrew
placeholder and skipped every W-first GPU cell lacking an explicit length
match. Open QA fell from 26 to 24. Two colours became Black and 11 became
unknown. All 18 listings on 12 renamed memory products followed one-to-one
successor aliases. **39 GPU lengths became unknown**. Reject this blanket
change. Review those 39 against exact source rows and test the picker
before releasing any dimension rule. A missing length can hide a fit warning.

### Keep real disagreements visible

- On `1pc:204149` the title and one detail cell say 16 GB while a second
  says 12 GB. On `1pc:205755` the title says Wi-Fi 6E and the detail says
  Wi-Fi 6. Preserve each original label and value, distinguish contradictory
  cells from independent sources, and seek exact-SKU proof. The Sapphire
  card still has 3 vs 4 displays and 450 vs 750 W after excluding the width.
  Review the two 1PC FRAME 4000D offers by listing and part number.
- Retain the original 14 weak-basis CPU packaging cases. Default Box is an
  identity fallback. The past T-suffix and pull dismissals confer no general
  authority on retailer codes, condition or equal prices. Keep Box and Tray
  separate. Retain both 5000T clearances, both cooler power disputes and
  NH-L12Sx77 height for source or configuration review. NSPR cannot supply
  watts. A mount-specific height needs its configuration.

### Expand by measurement, one family at a time

Extend existing [measurement readers](../scraper/specs/measurements.py)
and `Fact.evidence`. Preserve source label, raw value, unit, object, metric,
configuration, listing, origin and fingerprint for risky fields. Keep typed
answers and public schema stable. Use those facts in ranking, validation,
QA comparison and the workbench. The matching projection and copied supplier
text contribute no new witnesses. Preserve the two independent sources
required for replacement by a title witness. A single witness can raise QA.

For every newly seen model or changed detail template, check the winning
facts even when all sources agree. Look for placeholders in identity axes,
contradictions inside one listing, new label gaps, lost applicable fields
and changes to a known compatibility answer. Group repeated examples by
vendor, category, original label and measurement. Send unresolved gaps
to the existing bounded detail queue when a usable detail is missing.
If detail already exists, inspect the parser and cached exact-SKU evidence
before considering any additional collection.

| Order | What to distinguish | Regression that must stay visible |
|---|---|---|
| Compatibility | Board revision and memory type/maximum, case limits vs installed configuration, drive form factor vs bus | B760-I DDR4/DDR5, 192/256 GB and both Toshiba S300 gaps. Test exact model against a sibling and remove the override in the fixture. |
| CPU, RAM and power | Performance vs efficiency core clocks, default vs configurable power, tested vs boot profile, kit vs module, 80 PLUS vs other certifications | 285 vs 285K, `1pc:218804` 16 vs 1×64 GB, Gold vs Bronze. Verify the source before applying kit arithmetic. |
| Ports, storage and networking | Connector vs signal, physical slots vs lanes, partial vs complete counts, alternative PCIe modes, separate network ports | Extra explicit HDMI, M.2 SATA vs PCIe, incompatible lanes, Wi-Fi 6 vs 6E. One supported mode cannot erase another. |
| Variants and appearance | Body vs accent vs lighting, normal vs high-speed fan, pack count, model suffix and revision | White vs black, OC vs non-OC, RGB presence vs protocol, different capacities and distinct manufacturer numbers. |

Review the broadest [audit rules](../scraper/specs/report.py) first. Today
the 7% capacity test sends even 500 vs 480 GB to audit history while
[the title witness](../scraper/specs/witness.py) uses narrower arithmetic.
Other rules accept overlapping speed ladders, sorted dimensions and some
chipset-based USB-C video claims. These are leads for verification. Require
the actual unit, scope, completeness and variant evidence for each rule.
Keep harmless copies separate from claims requiring authority. Apply final
identity vetoes consistently to every authority-dependent decision.

For new automatic decisions reuse [off, shadow and enabled modes](../scraper/specs/resolution.py).
Keep the selected answer separate from whether a rival deserves review.
Test every rival, invalid fact and changed final value. Reject ambiguous
joins and competing primary sources. When a reference conflicts with an
exact manufacturer sheet, compare part numbers, revision and configuration.
Fix a demonstrably wrong join at its source. A genuine conflict requires
review before changing the value. Preserve source precedence. Stage cache changes by
field and exact key, inspect every changed join, value and conflict before
promotion, and preserve the prior cache for rollback. The ASUS refresh
in the report illustrates why a whole-brand refresh needs its own comparison.
Use cached evidence first and retain [source restrictions](../scraper/mfr/README.md).

## 4. Rollout and proof

| Change set | Evidence required before advancing |
|---|---|
| 1. Pin the current behaviour and add diagnostics | Fixture coverage for the failures above. Reconcile every ledger category, full QA, public sample and build id. No production data change. |
| 2. Repair listing-key, lifecycle and detail checks, then override evaluation | Ship independently measurable changes. Demonstrate same-input parity for the catalog and public data, explain every changed finding and validate shadow classifications against full builds. |
| 3. Guard new writes and scope reviews | Exercise real workbench actions against disposable ledgers. Reject stale edits, missing citations and accidental changes to other fields. Reopen a new rival, keep an equivalent re-key closed and preserve legacy data byte-for-byte. |
| 4. Release one parser or proof family per change | Start with unknown colours. Run GPU dimension work separately. Test a positive, a real contradiction, an unflagged neighbour and a different variant. Inspect every proposed closure, lost value, new pair and changed assignment. |
| 5. Review existing decisions | Start with the 16 affected products and the three shadowed entries. Review the 148 and 27 groups only against fresh evidence. Archive or change records only with separate owner approval. |

For release comparisons, freeze observations, caches, previous catalog,
aliases, history, decisions, clock and code revision. Change one input at
a time. Build each candidate once per hash seed from fresh inputs, using two seeds.
If cover backfill triggers a second normalize in CI, compare QA trends
against the last published catalog and keep the final run’s evidence.
Trace changed pairs by product, field, both values, origins and listing
membership. Re-pin when inputs change. Prove every intended move and
preserve unaffected assignments, offers, regular and Eilat prices and stock,
freshness, best offers, links, history and builder behaviour.

Extend the existing QA automation, ledger self-test, detail, operations,
identity, spec and site tests. Follow [project verification](../PROJECT_OVERVIEW.md#11-how-to-verify-changes)
for implementation, including isolated normalize, code and publish suites,
permitted spider testing and site tests, lint and build. Keep paused sources
offline. If workflow inputs change, test trigger and supersession coverage.
Code and integrity checks block. Live data quality keeps its existing
warning budgets and three-night escalation.

**How to measure success.** Compare weekly by scrape night, vendor and
field family. Keep [existing rates](../scraper/qa_metrics.py) for new,
recurring and reopened decisions per 1,000 applicable products and newly
unknown fields. Add changed evidence behind closed decisions and newly added
overrides that change no shipped field. Count independent audits of
unflagged answers, fixed fields, audit-only decisions, automatic closures
and identity pairs. Report failures with their denominators. Keep each
ledger reason and its age visible in private operations even when
[the check log](../scripts/run_checks.py) truncates the details.

Require zero unexplained output changes, false closures or wrong merges in
the reviewed release set, and zero newly written same-value overrides.
If a family fails, disable that family and rebuild from current valid inputs
with the human decisions intact. Keep unchanged open questions visible.
Use the existing private daily report only.
