# Spec QA backlog: evidence and pipeline fixes

## Where the count came from

On December 8, the admin report moved from the public sample to the uncapped
QA queue. `b156a18e` showed 20 sampled spec cases; `5e42fe61` showed 5,653
open spec comparisons, covering 4,392 product–field decisions. The December 9
build `b1e2686c` reported 5,620. Before the reporting change, the December 3/4
audit had already found 5,830 open spec comparisons behind the sample. Raw
merge comparisons and open review decisions had been counted together.

`94122cb0` retired 2,306 audit-only comparisons and removed 64 false RAM
conflicts after distinguishing boot speed from rated speed. The next catalog,
`da989d66`, held **3,310 open catalog QA cases**, including **3,250 spec
comparisons** (2,637 product–field decisions). This report tracks the full
uncapped queue. The target is fewer than 50 open cases.

## Evidence used to close cases

### Different labels for different parts of a storage interface

The same Kingston NV3 (`1pc:173275`) states “NVMe” under Interface and
“M.2 PCIe” under Storage Interface. Those describe the protocol, the physical
form factor and the bus; they can all be true. The KLEVV C715 entry
(`ivory:180256`) similarly states “PCIe 3.0 x4 NVMe” and “M.2 2280”. Compare
the individual claims, retaining both original rows. Two concrete generations,
lane counts, protocols or M.2 sizes that disagree remain review cases.

### BIOS and integrated graphics name versus detail

“UEFI AMI” does not contradict “256 Mb Flash ROM, UEFI AMI BIOS”; only the
second row gives a ROM capacity. “Radeon 740M” is a more specific AMD Radeon
Graphics name. Contradictory capacities, distinct GPU models and explicit
absence remain actionable.

### Ivory DisplayPort filter options and case front-panel controllers

`ivory:140366` (Gainward RTX 5060 Ghost) carried builder filters for one, two,
and three DisplayPort outputs at once. Its detail table actually states one
HDMI and three DisplayPort outputs. Refuse mutually inconsistent count filters
for one listing; use the exact detail count when present. With filters alone,
leave the total unknown rather than picking the first cut.

`1pc:215503` put an RGB controller inside a front-panel USB/audio list. A
controller is a separate component. Keep the raw row and exclude the controller
from the port fact so it cannot compete with a real connector list.

Selections for motherboard video/USB and case front-panel connectors now
prefer the original observations over the matching copy and builder filters.
Repeated positive filter chips describe included kinds. An explicit speed,
connector count or port role that disagrees with another observation stays
open. “RGB” by itself in a listing title is a lighting presence claim;
explicit analog wiring, addressable type and no lighting are different claims.

Part numbers with the same letters/digits in the same order can differ by
spaces or hyphens. A recorded part number in a model field is an identifier,
and a model suffix that exactly repeats the four verified memory-kit metrics
is display detail. The matching pipeline still owns physical variant checks.

The detail resolver records calculations of case volume from outer dimensions
as calculated evidence. When a source states its own volume, the calculated
bounding box does not present another independent volume measurement.

### Exact part numbers and misleading retailer labels

For a physically identified product, a direct maker document can settle an
alternative repeated in several retailer tables when each retailer prints the
document's exact part number. If the maker and Icecat matched that same printed
part number, the maker's own copy takes precedence over its syndicated copy.
The rule requires the expected field/units and current selected value. A different
part number, competing primary source or unresolved identity stops the decision.
Fan performance and case clearances retain their specialized proof rules.
A clearance may also close on an exact-key manufacturer sheet (complete,
fingerprinted, correct meaning/unit, matched key among the sheet’s SKU keys)
without the reviewed shared-variant scope; shared-scope sheets still require
their label/raw proof, and identity uncertainty still vetoes. The unit check
compares against the schema unit: clearance fields carry no separate unit
metadata, so a sheet stating “mm” and the schema’s empty unit agree, while a
sheet stating a different unit still fails. (Exact-key sheets store no unit;
requiring the literal “mm” rejected every exact-key clearance proof.)

`1pc:164070` states “16GB” under memory capacity and “DDR5” under memory size.
The second row gives memory type; the `5` is not a capacity. Combined `DDR5 32GB`
cells provide the explicit 32 GB. A genuine conflict such as `1pc:218804`'s
16 GB and 1×64 GB remains open.

### Motherboard radios and video output roles

The TMS networking cell “Wi-Fi 6/6E (802.11ax)” describes an ambiguous radio
generation; it cannot prove the absence or presence of 6 GHz support. Its LAN
and Bluetooth measurements stay intact. Select an exact Wi-Fi version when a
separate source supplies one. A motherboard graphics-device name such as
“AMD APU” describes something other than its outputs. A product listing's
positive port-kind summary can omit a count; two explicit different counts
or a documented additional connector remain open.

### Two new compatibility gaps and an already-separated CPU pair

