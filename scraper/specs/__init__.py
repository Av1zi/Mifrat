"""
scraper/specs — the typed, tiered spec system.

    schema.py     canonical field definitions (names, types, units, enums,
                  ranges, aliases, filter/display metadata, labels)
    values.py     typed coercion at the resolver boundary
    canon.py      canonical forms for known-value fields
    text.py       the one place regexes live
    validate.py   per-value validators + cross-field consistency
    merge.py      deterministic tiered merge (what wins, what is logged)
    derive.py     UI facets derived from typed specs (cpu tier/generation)
    legacy.py     transitional `attributes` view derived from `specs`
    build.py      orchestration (listing pass + product pass)
    report.py     coverage/conflict report for a normalize run
    api.py        public surface consumed by matching.py / normalize_and_match.py
    resolvers/    one module per source tier (reference/vendor/title/weak)
    golden/       hand-verified fixtures + check_golden.py

Import from the submodules. This file stays empty of imports on purpose: the
build step reads the mfr / icecat / xref / extract stores, and those import
specs.schema, so importing the build from here makes a circle.

Read specs/README.md for the design rationale and the handoff notes.
"""
