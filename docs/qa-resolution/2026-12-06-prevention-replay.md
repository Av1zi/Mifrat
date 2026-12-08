# QA prevention first replay

6 December 2026 · pinned source revision `328c2859` · build clock
`2026-12-06T07:30:00+00:00` · local implementation review

## Backlog and dismissal evidence

| Measure | Reporting replay |
| --- | ---: |
| Raw spec conflicts | 16,990 |
| Consistency issues / invalid observations | 87 / 1,079 |
| Distinct spec disagreements, including closed history | 7,131 |
| Distinct spec product–field decisions / open decisions | 5,550 / 4,520 |
| Open catalog QA cases | 5,880 |
| Open examples in the public sample | 28 |
| Legacy spec dismissal keys awaiting evidence review | 932 |

The open backlog consists of 5,834 spec disagreements, 40 packaging
cases, four variant cases and two identity merge cases. Operations reads
that backlog from the catalog's QA summary. The local workbench reads
the matching run's ignored `tmp/qa-replay.json` and the fuzzy queue.
The public sample still shows 20 spec, three packaging, three variant
and two identity examples. Closed history remains available.

The reporting replay preserved all 6,003 listings, 3,545 products,
assignments, price and stock facts, category exports, aliases and price
history. Its only catalog change was the added QA summary.

The fixture reviews one of three disagreements about the same field.
The other two stay open, with the public sample capped at two spec
examples per category. The reviewed disagreement survives an unchanged
replay and a harmless product ID change. An equally ranked contradictory
source and a new value both reopen the decision. A missing listing
makes its old decision inactive. The real ledgers and archives were
retained. The backlog counts describe cases and review decisions.
Independent confirmation of wrong published facts requires a source audit.

## Identity candidates reviewed

| Candidate | Listing evidence and remaining question |
| --- | --- |
| 1stPlayer XF7 / X-J20 | `1pc:184587` names an XF7 120 mm ARGB PWM fan. `tms:X-FAN-1IN1-B` names an X-J20 120×38 mm 4,000 rpm fan. Both use `X-FAN-1IN1-B`. The conflicting model and physical evidence makes the group unsuitable as a spec example. |
| Antec CX300 ARGB White | `1pc:176905` and `tms:CX300ARGB-W` show `CX300ARGB-W`. `yahav:9573` shows `CX300-ARGB-WHITE` and describes four fans. White colour and the model name support a duplicate candidate. Confirm the code mapping and included fans before moving listings. |
| Corsair 2800X RS-R ARGB | `ivory:176272` carries black `CC-9011347-WW` and `ivory:176278` carries white `CC-9011348-WW`. The matching colour descriptions at `1pc:221842` and `1pc:221844` have no manufacturer part number. Each same-colour pair remains a review candidate. |
| ASUS Prime RX 9070 XT OC | `yahav:10443` carries `PRIME-RX9070XT-O16G`. `yahav:11828` adds a bundle suffix and already aliases to it. Ivory and TMS show `90YV0L71-M0NA00` on the XT product. The same code on `1pc:195916` accompanies a title that omits XT. The white `90YV0L75-M0NA00` product remains distinct. Confirm the code mapping and the conflicting title before regrouping. |

The review used stored listing and detail evidence. Product assignments,
human vetoes and offer observations were preserved.

The pinned CPU trace also identifies the rejected 225 Tray claim. The
1PC `1pc:189653` and TMS `tms:C225T` detail rows label `Threads #` with
`Performance 6 | Efficient 4`. The vendor parser emits 6, the consistency
check rejects 6 against 10 cores, and the final report shows 10 from the
existing no-SMT derivation. The corresponding 245 Tray rows show
`Performance 6 | Efficient 8`. Its final derivation retains 14 when the
candidate 6 is rejected. This evidence is for the later CPU metrics review.

## M.2 slot counts

The replay retained 6,003 listings and 3,545 products with identical
assignments, aliases, regular and Eilat offers, availability, price history
and other site facts. Two fresh replays at hash seeds 7 and 23 produced
identical QA, catalog and site data. Only motherboard M.2 observations and
cases changed. Raw M.2 conflicts fell from 85 to 50. The replay records
21 refused length or mode observations and removes 23 distinct M.2 cases.
The full open backlog is 5,857, and the public sample still has 28 examples.

