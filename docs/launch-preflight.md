# Launch preflight owner checklist

Proposed rollout. Verify each item before launch. This checklist does not assert that checks ran or that the site meets a legal standard.

## PR and push checks
- [ ] Keep the empty `pull_request` trigger so every PR, including docs-only changes, starts `site-checks`.
- [ ] Confirm the stable status context is `Mifrat PR checks`. It requires `workflows`, `site` and `specs` to succeed.
- [ ] Leave push path triggers unchanged. Site and data paths remain covered.
- [ ] Do not require checks on `main` until data-only automation is checked. Direct pushes have no guaranteed PR-only status context.
- [ ] Use a disposable repository and make no live changes. Open a docs-only PR and PRs for a site change, a pipeline change and a workflow change. Confirm each starts checks and reports on the latest commit.
- [ ] Add an intentional failing dependency in the disposable repository. Confirm `Mifrat PR checks` fails. Do not add a blanket bypass.
- [ ] Verify the solo maintainer path. Confirm a maintainer PR reports `Mifrat PR checks` without a second reviewer, and check the direct push path used by data-only automation before requiring checks on `main`.
- [ ] Record the rollback before enforcing. Remove only the requirement and keep the workflow and push triggers intact.

## Origin, indexing and metadata
- [ ] Current canonical and social metadata use `https://mifrat.avizi.workers.dev`. Hash routes such as `#/p/...` are not sent to servers and generally are not indexed as separate pages.
- [ ] Decide the public domain before promotion. If it changes, update canonical, `og:url`, `og:image`, `twitter:image`, the `robots.txt` sitemap URL and the sitemap generator default or `SITE_ORIGIN` together.
- [ ] Check that generated sitemap, robots and page metadata agree on one origin.

## Product facts and policy pages
- [ ] Check Hebrew and English privacy, cookies and accessibility pages against actual behavior. Make no legal or compliance claims.
- [ ] Verify browser storage keys and clearing. Verify short links use shared D1 storage, anyone with the link can open them, records have no expiry or deletion option, the full link avoids a server record, and rate limiting and operational logs match the text.
- [ ] Verify Cloudflare hosting, Frankfurter USD rates, Proton email, the contact address and external vendor links match deployment.
- [ ] Manually check accessibility features including the skip link, themes, keyboard use and small screens before publishing claims.

## Read-only launch tools

- Use `python scripts/launch_baseline.py` for committed data.
- Use a disposable checkout for an offline replay. Follow the replay steps in `PROJECT_OVERVIEW.md` and normalize with the pinned reference index.
- Run `python -m scripts.launch_expiry` with no arguments to report full snapshot status and expiry. Full snapshots expire at 21:00 UTC; this check does not model partial supplements.
- After offline normalization, run `python scripts/clean_qa_dismissals.py --summary` for aggregate preview counts.
- Run `python -m scripts.launch_review` to reconcile raw review queue pair decisions and overlapping QA disposition counts from `tmp/qa-replay.json`.
- Identify distinct pairs by listing ids, never row number.
- Review old QA decisions individually and get owner approval before archive.
- These tools do not change production publication checks.

## Developer materials
- 40 optional checked-in playbooks under `.agents/skills/*/SKILL.md` are reference instructions available to compatible developer tools. Some are actively used. They are not site dependencies.
- The manual `.design-sync` export was retired by `f45ee8c2f` after verifying no calls in tracked builds, workflows, dependencies or guides. Generated output remains ignored.
- Restore from `954be4092` with `git restore --source=954be4092 -- .design-sync` on a clean separate checkout.
