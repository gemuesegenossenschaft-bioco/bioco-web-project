# Stage verified packages under one server lease

For #281 and #227, keep `release-wordpress-staging.sh` as the operator entry point. A Python coordinator consumes the #280 package and owns the fixed staging identity, expected baseline, server lease and final receipt. The existing shell sequence becomes an internal worker so backups, owned-directory rsync, editor routing, web OPcache and runtime gates keep their existing tests.

Three options were considered against the current SSH/rsync host:

| Option | Caller effort | Host requirements and trade-off |
| --- | --- | --- |
| Add independent guards to the existing shell commands | Small initial change | Baseline, package and failure state would be reconstructed by each caller. Holding a live SSH lease across subprocesses is awkward in the host's shell workflow. |
| One coordinator around the tested worker | One command with candidate and accepted baseline | Uses existing SSH, flock, WP-CLI and rsync. The coordinator owns ordering and receipts; the worker installs extracted, verified package bytes. Chosen. |
| Versioned directories with atomic activation | New package installation and activation contract | Requires proof of host symlinks, WordPress loading and web OPcache. Rsync support alone does not establish atomic activation. Deferred. |

Apply holds `/tmp/bioco-wordpress-staging.lock` through baseline recheck, installation, cache reset, runtime/route/security checks and marker publication. The holder runs in one SSH session. Guarded subprocesses inherit a writer descriptor for that session, keeping the lock alive if the coordinator is killed while a worker is still running. A detected lost holder cancels the local transport tree. Marker publication executes through the holder itself. Contending calls fail instead of waiting with stale assumptions.

Both the previous marker and actual owned-file hashes must match the accepted baseline. Recheck after acquiring the lease. Require that baseline to be an ancestor of the candidate and that the candidate matches the checkout's known `origin/wordpress`. Also read the actual remote integration tip before packaging and again under the lease; a cached tracking ref cannot establish freshness. A failed lookup stops the release. Repeating the exact successful request verifies the installed candidate and runtime without reinstalling or rewriting its marker. An unexplained or partial installation stops; the only exception is the explicit resume below.

CI waits for the successful package workflow for its exact push SHA, then passes its run ID to the canonical entry point. `workflow_run` is unsuitable here because WordPress integrates on `wordpress` while the repository default is `main`. `STAGING_ACCEPTED_BASELINE` is a coordinated environment variable, never inferred from whatever marker happens to be installed. Manual dispatch supplies that full SHA and a package run ID. Local callers may omit the run ID to run full #280 validation and build a new package in a private temporary directory. Caller-authored passing receipts are not accepted as reusable test evidence.

Private receipts contain actual installed hashes, package and validation identities, the previous marker, WordPress/Divi/plugin compatibility, gate results and failure state. Apply creates a unique attempt receipt under the private backup directory before installation, then updates it on success or observed failure. An abruptly killed coordinator leaves a running attempt for reconciliation. Failure evidence writes own only that attempt path; they cannot change another attempt or the accepted marker. If the host is unreachable, the last durable attempt remains and the local receipt reports the missing update. CI excludes JSON from public artifacts. Dry run writes only local evidence.

The successful marker is written only after final code and editorial checks. A partial sync leaves the previous marker intact. Smoke origin and resolve settings are bound to the staging profile even when a caller inherited production environment variables. The existing editorial fingerprint remains conservative and retains its known coverage limits from #282; ordinary concurrent editorial changes can still prevent acceptance. No database restoration or automatic rollback is added.

## Resume an interrupted release (#284)

A release that fails after the code sync leaves complete new code under the old marker. `--resume-installed=<full SHA>` names that code and lets the full release of `--commit` run over it. Without the argument nothing changes; the push workflow never sets it. Rolling back to the baseline instead would need a second installation path on staging, while repeating the release reuses every existing step.

The argument is an operator statement, not evidence. All of the following must hold before the package is checked. Marker, manifest and receipt are read again under the lease:

- The marker names the accepted baseline.
- The named commit comes after that baseline and is the candidate or its ancestor. The candidate is the tip of `origin/wordpress`.
- The installed manifest equals that commit exactly.
- A private attempt receipt names this commit, baseline and site, was written by an apply run over this marker and is not successful. A successful receipt for the same pair refuses the resume, because the marker was then changed afterwards.

The receipt must also show that the installation started. A `failed` receipt contains the step and the manifest observed after the failure: the step must be at or after `code-and-runtime` and the manifest must equal the installed one. If that observation failed (`installed_manifest_error`), the step alone counts, because the recorded manifest can be from before or after the installation and the installed code was already matched to the commit. If the final update is missing, for example after a lost connection or a killed coordinator, the receipt stays `running` and holds the manifest from before the installation. It must then differ from the installed code, which shows that the code changed after that attempt took the lease. Such a `running` receipt cannot name the failed step.

Every step runs as usual, including backup, sync and smoke. `previous` in the marker stays the accepted baseline and the marker gains no field, so production reads it as before. The attempt receipt records `resume_installed`. If the resumed run fails, it can be resumed again, naming whatever commit is then completely installed. Partial code still stops and needs a review. Code-only recovery to the baseline stays open in #284.

## Evidence and limits

Executable fake-host tests establish ordering, collision, holder death, stale state, package reuse and failure behavior. They do not establish real WordPress/Divi editability or host acceptance. Shared staging still requires a coordinated owner, exact merged SHA, accepted baseline, current checks and CodeRabbit agreement. Production promotion remains a separate explicitly approved operation.
