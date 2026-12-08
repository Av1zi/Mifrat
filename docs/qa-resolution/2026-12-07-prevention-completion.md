# QA prevention completion replay

7 December 2026 · separate local branch `codex/qa-prevention`

The [first review](2026-12-06-prevention-replay.md) established uncapped
reporting, evidence-scoped dismissals and the M.2 correction. This replay
covers the remaining stages of the [QA prevention plan](../qa-prevention-plan-2026-12-05.md).

## Manufacturer evidence and independent witnesses

The ASUS Z890-F and B550M-A sheets still resolve by exact key. A collision
in their alternate keys supplies no motherboard facts. The BL122 fixture
still refuses an ambiguous family entry and permits closure only with
the exact fan evidence. Matching projections retain the original listing
claims in the private replay and supply no independent title witness.
Two vendors carrying a common supplier statement or the same long
verbatim title count as one source.

The shared HAF 500 clearance review covers the two explicitly listed
manufacturer part numbers, `H500-KGNN-S00` and `H500-WGNN-S00`. Both use
the same 167 mm cooler clearance and 410 mm graphics clearance. A
family-name fallback grants no authority, and the shared sheet supplies no
combined colour to either product. The case-clearance rule first ran in
shadow. All four proposed raw closures were one disagreement on the black
case: two 165 mm vendor claims plus two copies in the matching projection.
The 167 mm manufacturer measurement covers the exact black part number.
The white variant retained the same manufacturer clearances in the
comparison outside that dispute. [Manufacturer specifications](https://www.coolermaster.com/en-global/products/haf-500.html)

The source caches, offers and assignments were preserved. The reviewed
scope is recorded separately from the refreshable manufacturer cache.
Removing the scope or its field proof prevents the new automatic closure.

## Measurements

| Family | What the fixtures prove |
| --- | --- |
| Buses, ports and layouts | Display, network and USB-only rows cannot set an internal board storage interface. eGPU host Thunderbolt, internal PCIe and display outputs are kept in their own roles. Explicit HDMI and DisplayPort counts and versions survive. USB-C needs display evidence. Complete PCIe lists can be reordered without equating different lane modes or missing ports. |
| CPU and memory | Split P-core and E-core rows sum only when both counts are present. The 225 Tray and 245 Tray reproduce the rejected candidate of six and the final answers of ten and fourteen. Clock evidence preserves the core-specific readings and the overall turbo independently. The final override still wins. A mixed profile row keeps its tested XMP/EXPO voltage independent of JEDEC, including rows with suffix labels. Unknown ECC and contradictory kit arithmetic stay unresolved. |
| Physical measurements and applicability | A cooler's height and a case's clearance retain their own labels. Cut-label estimates and their projections cannot settle two explicit measurements. Pin shapes cannot invent connector quantities. Installed fans stay distinct from mounting capacity. Lighting presence cannot select an RGB standard, and Gold and Platinum remain distinct. A heatsink or explicitly external drive cannot infer an internal form factor. The coverage report distinguishes applicable missing fields from inapplicable ones. |

## Identity review and operations

The review queue surfaces the XF7/X-J20 group, white CX300, both same-colour
2800X pairs and the Yahav ASUS Prime RX 9070 XT. Each row carries the
identifiers its own listing printed and any existing curated group or blocked
pair. Manufacturer-confirmed identifiers can add further review candidates.
The fixtures keep RX 9070 and RX 9070 XT, PA602 panel variants and Box/Tray
separate. An unresolved review removes automatic spec closure from every
implicated product.

The XF7 maker sheet gives 120 × 120 × 25 mm and 600–2,000 rpm. The
distributor's X-J20 row gives 120 × 38 mm and 4,000 rpm. The shared listing
code is insufficient to transfer the XF7 spec to the X-J20. This pair is
an audited grouping error and surfaces in private operations for review.
[XF7 manufacturer specifications](https://1stplayer.com/product/case-fan-xf7/) ·
[X-J20 distributor catalog](https://cd-log.co.il/category/case-fans?tf_m0%5B0%5D=10200)

Operations reports new, recurring and reopened product–field decisions and
newly unknown applicable fields by family. It retains applicable-product
denominators and rates per 1,000. An older catalog without the decision
index leaves new and recurring counts unmeasured until the next comparable
build. The independent audit records how many fields, closures and pairs it
covered. Critical identity or compatibility findings join the existing
private operations view and daily report.

## Final comparison

The baseline uses the first QA checkpoint on `e16751fd`. The final code
replays use `a95fbba2`, which changed only collection code and its fixtures.
Raw snapshots, detail and external caches, human decisions, prior catalog,
aliases and history were pinned to the same inputs. The clock was
`2026-12-06T07:30:00+00:00`. Only the new reviewed identity and manufacturer
scope records and audit observations were added to the comparison. Each
candidate built once through the normal entry point.

| Measure | First checkpoint | Initial completion replay | Verified replay |
| --- | ---: | ---: | ---: |
| Listings / products | 6,003 / 3,545 | 6,003 / 3,545 | 6,003 / 3,545 |
| Raw spec conflicts | 16,955 | 16,777 | 16,777 |
| Open spec disagreements | 5,811 | 5,629 | 5,590 |
| Open catalog QA cases | 5,857 | 5,680 | 5,641 |
| Public open examples | 28 | 31 | 31 |
| Review-only identity cases added | 0 | 5 | 5 |

All assignments, offers, observed regular and Eilat facts, freshness, prices,
aliases, best offers and price history matched. The typed inputs used by the
builder also matched. Hash seeds 7 and 23 produced matching catalog, QA and
site outputs.

The final diff contains 78 value or provenance changes. Sixty-one board
storage-interface values changed. Fifty-three now use a supported storage
claim and eight became unknown after the only supplied claim proved to be
rear I/O or networking. Seven onboard-video rows retain their stated counts
or versions, exposing 18 additional open disagreements in that field.
Reordered expansion lists removed 91 open examples. Five CPU thread counts
and five SMT facts kept their values with updated source attribution. A
voltage regression in the first metrics replay was corrected using the
Kingston `1pc:222824` and Corsair `1pc:129571` rows. Both rated voltages
were preserved in the final comparison.

The audit covered four published HAF 500 decisions, one automatic closure
and one identity pair. The four values and the closure agreed with the
source. The audited identity pair remains a confirmed mixed grouping for
review. The board, CPU and identity findings outside the audited sample
remain review work where the evidence is incomplete.

The ignored replay directory is `tmp/qa-full/`. It contains the preserved
`base` input, phase snapshots, the `release7` and `release23` outputs, full
case evidence and `base-to-release7.json` with every affected value,
provenance and source row. The QA backlog comparison uses the uncapped
artifact, including closed history and prior review evidence.

To reproduce the preserved comparisons from the implementation worktree,
run `python tmp/qa-full/compare.py base release7` and
`python tmp/qa-full/verify-release.py`. Feeding the decision index through
the reporting comparison recognized all 4,352 open product–field decisions
as recurring on identical evidence.

## Follow-up replay and review controls

The follow-up found 48 pairs of repeated spec disagreements with equivalent
values, including 39 repeated open rows. The case collector and workbench
now give each disagreement one row and one action. Scoped receipts retain
the underlying observations and distinguish changes in the reviewed listing
from a listing that has expired. A scoped dismissal without matching replay
evidence requires a rebuild before it can be changed.

Fresh runs with hash seeds 41 and 73 produced matching catalogs, QA artifacts
and site data. Compared with the pre-fix replay, all 6,003 listings, all 3,545
products, all raw spec observations and the complete set of distinct open
spec disagreements matched. All prices, offers, aliases, compatibility
values and price history matched. The workbench and private operations both
showed 5,641 open catalog cases. The spec disagreements span 4,352 open
product–field decisions. The public page showed 31 examples. In the isolated
workbench browser fixture, dismissing equivalent observations left the other
disagreement open. Reopening restored the case and left the legacy ledger
untouched.

Main advanced to `136ebce8` during verification, adding collection of Ivory
Eilat price observations to its nightly detail job. Two fresh runs against
that revision again matched. Only the build revision and Ivory source note
changed in the catalog and site data. All snapshot inputs and QA results
matched the previous replay. The offline refresh fixture accepted a matching
Eilat price and preserved the existing regular price, specs and cover image.
The ignored `tmp/qa-doublecheck/verify-integrated.py` compares the saved runs.
Main's subsequent published build, `c5277ae4`, used the same code and
snapshots. A structured comparison found only metadata changes in the
catalog and public exports. Recomputing QA against its saved catalog kept the
same trend and audit results with the updated previous-build timestamp.

## Verification

The code suite passed all 45 checks. The publish suite returned 57
passes and 1 existing ledger quality warning, with zero blockers. The
warning covers legacy dismissals without current cases and overrides that
are unreachable or have no effect in this replay.

All 306 site tests, lint, formatting and the production build passed. The
browser suites passed 80 public page checks, four dark-theme QA checks and
68 admin checks. The public filters showed 20 spec samples and three identity
samples. The private trends table showed the full queue, 135 field families,
and the applicable-product denominators at a 375-pixel viewport.

An offline Ivory Scrapy fixture wrote two rows to the ignored
`tmp/qa-doublecheck/ivory_test.jsonl`. Live vendor behaviour remains unverified.

## 8 December release replay

The release replay pinned `b156a18e` and the existing build clock of
`2026-12-08T06:47:43.187724+00:00`. Both candidate runs agreed on the full
catalog, QA artifact and public files. Compared with an isolated build of
main on the same inputs, the candidate preserved all 5,979 listings, 3,560
products, every assignment, alias, offer, regular and Eilat price and stock,
cover coverage, and price history. That includes 169 observed Ivory Eilat
prices. Builder compatibility inputs and the existing four core gaps matched.

Raw spec conflicts fell from 17,003 to 16,790. The 96 value or provenance
changes covered 61 storage interfaces, 18 M.2 slot counts, seven onboard-video
values and ten CPU provenance entries. Two old M.2 rows contained only device
lengths or bus details and became unknown. Eight board storage-interface
rows became unknown after unrelated I/O claims were refused. Four raw HAF 500
closures still represented one audited disagreement. Five identity candidates
remained in review. The private queue contained 5,713 open cases, and the
public export contained 35 open examples.

The code suite passed all 45 checks. The publish suite returned 55 passes,
three quality warnings and zero blockers. The same three checks warned in
main's report. The golden warning concerns an existing GPU alias, and the
spec-invariant warning concerns a vendor's PSU type label. The ledger now
flags six more historical dismissals because the five CPU thread-count
disputes and one Wi-Fi-as-storage dispute are gone. It also flags a redundant
white HAF 500 colour override. The ledgers were preserved. All 306 site tests,
80 public browser checks, 68 admin checks, lint, formatting and build passed.
