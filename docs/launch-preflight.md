# Launch preflight owner checklist

Proposed rollout. Verify each item before launch. This checklist does not assert that checks ran or that the site meets a legal standard.

## PR and push checks
- [ ] Keep the empty `pull_request` trigger so every PR, including doc-only changes, starts `site-checks`.
- [ ] Confirm the stable status context is `Mifrat PR checks`. It requires `workflows`, `site` and `specs` to succeed.
- [ ] Leave push path triggers unchanged. Site and data paths remain covered.
- [ ] As the single maintainer with automation, before enforcing open a doc-only PR and confirm `Mifrat PR checks` reports success. Then make it a required status check and verify behavior on a failing dependency. Roll back by removing the requirement while keeping the workflow and push triggers intact.

## Origin, indexing and metadata
- [ ] Current canonical and social metadata use `https://mifrat.avizi.workers.dev`. Hash routes such as `#/p/...` are not sent to servers and generally are not indexed as separate pages.
- [ ] Decide the public domain before promotion. If it changes, update canonical, `og:url`, `og:image`, `twitter:image`, the `robots.txt` sitemap URL and the sitemap generator default or `SITE_ORIGIN` together.
- [ ] Check that generated sitemap, robots and page metadata agree on one origin.

## Product facts and policy pages
- [ ] Check Hebrew and English privacy, cookies and accessibility pages against actual behavior. Make no legal or compliance claims.
- [ ] Verify browser storage keys and clearing. Verify short links use shared D1 storage, anyone with the link can open them, records have no expiry or deletion option, the full link avoids a server record, and rate limiting and operational logs match the text.
- [ ] Verify Cloudflare hosting, Frankfurter USD rates, Proton email, the contact address and external vendor links match deployment.
- [ ] Manually check accessibility features including the skip link, themes, keyboard use and small screens before publishing claims.

## Developer materials
- [ ] Inventory the 40 optional `.agents/skills/*/SKILL.md` files as checked-in developer playbooks. Make no promise that they are enforced or loaded automatically.
- [ ] Treat Design Sync as an independent manual export with no in-repo entrypoint or imports. Do not list it as a CI gate or automated check.
