# Contributing to Mifrat

Open an [issue](https://github.com/Av1zi/Mifrat/issues) in Hebrew or English.
For a catalog problem, include the public product link, vendor, time, price mode
and what you expected to see. For a proposed change, explain how someone can
verify the result. Check for an existing issue before opening another.

Issues, pull requests and their attachments are public. Keep passwords, keys,
private build links, admin screenshots and operational logs out of them.
For a security concern, use the site's **Contact by email** link to arrange
private disclosure. Leave sensitive details out of the initial message.

## Before editing

Read the [project overview](PROJECT_OVERVIEW.md) and choose the relevant
[component guide](docs/README.md). If using a coding assistant, give it the
[public agent guide](docs/AI_GUIDE.md). Work on a branch and link one focused
pull request to the issue.

Request maintainer review for changes to home-runner code, including its
Python imports, shared scripts and dependencies. The same applies to
workflows, publishing, authentication and database writes. Keep production
operations out of a contribution.

## Verify the change

- **Documentation** — check links, current rules and references to archived evidence.
- **Site** — run the [site checks](site/README.md#checks) from the root.
  For UI changes include the affected [browser checks](site/README.md#local-browser-checks)
  and report languages, screen sizes and price modes tested.
- **Pipeline** — follow [verification](PROJECT_OVERVIEW.md#11-how-to-verify-changes).
  A test crawl needs a permitted source and environment under the
  [scraping rules](README.md#scraping-rules). Use ignored `*_test.jsonl` files.
  Use offline fixtures for paused sources and disclose unverified live behavior.
  Normalize in isolation and run the affected checks, code suite and site checks.

For a regression, add a test that demonstrates the failure. Keep test output
out of `data/raw/`. Snapshot files and images are rebuild inputs. Resolve
generated-data conflicts by rebuilding from merged inputs in isolation.
Never hand-merge generated JSON.

In the pull request, list checks run, remaining risks and how to undo the
change safely. Use synthetic examples or redacted public evidence.