- `tms:900-2G153-0000-000` names the RTX PRO 6000 Blackwell **Server** Edition.
  [NVIDIA's exact Server Edition page](https://www.nvidia.com/en-us/data-center/rtx-pro-6000-blackwell-server-edition/)
  specifies “96 GB of ultra-fast GDDR7 memory.” The listing receives that
  memory-type value with its own listing anchor.
- `tms:VCQPQUADROSYNC2-PB` is the Quadro Sync II synchronization board.
  [NVIDIA's Sync documentation](https://www.nvidia.com/en-us/design-visualization/solutions/quadro-sync/)
  describes its role in multi-GPU display synchronization. It belongs under
  accessories; the GPU memory requirement does not apply.
- The Ryzen 9 9950X3D Box listing `ivory:128577` already ships separately
  from the Tray listings. Box is supported by its title and
  `100-100000719WOF`; Tray by the other titles and `100-000000719`. The split
  can close automatically only when both sides have this direct agreement.
  TMS puts its exact AMD ordering number in the SKU cell; the parser accepts
  that exact maker number and continues to refuse a retailer's C-code.

### Case size, motherboard storage, and wired networking

“Mini Tower” is an enclosure type; “ATX” is a supported motherboard format.
Those claims can coexist, whereas “Mini Tower” and “Full Tower” compete.
A motherboard storage list may contain the whole rear I/O table; discard
clearly unrelated USB, display and network entries when the same row gives
an internal interface. Compare storage lists only when their entries pair
unambiguously; a different bus or a missing interface stays visible.
“Realtek 2.5Gb Ethernet” and “LAN 2.5 Gb/s” state the same rate. An exact
different speed or a different explicitly identified controller still conflicts.
A multi-speed string such as “10/100/1000Mbit” is the 1 Gb/s class, and a
chip name beside a speed/presence row on the same listing describes the same NIC.
Brand aliases are the same maker (“Lancool” for Lian Li, “Ivory Gaming” for
Ivory, “Western Digital WD” for Western Digital). A CPU-support value that is
one entry of a fuller support list is a partial claim, not a contradiction;
a socket name remains a different facet.
Port-kind lists are partial claims in either direction: a presence summary
beside a counted list, or a builder-filter facet beside a structured detail
row, can omit kinds and counts without contradicting them. VGA and D-Sub name
the same connector, as do the DVI variants, and a Type-C connector carried by
USB4 or Thunderbolt text is still a Type-C video kind. Crossing lists (each
side naming a kind the other lacks), two explicit counts, and a counted
filter claim stay open. The same comparison applies at value level when
neither side is a builder filter: kind lists comparable by inclusion with
no differing explicit count agree, whether the summary arrived labelled as
a presence list or as an uncounted port list (comma separators and a bare
“DP” token read the same way). A motherboard storage list may likewise
state only part of the other list when every shorter entry pairs uniquely
into the longer one (exact-token matches included, so an unparseable token
such as SlimSAS can still pair with itself); entries that pair ambiguously
or claim a different bus stay open. Cooler socket lists are partial claims
after expanding the generic LGA115X to LGA1150/1151/1155/1156.
A derived chipset-table CPU-support value and a vendor partial entry that
both sit inside the fuller vendor support list do not contradict it; a
socket name still does. On graphics cards, the chip maker (NVIDIA/AMD)
beside the board maker (PNY/MSI/PowerColor) in the manufacturer field names
the same card’s two roles, not two makers. ASUS techspec pages now supply
onboard video to the manufacturer cache: the parser reads the Graphics
section (falling back to the rear-panel list), counting DisplayPort/HDMI/
DVI/VGA outputs and USB4 or Thunderbolt ports stated to carry display
output. The cache was refreshed for the matched ASUS boards, and the
remaining ROG Strix/Crosshair/ProArt onboard-video boards (whose pages
live on rog.asus.com outside the global sitemap index or failed the strict
name match) were fetched individually, verified by chipset and socket,
and registered under their printed part numbers. (A full cache refresh was
tried first and reverted: the 80 refreshed pages added more manufacturer
conflicts than they settled, so only the targeted onboard-video entries —
trimmed to onboard/chipset/socket — were merged into the previous cache.)
The manufacturer join itself now keys on the product brand matching
computed rather than the provisional manufacturer spec, because a vendor
detail row can name the chip maker (AMD/Intel) in that column and silently
miss the board maker's page for those products.)
Board storage lists pair by
best match: a shorter entry prefers the longer entry sharing the most
facts (a generation-exact SATA row over a bare M.2 SATA row), exact-token
matches (including counted spellings such as “4x SATA”) win outright, and
rows are read through their punctuation (“PCIe® 4.0”, “SATA III (6Gb/s)”).
Audio rows compare codec against port count in either direction, including
codec model codes without the word “codec” (SupremeFX S1220A beside
“5 port”); two different codecs still conflict. Generation labels compare
after removing ordinal suffixes and the generation word (“14th
Generation” beside “Gen 14”). Dimension triples compare within rounding
(“242.1 × 520.9 × 490.9 mm” beside “W=242 H=521 D=491mm”); a triple whose
values differ by more than rounding stays open. Family tokens in memory
model names match as vendor typos or truncations at equal token counts
(“Vengence” beside “Vengeance”, “Dominat Titan” beside “Dominator
Titanium”); extra edition tokens still block. Graphics-card and CPU model
fields compare after removing maker words, a printed part number inside
the longer name settles that naming, and an AMD “-1000001084WOF” ordering
code matches its verified part number without the WOF suffix. The derive
rule now labels 2xx Intel Core Ultra parts “Ultra Series 2” (Arrow Lake),
matching the vendor labels instead of the generic “Ultra Series”.
USB facet lists follow the same rule: a generic
summary (“USB 2.0 | USB 3.2 | USB Type-C”) beside a full rear-panel list
(“USB 4, USB 3.2 Gen2, USB 3.2 Gen1, USB 2.0”) states part of the same ports,
with bare “USB 10” read as 10 Gbps and USB4/Thunderbolt implying a Type-C
connector. Explicitly different speeds or connectors still conflict.
A reference value already outranks title fragments and weak inferences
(ranked source); a manufacturer rival below vendor tier remains a real fight.
Memory model names reduce to their family tokens once verified kit facts are
removed — module count/size/total, speed, CAS, manufacturer, verified colour
and form factor, profile words (XMP/EXPO/AMD/Intel editions), a printed part
number that is already a verified part number of the kit, and verified
lighting words. The dropped name may abbreviate the kept one, or the kept
name may be nothing but that verified part number. Extra edition words only
on the dropped side (a “Platinum” the computed name lacks) stay open, as do
unverified lighting or colour words and vendor misspellings. Power-supply
model names follow the same token shape after removing the wattage: the
series token with its wattage digits stripped (“HX1500i” → HXi, “RM1000x” →
RMx) plus verified colour/manufacturer words. A screen side panel is a
windowed panel with a screen mounted on it. “SFF” against a Mini-ITX tower
name is the same size class. Case motherboard-format lists and expansion
slot lists are partial claims when one token set sits inside the other
(comma and pipe separators read alike). Front-panel USB lists may carry the
audio tokens beside the ports; the audio tokens are not port claims.
Bluetooth presence (“Yes”) beside a version (“Bluetooth 5.4”) is a presence
claim; two different versions still conflict. Corsair sells its addressable
fans under its own plain “RGB” name, so RGB beside ARGB on a Corsair fan is
one lighting claim. Retailer-abbreviated Gigabyte board codes keep the
maker code’s characters in order (“B650GAMXAX” inside
“GB650GAMINGXAXV2”); a code that is not an in-order abbreviation stays open.
Storage interface rows written with parentheses or slashes (“NVMe (PCIe
Gen 3 x4)”, “PCIe Gen5 ×4 / NVMe”) parse to the same bus/generation/lane
facts as the plain spellings. Wired-network rows compare by their parsed
chip core and speed class: a parenthesised multi-rate list, a leading port
count, a bare “2.5G” suffix, or the same chip named “8111HN” beside
“RTL8111H Gigabit” describe one NIC; a presence row (“Ethernet”) beside a
measured row on another listing is a partial claim. Lighting token lists
compare by inclusion (“ARGB | LCD” beside “ARGB”); RGB beside ARGB also
closes for be quiet! cases, whose fans are sold as ARGB while syndicated
catalogues write RGB. Fan-mount lists compare per size: a shorter mount
list inside a longer one states part of the same mounts. A reference
form-factor value outranks vendor and catalogue rivals (a manufacturer
rival still stays a fight), and weak title fragments never compete on form
factor. A single title-derived colour inside a factual two-tone finish is
a partial colour claim; two factual finishes that differ stay open. A
memory-bus width (“192-bit”) written into a GPU interface column is not a
bus claim. U.2/U.3 are NVMe form factors, not rival interfaces. Storage-interface
rows also arrive joined (“SATA3 and M.2 PCIe”), with curly inch quotes, or with counted and
dual-generation spellings (“4x SATA3”, “M.2 PCIe 4.0/3.0”); the comparison
expands and normalizes them before pairing, and it applies whichever of
the two rows won the merge, since the published list may come from a third
listing. A builder filter’s extra Type-C video facet closes when the
board’s own USB list carries USB4/Thunderbolt/Type-C ports (the facet is
that rear port). Case-type hyphens are presentation (“Mid-tower” beside
“Mid Tower”). Title-derived base/boost clocks never outrank the reference
row (a manufacturer clock still fights it). A roundup (xref) colour inside
the fuller finish is a partial colour claim like a title-derived one, as
is a builder-filter colour facet. GPU bus wording compares generation and
lanes independently (“PCI Express 5.0” beside “PCIe 5.0 x16”), while a
bit-width value in the interface column never counts as a bus claim
regardless of which row won. Three more ASUS boards (B850-A/B850-F/X870E-E
Gaming NEO) carried the stale 192 GB reference maximum against ASUS’s own
256 GB techspec; those are recorded as overrides like the earlier fifteen.
Two more boards kept the reference 256 GB against title-derived 192 GB
claims (ROG Strix Z890-A, ProArt X870E-Creator); ASUS’s own pages state
256 GB for both, so they carry the same override. Prime Z790-P WIFI6’s
192 GB reference value is likewise pinned: the ASUS cache entry for the
board (CSM page, shared hardware) states 192 GB against a 128 GB vendor
row. The thirteen remaining memory-maximum rows were settled the same way
from the makers’ own pages (MSI/Gigabyte/ASUS specification pages, reached
directly or through their indexed spec text where the sites block scripts):
B650 Gaming X AX V2 and PRO Z790-P WIFI move to 256 GB, the MSI B760/H610
DDR4 boards to their 64/128 GB page values, and the boards whose reference
value the maker confirms (B550M DS3H R2, B760M Bomber/Gaming WiFi, PRO
H610M-E DDR5, H810M Gaming WiFi6E, Prime H610M-K) are pinned at that value.
Storage-interface audit closures are no longer vetoed by unrelated invalid
rear-I/O rows on the same field (those rows never entered the merge and
stay in the invalid list); identity uncertainty still vetoes. A stated
case volume beside the bounding-box calculation is a different definition,
not a competing measurement, in either direction. Reference GPU lengths
outrank title-derived computed lengths the same way reference clocks do.
USB facet tokens ignore parenthesised Gbps annotations (“USB4 (40Gbps)
(Type-C)”), and a filter’s extra Type-C video facet is corroborated by a
current-generation chipset (USB4/Thunderbolt rear ports carry DisplayPort)
even when the vendor USB summary omits the port. The bounding-box metric
rides inside projection evidence inputs, so volume comparisons look there
as well as at the fact’s own metric. Gigabyte joins the plain-RGB makers
above. (A be quiet! fetch was attempted for the remaining case-type rows
and stopped at HTTP 429 per the scraping rules; no retry was made.)
Ivory builder filters can name the other CPU vendor’s graphics (for example
“Intel Graphics” on an AMD Ryzen listing). When the product’s manufacturer
is AMD, that filter cannot describe the product; the reverse holds for Intel.
“Ryzen 7000 Graphics” is the family name for the same Radeon graphics.
Storage NAND rows may give the architecture (“3D”/“V-NAND”), the cell type
(TLC/MLC), or both; those facets do not contradict unless both sides name
different cell types. Marketed capacities appear in decimal and binary
spellings (1000/1024 GB, 480/512 GB); values within 7% are the same marketed
size, while a larger gap stays open. A PSU model suffix may repeat the
verified wattage and colour (“VITA GM 1000W White” versus “VITA GM”).

### Exact-SKU decisions from the remaining queue

- The [Lian Li O11 Vision Compact spec table](https://lian-li.com/product/o11-vision-compact/)
  lists `O11VPX` Black and `O11VPW` White. It states **167 mm** CPU-cooler and
  **408 mm** GPU clearance, correcting retailer claims of 160 or 165 mm for
  cooler height. It also lists two dedicated 2.5-inch mounts and two shared
  3.5/2.5-inch mounts. The maximums are four 2.5-inch drives or two 3.5-inch
  drives plus two 2.5-inch drives. The manufacturer cache and reviewed scope
  record the exact codes and the actual table labels.
- `tms:900-5G153-2200-000` and `yahav:11626` both print the same RTX PRO 6000
  Blackwell Max-Q part number and **96 GB** in their titles; TMS's dedicated
  video-memory row independently confirms 96 GB. Yahav's 48 GB detail row
  contradicts its own title. The published 96 GB stays, with a scoped receipt
  that reopens if the compared claims or selected value change.

### Identifier spelling, panel material, series prefixes, and estimated height filters

- Two-tone colour names use slash-separated tokens. “Black / Silver” and
  “Silver / Black” are the same finish; dropping one colour is not.
- Gigabyte identifiers may or may not carry the `GV-` prefix. Compare the
  identity key used by matching, and treat a losing identifier already present
  in the published identifier list as included rather than contradicted. The
  published list may append the model code after the merge, so this check runs
  against the final list. A UPC, retailer SKU or different manufacturer number
  remains a separate claim.
- Memory model names may repeat the verified kit metrics around the short
  family name, in either order (“Vengeance 2x24G 6000 CL30” versus
  “Vengeance”). Close only when every extra token is accounted for by the
  verified module count, module size, total, speed, CAS latency, memory type,
  profile or manufacturer; an extra edition, lighting or model token reopens it.
  The one lighting exception is the word RGB/ARGB itself when the verified
  lighting spec confirms it: a short vendor model may carry that descriptor
  while the computed long model carries the kit metrics instead.
- “Windowed” describes the presence of a side-panel window. “Tempered Glass”
  describes that window’s material, so those two values do not contradict.
  “Mesh” remains different.
- A series may repeat or omit the manufacturer prefix, as in “Crucial E100”
  versus “E100”, or “Core Ultra 7” versus “Ultra 7”. Removing only that known
  prefix is spelling; changing capacity, model number or suffix is not.
Storage series values also arrive as title fragments (“Series 500GB”,
“III 256MB”, a bare capacity or RPM). After removing the manufacturer name,
generic descriptors (SSD/HDD/NAS/Series/III) and numeric unit tokens, a
dropped fragment that only abbreviates the kept series — or reduces to
nothing — is audit evidence. A kept side that itself reduces to nothing
against a real dropped name (“Toshiba 18TB” vs “Toshiba X300”) stays open,
as do two different real series names. Drive model fields follow the same
shape: a vendor short name inside the fuller printed name, or a verified
printed part number on either side, is one product’s naming variation.
CPU part-number lists from listing-derived codes (a retailer code beside an
Intel CM/AT/BX ordering code, or AMD 100-… tray/box spellings) name the same
already-grouped CPU in different identifier systems. Both codes stay as
audit evidence; the identity tier has already decided the grouping.
Fifteen ASUS boards carried a stale reference memory maximum (128 or
192 GB) against ASUS’s own exact-key techspec value of **256 GB** (for
example [Prime B760M-A: “4 x DIMM slots, max. 256GB, DDR5”](https://www.asus.com/motherboards-components/motherboards/prime/prime-b760m-a/techspec/)).
The manufacturer value is recorded as a per-product override in
`data/specs/overrides.json`; the reference figure does not survive.
- Ivory’s builder filter can round a cooler height to a 160 mm bucket. When
  the same Ivory listing’s detail table gives the exact dimensions and the
  matching projection carries that exact measurement, the rounded filter is
  audit evidence, not a competing measurement. Explicit measurements from
  different listings still conflict.

### Identity merges and correct distinctions verified in the browser

- Corsair’s official product pages identify `CC-9011347-WW` as black and
  `CC-9011348-WW` as white. The matching 1PC titles name the same 2800X
  RS-R ARGB model and colour, so those two identity reviews close.
- Antec’s official CX300 ARGB page confirms the white model, its UPC and
  four included 120 mm ARGB fans. TMS and 1PC print `CX300ARGB-W`; Yahav
  prints the descriptive `CX300-ARGB-WHITE` and the same 4×120 mm fan set.
  Those three listings form one manual product.
- Intel’s ordering page lists `CM8071504821015` as the Tray ordering code
  and `SRN43` as its spec code. The `...1015S RN43` listing is therefore the
  same Tray CPU as the plain ordering-code and retailer-code Tray listings;
  they form one manual product. The 14600KF Tray listings follow the same
  ordering-code/spec-code pattern (`CM8071504821014` / `SRN42`) and form the
  analogous manual product.
- Gigabyte’s official RX 9060 XT GAMING OC code is
  `GV-R9060XTGAMING OC-16GD`. The Ivory code omits only the final `GD`;
  its title still says GAMING OC. It joins the existing OC listings manually.
- ASUS maps `PRIME-RX9070XT-O16G` to part number `90YV0L71-M0NA00`.
  The Yahav model-name listings and the 1PC/Ivory/TMS part-number listings
  are one manual product. The white `90YV0L75-M0NA00` listings form their own
  manual product so the vacated black product id is not reused for white.
- Box/Tray packaging conflicts where both listing titles explicitly state
  opposite packaging are grouping errors, not ambiguous evidence. Block each
  such pair so the Box listing leaves the Tray product (or vice versa) on the
  next build. Pairs where one side states no packaging stay open.
- Other dismissed flags already separate the physical variants correctly:
  black/white Corsair RX140 fans, RGB/non-RGB Trident Z kits, the two ASUS
  X870 MAX GAMING WIFI7 SKUs, black/white Antec GSK power supplies, the ASUS
  Dual RTX 5060 Ti OC (`90YV0MP2-M0NA00`) versus non-OC
  (`90YV0MP3-M0NA00`) cards, and Maxsun’s separate SATA X8 and X5 series.
  The B850 EAGLE listings already share one product and differ only by
  hyphens in the same Gigabyte code.

### DisplayPort-alt-mode USB-C, generation prefixes, and dual-mode storage links

- A rear USB4 or Thunderbolt Type-C connector carries DisplayPort. When the
  board's own selected facts show such a port (USB4/Thunderbolt in
  `usb_ports`, a known DisplayPort-alt chipset, or an explicit
  "(DisplayPort Alt Mode)" annotation), one listing may name that output
  "USB Type-C" where another says "DisplayPort". The video-scope comparison
  merges the usb-c count into displayport only when no explicit count on
  the other spelling contradicts it; lone HDMI versus lone USB-C claims
  still cross kinds and stay open. Ivory cut-label facets get the same
  reading against manufacturer-selected lists, not only structured vendor
  lists.
- The USB-video token parser now accepts the full annotation
  "USB Type-C (DisplayPort Alt Mode)"; previously the token failed the
  full-string match, so count comparison silently skipped those boards.
- Generation labels that differ only by the lineup prefix are the same
  generation: a vendor's "Series 2" matches the derived "Ultra Series 2"
  (and "Core" prefixes likewise). The numeric and series tokens must still
  agree exactly.
- Dual-mode storage links are sets of modes, not one generation. A drive
  described as "PCIe 4.0 x4 / PCIe 5.0 x2" supports each listed mode, so a
  single-mode description agrees when its mode appears in the dual-mode
  list. Generations are never equated with each other: a bare "PCIe 4.0"
  against "PCIe 5.0 x2" stays open.

### Ethernet speeds and Wi-Fi generations pinned from maker pages

Vendor detail rows and builder filters disagree on wired speeds (a board
rated 1 Gb/s also appears as "LAN 100 Mb/s"; 2.5 Gb/s boards as 1 Gb/s) and
on Wi-Fi 6 versus 6E (the model name itself often carries WIFI6E). The
maker's own specification page settles both axes, and the verified value
is recorded as a per-product override in `data/specs/overrides.json`:

- Gigabyte A620M H / A620M S2H / H610M S2H V2: Realtek GbE LAN chip
  (1 Gbps) — `LAN 1 Gb/s`, not the 100 Mb/s filter claim.
- Gigabyte B850I AORUS PRO: Realtek 2.5GbE LAN chip — `LAN 2.5 Gb/s`.
- ASUS PRIME B850M-F and PRIME B850M-F WIFI: 1 x Realtek 1Gb Ethernet.
- ASUS ROG STRIX B850-F GAMING WIFI7 NEO: 1 x Realtek 5Gb Ethernet; the
  previously published 2.5 Gb/s value was the predecessor board's figure.
- Dual-LAN boards keep both speeds: ROG MAXIMUS Z890 HERO (Intel 2.5Gb +
  Realtek 5Gb) is `LAN 2.5 Gb/s + LAN 5 Gb/s`; MAXSUN Challenger B760ITX
  D5 WIFI (Realtek 2.5G + Intel 1G) is `LAN 1 Gb/s + LAN 2.5 Gb/s`. Each
  single-speed rival claim is then a partial claim about one port, and the
  override (highest tier) closes the pair as fixed.
- Wi-Fi 6E is pinned where the maker names the module: the Gigabyte
  boards with Realtek RTL8852CE, Intel AX210 or MediaTek MT7902 modules
  (B850M AORUS ELITE, B760 DS3H, B760M DS3H, B760M GAMING X, B850M EAGLE
  ICE, B850M FORCE), MSI B850 GAMING PRO WIFI6E, and MAXSUN Terminator
  B850M PRO DARK WIFI (MediaTek MT7922). MSI PRO B840M-B has no wireless
  module at all — `No`, against the Wi-Fi 7 claim imported from its
  WIFI7 sibling.

### PSU efficiency tiers and CPU base clocks pinned from maker pages

- Efficiency labels drift between retailer filters, but each maker
  certifies one 80 PLUS tier. Seasonic G12 GM (650/750/850) meets 80 PLUS
  Gold; Lian Li EDGE GOLD (EG1000G / EG0850G) is 80 PLUS Gold even though
  the 1000W also carries a Cybenetics Platinum rating — the two programmes
  are not interchangeable, and the published field is the 80 PLUS tier.
  Antec HCG750 Gold is 80 PLUS Gold; Super Flower Zillion DB 650
  (SF-650Z12DB) is 80 PLUS Bronze. Gigabyte's own GP-P650G page states
  80 PLUS Gold (90% at typical load), overriding the Bronze tier repeated
  by retailers, so the pin is Gold.
- Hybrid CPU base clocks: Intel ARK lists Performance-core and
  Efficient-core base frequencies separately, and retailer rows mix them
  (the rival value is almost always the E-core base). The catalog
  convention is the performance-core base — 14600K 3.5 GHz, 14700KF 3.4,
  14900K 3.2, 12700F 2.1, Ultra 9 285 2.5, Ultra 9 285K 3.7. For the
  Ultra 7 270K Plus the published 3.2 GHz was the E-core base and the
  rival 3.7 GHz was right. The non-hybrid i5-7600 keeps its ARK Processor
  Base Frequency 3.5 GHz (2.8 GHz is the 7600T). AMD: Ryzen 7 7700's
  published Base Clock is 3.8 GHz (the published 3.6 was wrong); Ryzen 5
  8500G pins at 4.1 GHz, its Zen4 performance-core base — AMD's headline
  3.5 GHz Base Clock folds in the Zen4c cores, mirroring the Intel P/E
  convention above.

### Case cooler-height clearances pinned from maker pages

Retailer filter buckets round cooler heights (160/165 mm steps), so the
same chassis appears with several near-miss values. The maker's own
product page states one clearance, recorded per product in
`data/specs/overrides.json` as `max_cooler_height_mm`:

- Cooler Master: NR200/NR200P 155 mm, MasterBox TD500 (Crystal/Mesh)
  165 mm, HAF 700 166 mm, MasterBox Pro 5 167 mm, COSMOS C700M 198 mm.
- Lian Li: B4-mATX 159 mm with its side fan bracket (165 mm without —
  the bracket-fitted figure is the headline clearance), O11 Vision
  Compact 167 mm.
- NZXT H6 Flow 163 mm on NZXT's own spec page (the 160 mm bucket is a
  retailer rounding).
- Antec: NX410 ≤168 mm, NX300 ≤165 mm, CX200M Elite ≤164 mm, P7 Silent
  ≤165 mm (both published values, 175 and 160, were wrong), AX20 Elite
  ≤155 mm (the plain AX20 is a different 180 mm chassis).
- SilverStone: FARA 313 limitation 156 mm on the maker product page,
  SUGO SG13 61 mm. The 4U RM44/RM45-360 headline limits are the
  without-retainer figures (148 mm; 137/130 mm with the expansion-card
  retainer installed), matching the catalog convention of publishing the
  unconditional maximum.
- Gigabyte C200 Glass: CPU cooler height 165 mm.

### GPU lengths and CPU TDPs pinned from maker pages

- Card length is the overall length including the bracket, as each maker
  states it. Gigabyte RTX 5080 GAMING OC is L=340 mm on Gigabyte's own
  spec page (the published 342 came from a retailer listing); RX 9070
  GAMING (OC and non-OC) is L=288 mm, so the 132 mm rival was the card
  width. ASUS Prime RTX 5080 OC Edition dimensions are 304 x 126 x 50 mm
  on ASUS's techspec page (306 in retailer copies). Sapphire lists
  PULSE RX 9060 XT at 240 mm and PURE at 240 mm against a 124 mm height
  rival, and NITRO+ at 300 mm against a 131 mm width rival — length and
  the other two dimensions keep being swapped by retailer tables.
  PowerColor Reaper RX 9060 XT lists 200 mm board dimensions and
  220 mm with bracket; the catalog convention is the overall length, so
  220 mm stands.
- TDP is the maker's default TDP, not the configurable maximum. Intel
  Ultra 9 285: Processor Base Power 65 W on ARK (125 W is the K-model
  figure). AMD EPYC defaults: 7713 225W (cTDP up to 240W), 9124 200W,
  9334 210W, and 9554/9654/9754 360W (cTDP up to 400W) — the rival values
  were the cTDP ceilings.

### Case types and maximum GPU lengths pinned from maker pages

- Tower-class labels are maker classifications, not measurements:
  be quiet! lists the LIGHT BASE 600 DX and both SHADOW BASE 800 DX/FX
  as Mid Tower and the LIGHT BASE 900 DX manual states Case Type
  "Full Tower". Antec's own spec tables give CX Mirror as Mid Tower and
  NX200M as Mini Tower. Corsair sells the 2800X RS-R as a Micro-ATX case
  (M-ATX/ITX support), so its type is Micro ATX, not ATX. Lian Li's A3
  family is classified CASE TYPE "MFF (Micro Form Factor)" with M-ATX/ITX
  support on Lian Li's own spec table, so all three A3 products pin to
  Micro ATX (the Wood edition already published that; retailer "Mid
  Tower"/"Mini Tower" labels split inconsistently). The O11 Vision-M
  pair stays open: it is a distinct product from the Vision Compact and
  maker classification evidence was not conclusive.
- Maximum GPU length follows the maker's headline spec: Fractal Design
  Define 7 Compact 341 mm (with front fan mounted, per Fractal's own
  spec table), Corsair 5000D 420 mm (Corsair tech specs), Cooler Master
  MasterCase H500M 412 mm, SilverStone SUGO SG13 270 mm (current
  SilverStone page: compatible up to 10.6"). The Corsair 5000T pair
  stays open: Corsair's quick-start guide states 400 mm while its
  current web tech specs state 420 mm, and the two maker sources
  disagree.

### Storage/GPU interfaces and fan speeds pinned from maker pages

- Samsung 990 EVO (and EVO Plus) is a dual-mode drive: Samsung's
  datasheet states Interface "PCIe 4.0 x4 / 5.0 x2 NVMe 2.0". The bare
  vendor claim "PCIe 4.0" names the other mode, not a contradiction, so
  the three capacities pin to the canonical `M.2 PCIe 5.0 x2` (the
  4000GB listing that spelled out both modes already closed under the
  dual-mode subset rule). The current KIOXIA EXCERIA G3 is a PCIe Gen5
  x4 drive (128 GT/s on KIOXIA's own spec table); the published
  reference figure "M.2 PCIe 3.0 x4" belonged to an older generation and
  the vendor's "PCIe Gen 5.0" was right — pin `M.2 PCIe 5.0 x4`.
- GPU bus interfaces: ASUS Prime RX 9070 XT OC and Gigabyte RX 9070 XT
  GAMING OC are PCIe 5.0 x16 cards (Gigabyte's spec page: Card Bus
  PCI-E 5.0); the PNY RTX 5080 ARGB EPIC-X lists Bus Type
  "PCI-Express 5.0 x16" on PNY's own page. Rival values "192-bit"
  (a memory-bus width) and bare "PCI" carry no interface claim. The
  FirePro 2270 512MB is AMD's PCIe x1 variant (AMD sold x16 and x1
  options; the 512MB card is the x1), so `PCI-Ex1` stands.
- Fan maximum speeds are variant-specific and retailers swap them:
  be quiet! Light Wings LX 120mm PWM is 1600 rpm (the original Light
  Wings PWM is 1700, the high-speed variants 2100/2500); ARCTIC P12 Pro
  A-RGB is 600–3000 rpm and P14 Pro A-RGB 400–2500 rpm on ARCTIC's spec
  sheets; Noctua NF-A12x25 G2 LS-PWM tops out at 1100 rpm and NF-S12A
  ULN at 800 rpm (600 is its with-adaptor speed); the iCUE AF120 RGB
  ELITE is 550–2100 rpm (the non-RGB AF120 ELITE is a different
  1850 rpm fan).

### Colours pinned from maker pages (fans and wood-front cases)

- Noctua chromax.black editions (NF-A12x25 G2 PWM/Sx2-PP, NF-A14x25 G2,
  NF-A14x25r G2) are Colour: Black on Noctua's spec tables; the Brown
  rivals came from the standard beige/brown SKUs. The plain NF-A6x25
  FLX/PWM is Colour: Brown (beige frame, brown impeller) — the published
  "White / Brown" renamed the beige frame, so both pin to Brown.
  Fractal Prisma AL-14 PWM is sold as separate Black and White variants;
  each product here is one variant, not the combined filter label.
- Wood-front cases publish the body colour, with wood as the front
  material: Jonsbo TK-4 Wood (Color: Black WOOD on Jonsbo's page), T7
  Black/Silver, V12 Black/White, D33 Wood White, and Lian Li A3 Wood
  White pin to their body colours. HYTE Y60 BW (CS-HYTE-Y60-BW) is the
  White/Black "Panda" colourway — `Black / White`. Antec C8 Curve Wood
  is the black case with walnut front — `Black / Brown`.
- ROG STRIX X870E-A GAMING WIFI7 NEO is ASUS's white-PCB board
  ("sleek white aesthetic", white PCB in ASUS's own copy) — White, not
  the Multicolour filter bucket.
- Left open deliberately: Corsair 5000X QL, Antec C5 Curve and CX200M
  Elite products whose listing offers are the *other* colourway than
  the product slug (identity merges, not colour disputes); Corsair
  AF140 LED colour pairs (the rivals are LED colours of black-framed
  variants); Super Flower Megacool (ambiguous); and the remaining
  motherboard multi-tone cosmetic namings (Black/Silver vs
  Black/White), where maker pages state no single colour field.
- Remaining fan speeds: Antec Neo Prizm T3 140 ARGB is 600–1500 RPM on
  Antec's own spec table (the published 1700 was wrong); Corsair AF140
  LED (2018) is 1150 RPM in Corsair's tech specs (1200 belongs to the
  older Quiet Edition); Lian Li UNI FAN CL Wireless standard-blade is
  250–2150 RPM (2100 is the reverse-blade variant).

### Identity merges confirmed, correct splits dismissed (Dec-10 cases)

Code-only identity merges (no shared manufacturer PN) are public QA cases
by design; each was checked against listing titles/SKUs and maker pages:

- Confirmed merges (dismissed `identity_merge`): MSI MAG CORELIQUID E240
  (1PC + Yahav offers are the same White E240 — the product slug said
  black, so its colour also pins to White), MAG CORELIQUID E360 White
  (1PC + Yahav, same white 360mm SKU), MSI PRO B840M-B (1PC + Ivory, the
  Ivory EAN matches the product PN; the non-WiFi board pinned in the
  ethernet/Wi-Fi batch).
- Confirmed correct splits (dismissed `variant_conflict`): E360 Black vs
  White (different PNs 4711377115735 / 4711377124157); Gigabyte RX 9070 XT
  GAMING OC vs GAMING (non-OC) vs GAMING OC ICE vs RX 9070 GAMING OC —
  four distinct Gigabyte SKUs; Corsair Vengeance RGB 6000 CL36 White in
  CMH32GX5M2E6000Z36W (AMD EXPO profile) vs CMH32GX5M2E6000C36W (Intel
  XMP profile) — Corsair lists both SKUs with different performance
  profiles. The duplicate 1PC listing of the GAMING OC card (one SKU
  truncated, the other title printing the full
  GV-R9070XTGAMING-OC-16GD) is the same product (`duplicate_vendor`
  dismissed).
- Core gaps: MSI B850 GAMING PRO WIFI6E and MAG X870E GAMING MAX WIFI
  publish no form_factor through vendor rows, but both MSI spec pages
  state PCB Info ATX — pinned `form_factor: ATX`, which also closes the
  core-compatibility gap.

### Packaging weak-basis cases closed on listing evidence

Weak-basis packaging cases (no packaging stated, title beats attribute)
were closed per product in `data/matching/qa_dismissed.json` where the
listing evidence is decisive:

- The 14600K Tray manual product: both 1PC titles state Tray explicitly,
  and one SKU is Intel's tray ordering code CM8071504821015 (proven on
  Intel's ordering page in an earlier batch) — the vendor attribute
  saying otherwise loses to the title and the maker code.
- Used/pull listings (titles state משומש/PULL): eight products. A used
  pull CPU is sold without retail packaging, so Tray is the only
  possible packaging regardless of the Box-by-default fallback.
- Retailer code suffixes, verified in-catalog rather than assumed:
  across all CPU listings whose titles state Box or Tray explicitly, 79
  Tray titles carry codes ending in T and 14 Box titles carry codes
  ending in B, with zero falsifications (TMS and 1PC share the
  convention; e.g. C10700KFB/C10700KFT, C14600KT). The same codes at the
  sister retailer often carry the explicit Tray title (tms:C6700T,
  tms:C9100TT, tms:C12900KT). Eleven single-offer products whose only
  code ends in T dismiss on that verified semantics; the i3-2100 (-P
  pull code series, whose siblings all carry explicit pull titles)
  dismisses with them. This narrowly supersedes the older blanket
  "retailer codes are not read as packaging" for suffix codes only,
  because the semantics are now title-proven in the same catalog.
- Deliberately left open: Xeon Scalable and EPYC singles (both makers
  list boxed SKUs for these lines — e.g. Intel BX806954210 BOX and AMD
  100-100000344WOF Boxed — so a bare listing proves neither), the
  10700K Avengers single (code shape ambiguous), and the mixed
  265KF/10700KF pairs, which the matcher already auto-resolves as
  explicit Box/Tray splits.

### Motherboard slot counts and chipsets pinned from maker pages

Slot counts are stated on each maker's spec page; retailer filters
routinely carry predecessor-board values:

- M.2 slots: CROSSHAIR X870E Apex and Extreme support 5 (3 onboard +
  2 on the DIMM.2 card), Prime B850M-F totals 2 (its manual's storage
  summary), TUF B850M-E and Gigabyte X870 Eagle/Gaming WiFi boards 3.
- DIMM slots: the Apex boards (X870E Apex, Z890 Apex) are 2×DIMM
  overclocking designs — ASUS states Apex boards run two DIMM slots
  instead of four — while Crosshair X870E Extreme and B550 X EAGLE are
  4×DIMM; A520M H, PRO A620AM-B EVO and PRO H610M-E are 2×DIMM.
- PCIe x16 slots count physical x16-length slots (the catalog
  convention, e.g. Z790 AORUS ELITE AX = 3): Z890 AORUS ELITE DUO X has
  1× Gen5 x16 + 2× Gen4 x4-length = 3, Z790 EAGLE AX 1 + 2 = 3, B550
  GAMING X V2 1 + 1 (x2-wired) = 2, Z890M FORCE DUO X 1 + 1 = 2, STRIX
  X870E-H 1 + 1 = 2, PRIME X870-P WIFI 1 + 3 = 4.
- Chipsets follow the model names on the makers' pages: TUF B650-E is
  B650E (not B650), TUF B850M-E is B850 (not the Intel B760 rival),
  STRIX X870E-H is X870E, STRIX X670E-I and PRIME X670E-PRO are X670E
  (not X670).

### Onboard video, storage kinds, USB facets, memory speeds and SATA totals

Four parser rules, each with crossing-claim guards in
`scripts/check_qa_automation.py`, plus maker-page pins:

- Video annotations: parenthetical resolutions after a connector
  ("1× HDMI 2.1 (4K 60Hz)", "1× VGA (up to 2048x1536/50Hz)") no longer void
  kind/count parsing (alt-mode parentheticals are kept). The MSI B840M-PRO
  detailed list and the plain "HDMI | VGA" facet pair now compare by kind
  and count; a doubled count still conflicts.
- USB facets: ® marks are stripped, a bare "USB x1" makes no speed or
  connector claim, and rear-panel prose segments ("HDMI / USB Type-C",
  "HDMI and USB Type-C.") contribute only their USB segments. A Gen2
  Type-A claim against a USB 2.0/Type-C-only list still conflicts.
- Board storage lists match existentially: most-constrained entries pair
  first (exact matches ahead of loose ones), form-bearing entries prefer
  form matches, and "(3)" slot-count annotations are stripped. Decomposed
  vocabularies ("M.2", "NVMe", "PCI Express 4.0") therefore cover the
  generic "M.2 PCIe", and generation-split rows ("M.2 PCIe 5.0 (3)",
  "M.2 PCIe 4.0 (3)") cover it too. "M.2 SATA" against "M.2 PCIe" still
  conflicts.
- Memory-speed ladders are partial claims: vendor filters sample the
  maker's ladder, so lists sharing a speed — or where one side names only
  a generation ("DDR5") — are compatible. Disjoint numeric ladders stay
  open.

Pins from maker pages, where the kept list itself was incomplete or a
rival carried a generic facet:

- Onboard video: B850I AORUS PRO is HDMI-only (Gigabyte manual, Onboard
  Graphics); Z890 AORUS MASTER carries 2× Thunderbolt 4 video outputs plus
  its front HDMI (Gigabyte onboard-graphics section); Supermicro
  M12SWA-TF video is the board VGA driven by its ASPEED AST2600 BMC
  (Supermicro feature list); both PRIME X870-P variants list 1× HDMI plus
  2× USB4 Type-C display outputs (ASUS Graphics sections).
- Storage kinds: B650 EAGLE AX (3× M.2 PCIe + 4× SATA 6Gb/s) and Maxsun
  Challenger H810ITX WIFI (2× M.2 PCIe 4.0 + 4× SATA 6Gb/s) both publish
  M.2 PCIe and SATA; the kept lists omitted SATA or carried a rear-I/O
  "PCI-E Card" fragment instead.
- Memory speeds: MSI's B550M PRO-VDH ladder ends at 4400 (manual: A-XMP OC
  up to 4400+); the kept sample stopped at 4266, so the pin appends 4400.
- SATA totals: B760M D3HP DDR4 = 4× SATA 6Gb/s (Gigabyte), STRIX X670E-I =
  2 (on the ROG FPS-II card, ASUS), ASRock H81M-VS = 2× SATA3 + 2× SATA2
  (ASRock H81M manuals), AFOX IB75-MA5 = 1× SATA3 + 3× SATA2 (AFOX spec
  table). The dropped rivals counted one speed class as the total.

### CPU clocks/graphics, case side panels, PSU model codes, GPU displays, memory totals, HDD series

Two parser rules and 40 maker-evidence pins:

- `chipset_support` lists compare as partial claims: a derived
  single-chipset answer beside a vendor's full socket list (or the
  reverse) is compatible; disjoint lists stay open.
- Memory model tokens now drop speed-with-unit spellings ("6000MT") and
  the stray "s" token left by "6000MT s" titles once the speed itself is
  verified, so "KLEVV URBANE V 6000MT s 2x16GB CL28" and "URBAN V RGB"
  compare by their name tokens.
- CPU pins from Intel ARK / AMD pages: Ultra 9 285 boost 5.6 vs 285K 5.7
  (the rivals carried each other's values, and the 285K rival carried its
  Turbo Boost Max 3.0 frequency), i5-7600 boost 4.1, i5-7500/7500-tray
  Intel HD Graphics 630 (not UHD), EPYC 4564P Radeon graphics, Ryzen 5
  8400F 6 cores / 12 threads. The 9800X3D tray model drops a boxed
  ordering code rival; the 14600K manual product's part numbers now list
  the retailer code beside Intel's tray ordering code CM8071504821015 and
  sSpec SRN43 (Intel Ordering & Compliance).
- Case side panels: Lancool 206/216/216R, Cougar CFV235 Unity Vision and
  MasterBox TD500 Mesh all publish a tempered-glass side panel; "Mesh"
  in their names describes the front panel, which retailer facets had
  copied into `side_panel`.
- PSU model codes are the makers' own Model fields: FSP spec tables list
  H3-450/550/650 (Hyper 80+ PRO) and HD2-750 (Hydro K PRO); Corsair's
  CP-9020279-EU page is the CX750; the MSI unit carries one native
  16-pin PCIe connector and six 6+2 — the MPG A1000G PCIE5 datasheet
  configuration, not the original A1000G's seven 6+2.
- Every RX 9060 XT card here (ASRock Challenger, Sapphire Pulse/Nitro+/
  Pure, PowerColor Reaper) publishes Maximum 3 Displays.
- Memory totals are the sold kit's module arithmetic (2×16=32, 2×24=48,
  1×16=16); rivals had published the per-module size as the total.
  Dominator kits CMT64GX5M2B6000Z30 and CMT64GX5M4B6400C32 are Dominator
  Platinum RGB (Corsair's CMT line), and TeamGroup's ordering table lists
  TPBD532G5600HC4601 under ELITE PLUS.
- HDD series follow the makers' datasheets for the exact model numbers:
  ST6000VX009 is SkyHawk, ST4000DM004/ST8000DM004 are BarraCuda (their
  "III 256MB" rivals were SATA III + cache fragments), and the Toshiba
  18TB unit is the X300 PRO its model name states.

Deliberately left open: the Crucial Pro kit whose rival title names a
white variant (identity unresolved), the WD Blue storage model, and the
motherboard multi-tone colour namings.

### Lighting presence, fan performance, identity facets, GPU/AIO/memory/storage secondary fields

Five parser rules and 96 maker-evidence pins:

- Motherboard `manufacturer`: a chip-platform facet (AMD/Intel) beside
  the board maker names the same board's two roles. Either side may win
  the merge (the AMD facet often does at specs stage; the published
  brand is resolved downstream), so the rule keys on the pair shape —
  exactly one chip maker plus one other maker, with the final value in
  the pair — not on which side won.
- `cpu_support`: a socket-only claim ("Socket AM5") beside a CPU list
  naming AM5-only generations (Ryzen 8000/9000) is compatible; an
  AM4-era list still conflicts.
- `directx`: "DirectX 12 API" and "12 Ultimate" name the same level.
- `airflow_cfm`: a rival at the exact 1.699 ratio is the same airflow
  stated in m³/h, not CFM. (The Pure Wings 3 case that prompted this was
  already auto-resolved by exact-key manufacturer proof; the rule covers
  the same shape without proof.)
- Lighting: for the makers already scoped for plain-RGB naming, a bare
  "RGB" rival against an "ARGB | LCD" list is the same lighting.

Pins, all from maker pages/datasheets: lighting presence by variant
(FRAME 5000D RS ships non-ARGB RS140 fans — the ARGB loadout is the
separate RS ARGB SKU; 7000X/Nautilus/Freezer 36 A-RGB are ARGB; O11
Vision-M Digital carries the integrated 9.2" LCD; Dark Rock Elite's top
cover LEDs make its listing's "No" the wrong side); fan airflow/noise at
100% PWM (be quiet! Light Wings/LX tables — rivals carried the
high-speed sibling's values; Corsair iCUE AF120 RGB ELITE 65.57 CFM /
34.1 dBA vs the non-RGB AF120 Elite's 59.1 / 31.5; ARCTIC P14 Pro's
25 dB(A) headline); GPU clocks/PSU/memory/chipsets from ASUS techspecs
and AMD/NVIDIA datasheets (Sapphire minimums are 450W; Dual RX 9060 XT
default boost 3230, Prime 9070 XT default game clock 2460; ARKTEK's own
GT740 LP datasheet says DDR3, AMD's FirePro 2270 sheet says DDR3);
motherboard identity facets (MediaTek MT7925 and Radeon Graphics parsed
as models, AMD parsed as manufacturer), form factors, slot lists and
dual-code part-number lists; AIO fan speeds (Corsair QX120 2400 max —
the rival was right; ARCTIC P12 Pro 3000; MasterLiquid 360L floor 650),
Antec Omni 360's 395mm radiator, case front-USB/bay/dimension values
from Cougar/HYTE/Antec/Corsair/be quiet! spec tables (500FX height 463
is the incl.-stands figure); memory rated speeds (4800 rivals are SPD
speeds) and storage identities (WD80EAZZ is the WD Blue 8TB at 5640 RPM;
ST24000NM002H is Exos X24; Samsung 9100 PRO is PCIe 5.0 x4 NVMe).

Deliberately left open: cooler TDP watts (Noctua publishes NSPR, not
TDP — rivals carry the NSPR number as watts), NH-L12Sx77 height
(77mm headline vs 93mm top-mount spec vs catalog convention), the
Coolleo ETian colour, and the previously noted colourway/identity and
multi-tone cases.

### Motherboard colour namings, colourway SKUs, and the last secondary fields

One parser rule and 37 maker-evidence pins, plus three packaging
dismissals (65 → 19 in local replay, zero new pairs):

- Motherboard `color` (rule): maker pages name PCB plus heatsink
  accents ("Black / Silver", "Silver / Black"); retailer filters name
  the dominant PCB colour, and silver-tone heatsinks are sold as
  white. A token subset in either direction, or equality after reading
  silver as white, is one cosmetic naming at two depths — compatible
  at any source depth, motherboard category only. Disjoint colourways
  stay open and were pinned individually instead: Gigabyte B550M K is
  Black (LDLC/Box colour fields; the kept "Brown / Silver" traces to a
  feed's product-colour error) and ASUS TUF GAMING B850M-E WIFI is
  Black (Currys colour field; PCB black, heatsinks black/silver).
- Colourway identity by offer SKU: the grouped offers *are* the other
  colourway, so the published colour follows the SKU — Corsair
  CC-9011233-WW is the white 5000X QL (Corsair's own tech-spec colour
  says Black), Antec CX200MRGBELITEW and the C5 Curve white SKU are
  White, MSI MAG A1000GL PCIE5 white and Cooler Master
  MPW-7001-ACBW-BWO are White, Coolleo ETIANP60TPERFV2-W ends in -W,
  while Corsair CO-9050086-WW / CO-9050087-WW are the AF140 LED Red /
  Blue variants. Intel Arc Pro B50 (33P6PEB0BB) is Black and the Super
  Flower Megacool SF-PF121-BK is Black — its purple is the removable
  anti-vibration pads, not the fan colour.
- Maker-page pins for the remaining singles: MSI PRO B860-P socket
  LGA1851; ASUS ROG STRIX B760-I is the DDR5 board; Gigabyte
  B650 GAMING X AX V2 ships the Intel AX210 with Bluetooth 5.3;
  ARKTEK GT1030 interface is PCIe 3.0 x16 (not the placeholder
  "PCI-E Card"); Gigabyte RTX 5060 EAGLE ICE memory is 8 GB;
  WINDFORCE OC 5090 external power is one 16-pin ("16 Pin x1" ≡
  "1x16-pin"); Prime RX 9070 XT carries both part numbers
  (90YV0L71-M0NA00 and PRIME-RX9070XT-O16G); Kingston
  KF432C16BBK2/64 rated CL16 at DDR4-3200/1.35V per its datasheet
  (the JEDEC SPD row is CL17); Vengeance LPX 3600 CL18 voltage 1.35V;
  Antec HCG750 Gold is fully modular per Antec; Corsair CX650
  (CP-9020328-EU) has 2× PCIe 6+2; Seasonic G12 GM wattage follows the
  SSR-750FM SKU (750W); Intel 750-series capacity follows the
  SSDPEDMW400G4X1 SKU (400 GB); MSI SPATIUM S270 dimensions
  100.2×69.85×7mm with both identifiers; Samsung 990 EVO pcie_gen 5
  per the sibling convention (its interface is M.2 PCIe 5.0 x2);
  Crucial E100 1TB writes 4500 MB/s per the Crucial datasheet;
  Lian Li O11 Dynamic Mini V2 has 2× 3.5" bays, Vision Compact
  expansion slots are officially "6+1", Vision-M is a Mini Tower
  (B&H listing classifies O11VMW as M-ATX Compact Mini-Tower);
  Gigabyte GB-C102GI supports Micro ATX / Mini ITX only per Gigabyte's
  spec page (the kept ATX trace is a facet error, so the published
  list drops ATX); Antec NX200M rear fan is 1 × 120 mm; NZXT F140 is
  140 mm (the rival repeats a title typo); Ivory Hardware cooler
  model is "A4" (sockets are already separate fields).
- Packaging dismissals on explicit titles: A10-9700T (TMS title says
  Tray), Core i7-10700K (TMS title says Box Avengers Edition), and
  Core Ultra 7 265KF (all three offers' titles say Tray).

Deliberately left open (19 = 5 spec + 14 packaging): Corsair 5000T
max GPU length (Corsair's QSG says 400 mm, its tech specs 420 mm —
the maker disagrees with itself), cooler TDP watts and the
NH-L12Sx77 height (55/77/90/93 mm claims per mount type), and the 14
Xeon/EPYC packaging singles whose only offers state no packaging
(both makers list boxed SKUs for these parts, so a default cannot be
proven). The under-50 target is met in local replay; the CI row below
records the served verification.

## Replay evidence

| Build | Observation scope | Open spec comparisons | Open product fields | All open catalog QA |
| --- | --- | ---: | ---: | ---: |
| `94122cb0` | Original Dec 9 build after initial cleanup | 3,250 | 2,637 | 3,311 |
| `ce19aea1` | Same vendor inputs, corrected port parsers and compatible claims | 2,095 | 1,942 | 2,155 |
| `e8fae839` | Exact part-number proof and new partial TMS input | 1,844 | 1,691 | 1,912 |
| `9217a1a7` | Published, including the board-role fixes and both core-gap corrections | 1,777 | 1,626 | 1,843 |
| `abd5ae65` | Published, with Lian Li proof, exact GPU review and the confirmed CPU split | 1,732 | 1,592 | 1,797 |
| `57abcabc` replay | Colour order, side-panel material, series prefixes, estimated height filters and identity merges | 1,622 | 1,489 | 1,687 |
| Final local replay | Identifier-list inclusion and generalized memory-kit model names, plus the identity dismissals above | 1,527 | 1,394 | 1,567 |
| `8dd21137` (CI) | Published `94a34070`: dismissed identity flags no longer veto manufacturer-backed closures | 1,149 | 1,078 | 1,189 |
| `45301aab` (CI) | Published `45d22ca5`: Ethernet/graphics filters, RGB memory names, exact-key clearances, NAND/capacity/brand aliases | 987 | 930 | 1,027 |
| `fc7555f5` (CI) | 38 explicit Box/Tray blocked pairs (grouping correction; count unchanged) | 987 | 930 | 1,027 |
| local replay | Published `77cf8ed4`: partial port lists, memory-model token normalization, reference precedence | 812 | — | 852 |
| local replay | Published `cc164f77`: storage name fragments, CPU listing identifiers, ASUS memory-max overrides | 722 | 695 | 762 |
| local replay | Published `a2112d21`: onboard kind/count agreement, storage subsets, socket expansion, GPU maker roles, derived CPU support | 655 | 630 | 695 |
| local replay | Published `53644ba2`: clearance proof schema-unit fix | 637 | 612 | 677 |
| local replay | Published `cd93873d`: screen panels, PSU model tokens, slot/form-factor subsets, front-USB facets, Bluetooth presence, Gigabyte code abbreviations, storage punctuation, SFF, Corsair RGB name | 553 | 537 | 593 |
| local replay | Published `99a93378`: parsed LAN chips, lighting inclusion, fan-mount partials, colour subsets, form-factor precedence | 460 | 450 | 500 |
| `a4b8134e` (CI) | Bot catalog for `99a93378`, verified on origin and the Cloudflare edge | 460 | 450 | 500 |
| local replay | Published `3108a43f`: storage best-match pairing, audio wording symmetry, memory typo tokens, GPU/CPU model generics, dimension rounding, Ultra Series 2 derive fix | 433 | 425 | 473 |
| `45da1219` (CI) | Bot catalog for `3108a43f`, verified on origin and the Cloudflare edge | 433 | 425 | 473 |
| local replay | ASUS manufacturer onboard-video cache (targeted entries) + brand-first join fix | 427 | 417 | 467 |
| local replay | Published `a1a4d7f4`: storage-list expansion and winner-independent pairing, filter USB-C facets, case-type hyphens, reference clocks, colour facets | 413 | 403 | 453 |
| local replay | Published `014ef9b8`: joined/dual-generation storage rows, curly inch quotes, pre-gate bit-width rule, GPU bus wording, three ASUS 256 GB memory-max overrides | 392 | — | 432 |
| local replay | Storage audit veto scoped to identity uncertainty, reverse calculated volume, reference GPU lengths, USB Gbps-annotation parsing, chipset-corroborated Type-C facets | 382 | 375 | 422 |
| local replay | Bounding-box metric found in projection inputs; Gigabyte plain-RGB naming | 380 | 373 | 420 |
| `dc06bb97` (CI) | Bot catalog for `e642eb35` (batch 13), verified on origin | 378 | 371 | 418 |
| local replay | Nested bounding-box evidence, Prime Z790-P 192 GB pin | 369 | 362 | 409 |
| `ff192aaa` (CI) | Bot catalog for `0e4f92d4` (batch 14), verified on origin | 369 | 362 | 409 |
| local replay | Thirteen memory-max overrides verified on maker pages (MSI/Gigabyte/ASUS) | 356 | — | 396 |
| `4c75ddda` (CI) | Bot catalog for `fe6d63a8` (batch 15), verified on origin | 356 | 349 | 396 |
| `7d020fa9` (CI) | Dec 10 scrape inputs added variant/identity/core-gap cases | 363 | 356 | 415 |
| local replay | DisplayPort-alt-mode USB-C video scope, manufacturer-kept cut-label facets, full alt-mode token parsing, generation lineup prefixes, dual-mode storage subsets | 350 | 347 | 402 |
| `5db65524` (CI) | Bot catalogs for `adbfb933` (batch 16), verified on origin | 350 | 347 | 402 |
| local replay | Ethernet/Wi-Fi maker-page pins (18 boards; dual-LAN values keep both speeds) | 332 | 329 | 384 |
| `290fa532` (CI) | Bot catalog for `a04c3346` (batch 17), verified on origin | 332 | 329 | 384 |
| local replay | PSU efficiency tiers and CPU performance-core base clocks pinned from maker pages (21 products) | 311 | 308 | 363 |
| `354ff861` (CI) | Bot catalog for `c100995b` (batch 18), verified on origin | 311 | 308 | 363 |
| local replay | Case cooler-height clearances pinned from maker pages (24 cases; 4 were counted open, the rest auto-resolved) | 307 | 304 | 359 |
| `12257017` (CI) | Bot catalog for `b53a2bc9` (batch 19), verified on origin | 307 | 304 | 359 |
| local replay | GPU lengths and CPU default TDPs pinned from maker pages (15 products) | 292 | 289 | 344 |
| `d9126272` (CI) | Bot catalog for `bd50cb45` (batch 20), verified on origin | 292 | 289 | 344 |
| local replay | Case types and maximum GPU lengths pinned from maker pages (16 products; 5000T and O11 Vision-M deliberately left open) | 276 | 273 | 328 |
| `858d757a` (CI) | Bot catalog for `d195ac7d` (batch 21), verified on origin | 276 | 273 | 328 |
| local replay | Storage/GPU interfaces and fan speeds pinned from maker pages (18 products; incl. chipset correction surfaced by the interface pin) | 263 | 260 | 315 |
| `f58e3de5` (CI) | Bot catalog for `85df7306` (batch 22), verified on origin | 263 | 260 | 315 |
| local replay | Colours pinned from maker pages (23 products; identity-mismatched colourway products deliberately left open) | 242 | 239 | 294 |
| `2fd48e1b` (CI) | Bot catalog for `1c54678f` (batch 23), verified on origin | 242 | 239 | 294 |
| local replay | Dec-10 identity/variant/core-gap cases: confirmed merges and correct splits dismissed with maker evidence, ATX form-factor pins | 240 | 237 | 280 |
| `81ea4754` (CI) | Bot catalog for `eb1bb426` (batch 24), verified on origin | 240 | 237 | 280 |
| local replay | Packaging weak-basis dismissals on listing evidence (explicit Tray titles, used/pull titles, title-verified retailer T-suffix codes) | 240 | 237 | 257 |
| `1b5c5457` (CI) | Bot catalog for `7ad8d1ec` (batch 25), verified on origin | 240 | 237 | 257 |
| local replay | Motherboard M.2/DIMM/PCIe slot counts and chipsets pinned from maker pages (24 pins, 20 boards) | 217 | 214 | 234 |
| local replay | Onboard-video/storage/USB/memory-speed/SATA parser rules plus maker pins (batch 27; 25 pairs closed, zero new) | 192 | 189 | 209 |
| `6d378499` (CI) | Bot catalog for `fdc901ec` (batch 27), verified on origin | 192 | 189 | 209 |
| local replay | CPU clocks/graphics, chipset-support subset rule, case side panels, PSU model codes, GPU display counts, memory totals/models, HDD series (batch 28; 44 pairs closed, zero new) | 148 | 145 | 165 |
| `4b1e4ed0` (CI) | Bot catalog for `0bf779d1` (batch 28), verified on origin | 148 | 145 | 165 |
| local replay | Lighting presence, fan performance, chip-facet manufacturer, socket-only cpu_support, DirectX levels, airflow units, plus 96 maker pins (batch 29; 100 spec cases closed, zero new pairs) | 48 | 48 | 65 |
| local replay | Motherboard colour subset/white-silver rule, 37 maker/colourway-SKU pins, 3 title-proven packaging dismissals (batch 30; 46 pairs closed, zero new) | 5 | 5 | 19 |
| `0b1cf571` (CI) | Bot catalog for `27c1e591` (batch 30), verified on origin (`open_total` 19 = 5 spec + 14 packaging; under-50 target met) | 5 | 5 | 19 |
| `4ab65695` (CI) | Bot catalog for `533148b4` | 427 | 417 | 467 |
| local replay | Storage-list expansion/best-pairing regardless of winner, filter USB-C facets, case-type hyphens, reference clocks over title clocks, ethernet chip parsing | 413 | 403 | 453 |

The same-input replay retired **1,233** existing comparison pairs and raised
**78** new pairs, a net reduction of **1,155**. Storage descriptions accounted
for 268 retentions as audit evidence; lighting, BIOS and graphics for 255;
part-number and kit detail for 114; computed copies, port filters and volume
for 66. Another 530 pairs stopped being regenerated after parser/selection
changes. A changed pair can leave its product field in review. The second
replay recorded 204 additional retirements under the exact primary-source
rule and included a changed TMS snapshot, so its net reduction cannot all be
attributed to the new rules.

All 5,965 listings, 3,554 products and their assignments matched the baseline
in the same-input replay. It changed 183 connector values (78 case front-panel,
37 GPU DisplayPort, 32 motherboard video, 30 motherboard USB, six GPU HDMI).
Nine GPU DisplayPort totals became unknown because they previously came from
contradictory filters with no corroborating count. The added partial TMS
snapshot changes the later catalog to 6,011 listings and 3,585 products.

Preserve each build's `tmp/qa-replay.json` before rebuilding. Compare product,
field and value pair, keep both sets of raw field evidence, and count new
pairs alongside retired ones. The generated QA summary's
`audit_only_by_reason` counts each distinct audit comparison under its current
rule. `open_total` is the sum of every open catalog QA kind before sampling.
Check replay input hashes before attributing count changes to code. The local
evidence for this pass is in `tmp/qa-evidence-20261209/`, including each
retired comparison and the full remaining evidence.

The build before `9217a1a7` had 3,262 spec comparisons on the same TMS input.
The public catalog retained all 6,011 listings and 3,585 products; the Quadro
Sync listing is the one intended category correction. The final follow-up
preserved every assignment, price, stock fact and observation date on those
same inputs. The retirement receipts show 58 earlier spec comparisons retired
and 13 new value pairs, a net reduction of 45. The exact-SKU 96 GB decision
stayed dismissed on the rebuilt evidence, both Lian Li 167 mm clearance
decisions resolved, and no core gap or pending split candidate remained.
Normalize-and-deploy passed with 57 checks, one ledger warning and no blockers.

The under-50 target is met: the batch-30 replay and the served bot catalog
`0b1cf571` both show 19 open (5 spec comparisons, 14 packaging conflicts),
verified on origin. The remaining packaging conflicts are weak-basis
Xeon/EPYC singles (no packaging stated, Box by default, or title beats
attribute), and retailer C-codes cannot establish what the customer
receives. For example, `1pc:218804` prints 16 GB and 1×64 GB on the same
listing; the two claims require a capacity specification tied to its exact
sold kit.
