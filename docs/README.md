# Documentation map

Read the smallest guide that covers the task. Current instructions live in the
guides below; dated evidence and old proposals are not instructions to rerun.

## Current guides

| Task | Read |
|---|---|
| Report an issue or submit a pull request | [Contributing](../CONTRIBUTING.md) |
| Scope work for a coding assistant | [Agent guide](../AGENTS.md) |
| Check launch progress or resume a task | [Launch tracker](https://github.com/Av1zi/Mifrat/issues/61) and [local verification](../PROJECT_OVERVIEW.md#11-how-to-verify-changes) |
| Run the launch preflight checklist | [Launch preflight](launch-preflight.md) |
| See what Mifrat is and run it locally | [Root README](../README.md) |
| Check scraping permission, shop status or pipeline commands | [Scraping](scraping.md) |
| Understand the system and its boundaries | [Project overview](../PROJECT_OVERVIEW.md) |
| Use the project's terms | [Glossary](../GLOSSARY.md) |
| Change typed specs, source trust or schema | [Specs](../scraper/specs/README.md) |
| Add a new shop | [Vendor scraper prompt](prompts/add-vendor-scraper.md) |
| Learn from past data mistakes | [QA lessons](qa-lessons.md) |
| Fetch manufacturer specs | [Manufacturer sources](../scraper/mfr/README.md) |
| Use syndicated spec sheets | [Open Icecat](../scraper/icecat/README.md) |
| Extract quoted facts with a model | [Verified extraction](../scraper/extract/README.md) |
| Develop, test or deploy the frontend | [Site](../site/README.md) |
| Set up or diagnose the home machine | [Nano](../nano/NANO_README.md) |
| Review the proposed home runner trust model (proposal only) | [Home runner trust](home-runner-trust.md) |
| Understand snapshot/image storage | [Raw data](../data/raw/RAW_README.md) |
| Configure the console and daily phone report | [Operations](ops-alerts.md) |
| Investigate the paused KSP transport | [KSP stream status](ksp-stream-transport.md) |
| Understand KSP detail ingestion | [KSP detail](ksp-detail-plan.md) |

[AGENTS.md](../AGENTS.md) gives agents their instructions. The owner's gitignored
`decisions.md` holds current binding decisions and open constraints. It and its
private history must remain local-only.

## Plans and evidence

- [Website audit, Dec 13](audits/2026-12-13-website.md) documents 12
  reproducible issues in build planning, prices, search and mobile filters,
  with examples and checks for each fix.
- [QA prevention plan — Dec 5](qa-prevention-plan-2026-12-05.md) turns the
  resolution reports into proposed pipeline changes, regression fixtures and
  release criteria for catalog accuracy. See the
  [first implementation replay](qa-resolution/2026-12-06-prevention-replay.md) and
  [remaining stages and final replay](qa-resolution/2026-12-07-prevention-completion.md).
- [QA plan — Dec 12](qa-prevention-plan-2026-12-12.md): recovered proposal with
  worked examples of wrong specs. Some of it has shipped since; check the code
  before acting on it.
- [Identity design](merge-identity-plan.md): shipped Nov 6 proposal. Later
  packaging, alias and evidence-connectivity refinements supersede parts of it;
  use the current overview and `scraper/identity.py` for present behaviour.
- [Architecture deepening](architecture-deepening-plan.md): proposed work,
  not permission to implement it during another task.
- [QA automation plan — Nov 23](qa-automation-plan-2026-11-23.md): first staged
  implementation and remaining proposals; later rule families and publication
  need their own gates/authorization.
- [Duplicate audit](duplicate-groups-audit.md): completed Nov 7–8 evidence.
- [Nov 10 audit](audits/2026-11-10/README.md) and
  [Nov 12 re-audit](audits/2026-11-12-reaudit/README.md): pinned findings, not
  live counts; the re-audit is explicitly partial.
- [`ops-cleanup/` and `qa-resolution/`](qa-resolution/2026-12-03-root-causes.md):
  dated changes and remaining findings. The Dec 3/4 root-cause note explains why
  the merge report carried thousands of public cases, what the 2-per-category
  public sample means, and what is still genuine.
- For a separately requested session: [audit the full catalog](prompts/data-quality-audit.md),
  [resolve QA cases](prompts/qa-resolution.md), or use the [Haiku pass](prompts/qa-resolution-haiku.md)
  with the owner's Windows helpers and browser.
- [Pre-cleanup documentation](archive/2026-11-22/README.md): preserved long
  references and evidence; load only when historical detail matters.

## Keeping docs small

- Give each rule one authoritative home; link instead of repeating it.
- Keep setup steps and current caveats in active guides. Put dated evidence in
  dated reports, and commit history in git rather than growing status logs.
- Look up script names, thresholds and bindings in code/config unless a guide
  needs the value to explain a safety rule or a runnable procedure.
- Split only for a distinct task. A new file should remove a real reading
  burden, not merely move a wall of text elsewhere.
- After moving content, run `python scripts/check_doc_links.py` and preserve unique evidence.
