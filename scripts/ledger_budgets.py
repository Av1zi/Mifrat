# Counts at the 2026-11-11 baseline plus headroom; raise them only with a
# decisions.md line saying why the entries are kept.
BUDGETS = {
    "manual products with no live listing": 6,
    # 2026-11-15: CI counted 15 pairs (5 keys, 10 on ksp:480433, absent from the
    # 11-15 crawl only) and 9 dismissals (pids re-keyed or merged). Both causes
    # are now handled in check_budgets (a key seen in the last 14 days is not
    # gone; a dismissal follows its pid alias), which leaves 2 and 5.
    "blocked pairs naming a gone key": 8,
    "qa_dismissed keys with no case": 10,
    "image blocklist entries matching nothing": 3,
    "cover files no listing uses": 900,
    # 2026-11-12 baseline: 1549 (993 SilverStone, 276 Antec maker pages for
    # products no Israeli vendor lists) and 19.
    "enrichment entries no listing reaches": 1700,
    "detail ledger drift": 40,
}
