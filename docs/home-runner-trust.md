# Home runner trust model

Status. Proposal only. A separate owner sign-off is required before any real change. This document authorizes no deployment.

## Trusted boundary

The owner installs a trusted release directory that is immutable and read-only to runtime identities. Code, dependencies and an absolute launcher live there. Updates are reviewed, staged by the owner and activated atomically. The runner never fetches or executes repository content.

A separate snapshot exchange is writable and untrusted. It accepts data only under a strict manifest with fixed schema, size and count limits, relative names and digest checks. A least-privileged publisher identity may write there. An independent validator, using trusted code, checks every manifest before use. The publisher token cannot alter code, releases, service definitions, schedules, credentials, approvals, markers or block state. No runner identity may push to main or deploy.

These controls describe a permissions model. Real enforcement depends on operating system identities and file modes, service-unit isolation, repository branch protection and deployment credentials. The owner must verify each control before rollout. Written policy and configured names are insufficient evidence that a control is active.

## Execution and state

Every entrypoint starts through the absolute launcher. Scheduled jobs and notification dispatch are entrypoints, and imported modules load only from the trusted release. An owner-maintained entrypoint list is exhaustive. The launcher clears inherited environment, fixes working and import roots to the trusted release, enables Python isolated mode and user-site exclusion, and removes the current directory and exchange from imports. Notification templates and imported data are parsed as data.

The documented home-vendor surfaces include TMS, 1PC and KSP collection jobs, scheduled listing and detail timers, recovery one-shot jobs, notification dispatch, shared shell wrappers and the systemd units and dependencies that start them. Inventory must identify every entrypoint, every shared shell wrapper it invokes, each unit and dependency, and all Python modules reachable through direct or transitive imports from trusted code. A module reached only through a wrapper remains in scope.

Nightly markers, approvals and blocked-source stops live in owner-controlled durable state outside the exchange. Trusted code updates them atomically. A source stop stays latched until an explicit human approval. Missing or invalid manifests, launcher mismatch, unknown entrypoints, unavailable state or validator failure cause refusal and no fallback.

## Rollout and rollback

1. Obtain separate owner sign-off for scope, ownership and recovery.
2. Inventory entrypoints and imported modules offline.
3. Install and verify the immutable release and launcher.
4. Run shadow validation with publishing disabled.
5. Enable the data-only publisher and one approved job after sign-off.

Rollback switches the owner-controlled launcher to the prior immutable release and revokes the publisher identity. State, markers, approvals and source stops are retained. Suspicious exchange content is quarantined. Rollback never clears a block automatically.

## Limited fixture rehearsal

The limited fixture rehearsal is the exact command `python -m unittest scripts.test_home_runner_trust`. It exercises only the fixtures in that public test module and a temporary directory. The cases cover owner-approved release changes, rejection of unapproved or unpinned changes, rollback that preserves source stops, acceptance of a valid dated snapshot, rejection of unrelated or executable paths, and rejection of stale digests or oversize data. It performs no deployment and does not touch live state, the live exchange, timers, notifications or the network. A pass would show only that these fixture cases behave as specified. It would not prove that launcher, permission, unit or repository controls work.

## Offline acceptance matrix

| Case | Required result |
| --- | --- |
| Valid manifest with digests | Accepted after independent validation |
| Publisher edits code or release | Denied and audited |
| Traversal, links, duplicates or oversize | Rejected |
| Shadow module in current directory | Ignored |
| Executable notification content | Rejected |
| Runner push to main | Denied |
| Unknown or missing entrypoint | Refused |
| Missing or corrupt state | Destructive work refused, stops retained |
| Data requests stop clearing | Rejected |
| Validator unavailable | No publication |
| Rollback to prior release | Prior code runs, state retained |
