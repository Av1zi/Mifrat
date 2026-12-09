# One product per physical SKU — identity design

**Shipped 2026-11-06:** 4,687 → 4,474 products with the same listings. This is
the rationale for the Nov 4 design. For today's behavior read [Normalize and
match](../PROJECT_OVERVIEW.md#6-normalize-and-match), [the identity readers](../scraper/identity.py)
and [the invariants](../scripts/check_identity_merge.py). The [full proposal at its
pinned revision](https://github.com/Av1zi/Mifrat/blob/64b30295f6b321353df6807a212076e6f42e62c6/docs/merge-identity-plan.md)
preserves the original tables, acceptance fixtures and rollback notes.

## 0. Owner decisions (2026-11-04)

- **D1:** Box and Tray are separate products. The `245` search should return
  five rows: 245 Tray, 245K Box/Tray and 245KF Box/Tray.
- **D2:** Apply the identity model across categories in the first pass.
- **D3:** Flag ambiguous *permitted model-code merges* for QA. Fuzzy title
  similarity alone only proposes review; manual groups and blocked pairs prevail.

## 1. Why the old tiers split one SKU

The search returned ten products for three chips. Single-member packaging groups
fell through to part-number tiers, and `model:`, `mpn:` and `sku:` groups could
remain separate even when the listings described the same chip. Free-text model
names also did the reverse: one memory series name covered 14 different kits.
The Nov 4 scan found 706 split groups and up to 909 redundant products. That was
an upper bound: genuine colour, lighting and capacity variants shared model text.

## 2. Target model

One physical SKU = category + canonical model code + physical variant axes.
`identity.py` reads identity; [the schema](../scraper/specs/schema.py) owns field names and types.

### 2.2 CPU identity — the reference implementation

Compare family, numeric core and **full suffix** after case folding. `245`,
`245K` and `245KF` cannot share a product. Socket and stated series can
distinguish variants without truncating the code.

### 2.3 Variant axes per category

Known contradictory axes separate products. A missing axis is compatible but
does not prove identity. Examples: CPU packaging, RAM kit count/timings,
case panel/colour, fan count, storage capacity and PSU wattage. GPU colour was
added to the proposed axis table. The category readers own the current lists.

### 2.4 Part-number classes

A shared manufacturer number is strong evidence; different manufacturer
numbers distinguish variants with the same model code. A retailer SKU
such as a TMS C-code is not a maker number. Weaker joins need independent
identity evidence and remain visible for review.

## 3. Grouping and continuity

The identity tier groups unassigned listings by category/code, partitions by
axes and part-number evidence, honors vetoes and gives even a singleton subgroup
a stable id. Reconciliation can join a compatible part-number group to its
model group. Names come from the identity and validated specs. After a split,
the remaining members must still have evidence connecting them.

### 3.3 Packaging-conflict detection

KSP 340400 (Box) and 340404 (Tray) illustrated the design's mistake: equal
prices and similar tags were proposed as evidence for moving one listing.
**Superseded:** keep each listing with its own packaging evidence and flag
the conflict. Equal prices and copied retailer codes cannot move it.

### 3.5 QA page — new case kinds

| Kind | Why it was reported |
|---|---|
| `identity_merge` | Model-code merge without a shared maker number. |
| `packaging_conflict` | One vendor has conflicting Box/Tray labels. |
| `variant_conflict` | Different maker numbers or variant evidence kept listings apart. |
| `split_candidate` | Model and part-number groups could not safely reconcile. |

### 3.6 Id churn — history, saved builds, bookmarks

`pid_aliases` shipped in `data/site/meta.json`. Old product bookmarks and product
ids embedded in shared builds must reach live successors; price history must
follow absorbed ids. The short build id in D1 is a different identifier.

## 4. Original acceptance and later refinements

**P0** measured per-category deltas and tested: no mixed model codes (I1), no
unflagged duplicate identities (I2), no mixed CPU suffixes (I3). **P1–P6**
introduced readers, reconciliation, CPU/other axes, names and QA/alias consumers.
**P7** reviewed golden anchors and population changes; **P8** verified the five
`245` rows and working site. Smaller product counts alone never proved a merge.

For later R1–R7 causes and examples, see the [Nov 7–8 duplicate audit](duplicate-groups-audit.md).
Use the [delta reporter](../scripts/report_identity_delta.py), current identity
checks and [connectivity fixtures](../scripts/check_identity_connectivity.py)
when evaluating a new change; the original three invariants were the starting set.