| Board | Previous → final legacy count | Evidence and final typed value |
| --- | --- | --- |
| ASRock Rack W890D8-2L2T | 2 → 2 | `tms:90-SXGFK0-A0XBNZ` gives two slots and lists the supported lengths. Vendor `["2"]`. |
| Sapphire Nitro+ B850A WIFI7 | 1 → unknown | Extracted `2280 / 2242` gives lengths. The pinned inputs supply no count. |
| ASUS Prime A520M-A | 4 → 1 | `1pc:89856` and `tms:90MB14Z0-M0EAY0` give one slot with PCIe x4 and SATA modes. Vendor `["1"]`. |
| Gigabyte A520 Aorus Elite | 1 → 1 | `tms:GA520AORUSE` gives one slot and lists supported modes. Vendor `["1"]`. |
| MSI PRO A520M-S | unknown → 1 | `1pc:219577` labels one M.2 slot beside its bus mode and lengths. Vendor `["1"]`. |
| Gigabyte Z790 Aorus Elite AX | 4 → 4 | `1pc:126890` and `tms:GZ790AORUSELITEAX` give `3 + 1`. Vendor `["4"]`. |
| Gigabyte Z590 Aorus Ultra | 2 → 3 | `1pc:98825` and `tms:GZ590AORUSU` give `2 + 1`. Vendor `["3"]`. |
| MSI PRO B650M-B | unknown → 1 | `1pc:219578` labels one M.2 slot. Vendor `["1"]`. |
| MSI PRO H810M-B WIFI6E | 1 → 1 | `1pc:211712` gives one M.2 slot before PCIe mode and lengths. Vendor `["1"]`. |
| Gigabyte B550 X Eagle | 1 → 2 | `1pc:223448` and `tms:GB550XEAGLE` give two slots. `22110` is a length, and `4.0` describes PCIe. Vendor `["2"]`. |
| ASUS ROG Strix B550-F Gaming | 4 → 2 | `1pc:146315` and `tms:90MB14S0-M0EAY0` give two slots and specify PCIe x4 as a mode. Vendor `["2"]`. |
| Gigabyte B550 Gaming X | 2 → 2 | `1pc:93847` and `tms:GB550GAMINGXV2` give two slots with SATA and PCIe support. Vendor `["2"]`. |
| ASUS Prime B550M-K | 2 → 2 | `1pc:90236` and `tms:90MB14V0-M0EAY0` give two slots and list both modes. Vendor `["2"]`. |
| MSI PRO B860M-E | 4 → 2 | `1pc:217671` gives two labelled M.2 slots, each with a PCIe x4 mode. Vendor `["2"]`. |
| MSI PRO H810M-E | 4 → unknown | Extracted `PCIe 4.0 x4 (2280/2260)` gives the mode and lengths. The pinned inputs supply no count. |
| Gigabyte H410M S2H V2 | 1 → 1 | `1pc:100519` and `tms:GH410MS2HV2` give one slot with SATA and PCIe SSD support. Vendor `["1"]`. |
| MSI PRO H610M-S | unknown → 1 | `1pc:219574` labels one slot and lists the bus and lengths. Vendor `["1"]`. |
| MSI PRO H810I WIFI7 | 4 → 1 | `1pc:219572` labels one slot. The previous extracted `PCIe 4.0 x4` described the bus. Vendor `["1"]`. |

The comparison includes six corrected counts, three counts filled, two
unsupported counts cleared and seven values whose representation changed.
The original supported modes and lengths remain in the listing evidence.
The first replay exposed four previously valid Hebrew counts that the
candidate had dropped. The parser now recognizes those explicit slot labels.
All four counts were preserved in the repeated replay. An unchanged board
outside the open queue, ASUS X870 MAX Gaming W WIFI7, retained its
manufacturer-sourced count of three.

## Reproduce

Start each replay from a fresh copy of the pinned data, including the
previous catalog, aliases, history, tracked ledgers and the same local
PCPartDB index. Use the old parser for the reporting baseline and the
candidate parser for the comparison.

```powershell
$env:MIFRAT_CATALOG_SOURCE_REV = '328c2859'
$env:PYTHONHASHSEED = '7'
@'
from datetime import datetime
from scraper import normalize_and_match

class ReplayClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime.fromisoformat("2026-12-06T07:30:00+00:00")

normalize_and_match.datetime = ReplayClock
normalize_and_match.main()
'@ | python -
```

Repeat with hash seed `23` from a fresh copy of the same inputs. Compare
`input_hashes` in the ignored artifacts before comparing outputs. The
ignored evidence for this run includes the reporting baseline, both
candidate artifacts and the per-board diff under `tmp/qa-prevention/`
in the implementation worktree.

## Repeat after the Dec 6 1PC snapshot

Main advanced to `94cc90f4` during verification and added a full 2,144-listing
1PC snapshot for Dec 6. The reporting baseline and both M.2 candidates
were rebuilt on those inputs with the same clock. Hash seeds 7 and 23
again produced identical catalog, QA and site outputs. The comparison
reproduced all 18 board changes listed above, the 85 → 50 raw M.2 conflict
reduction and the 5,880 → 5,857 open backlog change. All 6,003 listings,
3,545 products, offers, assignments and price history were preserved across
that baseline and candidate.

The replay files for this comparison are under
`tmp/qa-prevention/new-reporting/`, `new-candidate7/` and
`new-candidate23/`. The per-board evidence is in `m2-board-diff-new.json`.

## Verification

The code suite passed all 45 checks. The publish suite returned 57 passes
and one ledger quality warning, with zero blockers. The site passed all
305 tests, lint, formatting and the production build. An offline Ivory
Scrapy fixture wrote two rows to `tmp/qa-prevention/ivory_test.jsonl`.
Live vendor behaviour remains unverified.
