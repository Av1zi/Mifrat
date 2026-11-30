# Mifrat QA continuation, 30 November 2026

Visible open cases fell from **383 to 379** in the pinned November 29 offline replay. The uncapped queue fell from **7,591 to 7,274** (317 fewer rows). 248 distinct case IDs left the open queue and 0 entered it. The target still requires 280 fewer visible cases.

These local changes build on the [previous QA pass](2026-11-30.md). The comparison uses the existing case limits and retains the published raw observations.

| Case kind | Visible before | Visible after |
| --- | ---: | ---: |
| `duplicate_vendor` | 7 | 7 |
| `identity_merge` | 8 | 6 |
| `packaging_conflict` | 37 | 35 |
| `spec_conflict` | 301 | 301 |
| `split_candidate` | 2 | 2 |
| `variant_conflict` | 28 | 28 |

## Root causes and fixes

| Field | Root cause and correction | Open before | Open after |
| --- | --- | ---: | ---: |
| `m2_slots` | The legacy export converts a one-element array such as `["3"]` into a count of 1. The separate replay corrected 18 boards and reduced M.2 rows from 410 to 41. Applying that correction awaits approval to archive eight superseded manual dismissals. | 410 | 410 |
| `onboard_video` | Identical connector lists appeared in different orders. QA compares explicit connector lists with their quantities and connector types preserved. | 335 | 263 |
| `audio` | A codec and a physical jack count shared the audio field. QA recognizes these as compatible observations when the retained spec names the codec. Competing codecs and negative claims stay in review. | 223 | 37 |
| `interface` | Short PCIe labels competed with the same bus at a specified generation or lane width. QA accepts an underspecified label when it agrees with every stated detail. Different generations and lane widths stay open. | 347 | 292 |
| `front_usb` | The front-panel parser shortened `10Gbps` to `1` and lost counts, USB generations, and connector types. It now keeps those details and distinguishes a combo audio jack from separate audio jacks. The product merge changed 42 front-panel specs. The remaining port-list cases include partial counts and actual disagreements. | 366 | 366 |

Same-vendor Box and Tray alerts previously included offers whose own titles already placed them in distinct products. Alerts still open for weak labels, contradictory part numbers, or evidence of duplicate listings. The original case IDs, observations, and dismissal history remain available. The rule marked 49 comparisons resolved, including 2 previously open alerts.

## Product decisions

- `1pc:221404`, `tms:GSK750V2`. Both sellers identify the Antec GSK750 V2 in their own product pages. Antec confirms 750 W, ATX 3.1, Gold efficiency and full modularity for this exact revision. [Source 1](https://1pc.co.il/en/web/item/221404) [Source 2](https://tms.co.il/power-supplies/antec-gsk750v2) [Source 3](https://www.antec.com/product/power/gsk-v2-750)
- `1pc:221534`, `tms:KD5AGUA80-60A300H`. Both sellers give KD5AGUA80-60A300H. KLEVV lists this code for the same charcoal-grey 32 GB BOLT V kit at 6000 MT/s. [Source 1](https://1pc.co.il/web/item/221534) [Source 2](https://tms.co.il/brand-klevv/klevv-kd5agua80-60a300h) [Source 3](https://www.klevv.com/HyAdmin/upload/goodFile/KLEVV_Product%20Sheet_MEMORY_BOLT%20V_v8_KR.pdf?2026010501=)

The [decision receipts](2026-11-30-continued.jsonl) record the exact QA IDs.

## Verification and remaining work

- Replay kept the same 6,941 listings, 4,172 product IDs, offer prices and availability, best-offer selections, aliases, and review history. Catalog value changes were confined to front-panel ports.
- The ledger, identity, publish-set, spec invariant, category and QA regression checks passed. All 302 site tests and the Vite build passed.
- The KLEVV kit’s identity is confirmed. Its separate lighting claim remains disputed. TMS labels it ARGB, and a physical review of the exact part reports no LED bar. One distributor sheet also claims RGB. [Physical review](https://www.gdm.or.jp/review/2024/0205/523926/2) [Distributor sheet](https://res.cloudinary.com/integral/image/upload/v1700155157/SPEC/DRAM/KD5AGUA80-60A300H.pdf)
- Distinct hardware and packaging still require exact part evidence. The KSP collection pause leaves conflicting KSP titles and maker codes pending further evidence.
- The remaining M.2 rows include annotated and split counts such as `3 + 1 (SATA and PCIe 4.0 x4 SSD support)`. Those descriptions need to preserve the separate slot modes alongside the total. Changes remain local.
