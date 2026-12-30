# QA lessons: mistakes we already made

Read this before changing matching, specs or QA rules. Each row is a documented
case, not a new rule; the linked report holds the evidence.

| What went wrong | Lesson |
|---|---|
| Reviewed answers were stored by product id. When a shop joined, left or renamed a listing, the id changed and the case reopened. YahavPC expiring reopened 75 cases in two days ([PR 104](https://github.com/Av1zi/Mifrat/pull/104)). | Tie a decision to its listings, not to a product id. |
| Kit totals and model names were recomputed after a human correction, so the wrong value shipped anyway ([Nov 13](qa-resolution/2026-11-13.md)). | Check the final published value, not that the correction was saved. |
| The product's own computed values came back as if they were a source. They were part of 9,772 of 16,994 conflicts ([Dec 3, cause 3](qa-resolution/2026-12-03-root-causes.md)). | A computed value is not evidence. Copied supplier text counts once. |
| Storing M.2 slots as a list and reading them back as a count turned 3 into 1, causing 510 conflicts on 391 boards ([Dec 3, cause 5](qa-resolution/2026-12-03-root-causes.md)). | Test the round trip for every field that changes shape. |
| HDMI and DisplayPort were filed as storage or bus interfaces ([Nov 30](qa-resolution/2026-11-30.md)). | Check what a label describes before accepting its value. |
| Around 40 graphics cards showed another dimension as their length, such as 132 mm instead of 288 mm ([PR 104](https://github.com/Av1zi/Mifrat/pull/104)). | Only an explicit length label sets length. |
| A plan to delete 194 "ineffective" corrections was tested first: it would have changed 16 products and raised open cases from 26 to 208 ([Dec 12](qa-prevention-plan-2026-12-12.md)). | Replay before removing corrections, even ones that look redundant. |
| The Hebrew for "unknown" (`לא ידוע`) was read as "no" and shown as a colour on 13 memory products ([Dec 12](qa-prevention-plan-2026-12-12.md)). | Match the whole phrase, and reject yes/no values in colour fields. |
| One shared maker page mixed black and white HAF 500 values ([Nov 29](qa-resolution/2026-11-29-followup.md)). | Join by exact part number. A family page proves only what it states for that part. |
| Old CPUs with no packaging stated were assumed to be boxed ([Dec 3, cause 7](qa-resolution/2026-12-03-root-causes.md)). | Missing evidence stays unknown. Do not guess Box or Tray. |
| The public page showed a capped sample, so closing a case only revealed the next one ([Dec 3, cause 1](qa-resolution/2026-12-03-root-causes.md)). | Measure the full queue, never the visible sample. |
| Flags stayed open after the products had already been split ([Dec 3, cause 8](qa-resolution/2026-12-03-root-causes.md)). | Check the current products before acting on an old flag. |

Fix the first wrong step in the pipeline, then add a test for it and for a near
miss that must stay different. Old decisions no longer in the live files are kept in
[qa-resolution/](qa-resolution/), such as the
[recovered dismissals](qa-resolution/2026-12-30-recovered-dismissals.json) and
[recovered Nov 22 cases](qa-resolution/2026-11-22-open-recovered.jsonl). They are
history: do not copy them back into the live files. The full release gate is in the
[prevention plan](qa-prevention-plan-2026-12-05.md#release-gate-for-each-rule-family).
