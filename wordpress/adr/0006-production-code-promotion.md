# Production WordPress code promotion

The public site already serves WordPress. This route promotes owned code after a reviewed staging release. It never repeats traffic cutover, rewrites Apache routing, imports seeds, sends forms, or restores a database.

## Designs considered

1. Add a URL argument to `release-wordpress-staging.sh`. This reuses every step but lets a staging command point at production. A mistaken or hostile URL would cross the environment boundary.
2. Copy the staging script into a production script. Fixed identities are clear, but the two preflight, sync, cache, and smoke implementations would drift.
3. Use a fixed production entry point and reuse the existing package verification, owned-code sync, web-cache reset, and route smoke commands. The wrapper adds promotion evidence, separate credentials, byte-level manifests, and a remote lease. This is the chosen design. The staging entry point remains unchanged.

## Shared release module (#342)

Both entry points use one implementation for the SSH connection, identity, marker, installed manifest and editorial fingerprint (`wordpress_installation.py`), source identity (`wordpress_release.py`) and the server lease (`wordpress_staging_lease.py`). Each entry point still fixes its own site and names its own credential variables. `Installation` has no default credential set, so a missing production variable stops the command and never selects another target.

Production therefore follows two staging rules. A symlink in installed owned code stops the command, also for rollback. While the lease is held, every remote call and local step is cancelled as soon as the lease is lost, and the marker is written through the locked session itself (see ADR 0009).

Manifests come from Git objects. The production manifest leaves out the names that `deploy-wp-code.sh` never copies (such as `*.log` and `.env`), so an accepted baseline that contains them stays available for rollback. An owned `.gitignore` is refused, because rsync would apply its rules during the sync. New candidates must still pass the stricter staging package rules.

## Tested package (#343)

Promotion installs the CI package that staging accepted, never the checkout. `--package-run-id` names the package run. Preview and apply download the artifact and check it with the same `verify-ci` code as staging ([ADR 0007](0007-verified-release-packages.md)), then compare its SHA-256 with `package_sha256` in the staging marker. A missing, expired or altered artifact, a different checksum or a staging marker without a checksum stops the command before the production lease and any write. There is no fallback.

The package receipt already proves the preflight for this commit, so promotion does not repeat it. That receipt says nothing about the machine that runs the release. Staging and production, including rollback, therefore first check that every local program of the later steps exists, such as PHP, curl and rsync, and stop before any remote call if one is missing. The checkout must still be the clean candidate, because its scripts run the release. Index flags that hide local changes are refused.

Staging and production unpack the package with the same function, which gives the files the time of the release. The archive itself records 1970 for every file. With that date the asset versions built from `filemtime()` would never change, and PHP OPcache would not cache the files while `opcache.validate_timestamps=1`. In return, every release gives unchanged assets a new version too, so browsers download them again.

A staging release without `--package-run-id` builds its own package. Production accepts it only if the CI package has the same checksum. Artifacts expire after 30 days.

## Operator contract

`release-wordpress-production.py` accepts full `--commit` and `--expected-baseline` SHAs, `--review-evidence=/private/path.json`, `--package-run-id` for a promotion, and optional `--apply`. It checks out the candidate at `HEAD` and the known `origin/wordpress` tip. Its production URL is fixed to `https://bioco.ch`; staging is fixed to `https://staging.bioco.ch`. The production and staging SSH settings are separate (`BIOCO_PROD_{HOST,USER,CONTENT,SSH_PORT}` and `BIOCO_STAGE_{HOST,USER,CONTENT,SSH_PORT}`). Apply additionally requires `BIOCO_PROD_BACKUP_DIR` outside the WordPress directory.

The private evidence JSON binds `commit`, `accepted_baseline`, merged `review_pr`, a specific `review_url` for a CodeRabbit comment or review, `coderabbit_agreed: true`, and `blocking_findings: []`. The command verifies the merged PR SHA, the successful required PR jobs (three, plus `WordPress documentation` if the commit contains `bioco-docs`) and the linked CodeRabbit author through GitHub. The `coderabbit_agreed` and empty-blocker statements are the release owner's review of that linked text; the bot's generic success status alone is insufficient. An initial unmarked production installation requires `--bootstrap-baseline` plus `bootstrap_baseline: true` in the evidence. Its code must still exactly match the expected baseline.

Dry run reads both WordPress identities and markers, verifies the package against the staging marker, compares staging code with the candidate and production code with the accepted baseline, and prints the changed owned paths and manifest digests. It does not write remotely. Apply holds a server `flock` lease across the final baseline check, editorial fingerprint, private DB backup, owned-code sync, web-cache reset, runtime verification, 22-route smoke/editor-asset gate, final fingerprint and code checks, and release marker write. The marker records SHA, baseline, staging SHA, UTC time of the release (`timestamp`), package checksum (`package_sha256`), validation identity (`validation_identity`), manifest, backup path, review evidence digest and verification result. Failure leaves no successful new marker. The operator must inspect the failed step and use the explicit rollback path if code was partly synced.

`--rollback` previews restoration of the accepted baseline's owned code. With `--apply`, it holds the same lease, accepts only files from the candidate/baseline manifests, extracts the baseline Git tree to a temporary local directory, syncs only owned code, removes a plugin that the baseline does not have yet ([ADR 0011](0011-internal-documentation.md)), resets cache, verifies runtime/routes and unchanged editorial fingerprint, then writes a rollback marker. The code comes from Git, so rollback takes no `--package-run-id`, works after the artifact expired, and its marker has a `timestamp` but no package fields. It still runs the release preflight of the checkout first. Markers from before #343 lack the new fields and remain valid as baseline and for rollback. Rollback does not import a database. No production routing or seed import command runs in either direction.

The workflow dispatch on `wordpress` uses the `production` environment and separate SSH secrets. Its inputs include the accepted baseline, the package run ID and review evidence, with an explicit `apply` switch. The server lease coordinates that workflow with local invocations of this entry point. Other direct SSH writers must still honor the separate shared-writer policy in #227.

## Remaining acceptance work

Fake SSH tests establish command order, conflict refusal, lock lifetime and code-only rollback. They cannot prove the current host paths, licensed Divi behavior, live redirects or mail safety. The release owner must first verify the dry run against the actual accepted production marker/code and exact staging receipt, inspect the CodeRabbit link and current test result, and test rollback on an isolated WordPress setup. #228 remains open until production and rollback receipts, editorial comparisons, canonical redirects, editor assets, and security probes are recorded for the merged candidate. The root release hold and single-writer coordination still apply.
