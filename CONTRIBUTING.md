# Contributing to Mifrat

Open an [issue](https://github.com/Av1zi/Mifrat/issues) in Hebrew or English
for ordinary bugs or suggestions.
For a catalog problem, include the public product link, vendor, time, price mode
and what you expected to see. For a proposed change, explain how someone can
verify the result. Check for an existing issue before opening another.

Issues, pull requests and their attachments are public. Keep passwords, keys,
private build links, admin screenshots and operational logs out of them.
For a security concern, follow the [private reporting instructions](SECURITY.md).

## Mark AI work with 🤖

If AI found the problem or wrote any part of the report or fix, start the issue
or pull request title with 🤖, for example `🤖 [Bug] Wrong price on a CPU` or
`🤖 Fix the price filter`. AI work is welcome. Check it yourself before you
submit it.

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

## Changes that need the owner's review

A pull request from anyone but the owner that touches code, workflows,
dependencies or catalog data gets a red **Owner review** status. This includes
everything the home runner executes. It clears within about an hour after the
owner approves the latest commit. New commits need a new approval. Automated
pushes may only write generated data; anything else opens a security issue.
The rules are in [`scripts/owner_review.py`](scripts/owner_review.py).
