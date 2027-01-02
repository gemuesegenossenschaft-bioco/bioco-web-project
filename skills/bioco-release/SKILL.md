---
name: bioco-release
description: Prepare, apply or recover a Bioco WordPress code release using exact version evidence and explicit production approval. Use for staging promotion, production release packets or code rollback, not publishing CMS content or deploying documentation.
---

# Prepare a Bioco release

Read the checkout's `AGENTS.md`, `CLAUDE.md` release/editorial-ownership sections, current release ADRs and canonical entry-point source. Check active project threads, release owner and holds before writing a shared environment. Establish the accepted baseline from its marker and actual owned-code manifest. A marker alone cannot prove which files remain after a failed apply.

## Prepare the approval packet

Do the available preparation before asking for production approval. Use [current preparation commands](references/preparation.md) to discover the supported interface. Keep private evidence outside committed files and redact public summaries.

The packet contains:

- Environment and action: forward code release or code rollback.
- Full candidate and accepted-baseline SHAs, owned-code manifest digest, and package digest when the implementation supports packages.
- Changes and known risks, linked PR/review evidence, applicable tests for the exact commit, resolved CodeRabbit blockers, and the exact staging receipt and runtime results.
- Release owner, current holds/lease status, dry-run result and evidence locations.
- The baseline of the automatic rollback (`automatic_rollback_to` in the production preview). State that approving the release includes this rollback.
- Recovery target and its verified code-only procedure, including the evidence that later edits and signups survive.

Mark each missing check as missing. Fixture results do not establish live Divi or host behavior. Reuse a test receipt only when the implemented verifier accepts its exact code, dependencies, toolchain and policy inputs; otherwise run the required checks. Once the packet is ready, ask for approval of that environment, version and action.

## Apply the approved action

Production apply and a production rollback started by hand each require explicit user approval for the concrete packet. Approval of a forward release includes the automatic rollback to the baseline shown in the packet, within the same run. It does not approve a later `--rollback`. An approval for another SHA, baseline, environment or action does not transfer. If approval already covers the unchanged packet, continue without asking again.

Immediately before apply, recheck holds, owner, target identity, candidate, accepted baseline and evidence. Acquire the server lease provided by the canonical route. Where the current route has no lease, follow its documented owner coordination and report lock enforcement as unavailable. CI concurrency alone does not cover local writers. A lease grants exclusive execution, not user approval. If another release changed the baseline, prepare a new packet. Use only the inspected canonical entry point. Keep code promotion separate from seed imports, saved-template changes and database recovery.

## Preserve edits through failure

Production restores the previous code itself when a release fails after installation started; the run still ends with an error. Read its last lines: failed step, rollback result, installed code, marker and next step. Report a completed automatic rollback as a failed release with the previous code live. Do not cancel a running production release: GitHub leaves about 10 seconds, which is usually too short for the rollback. Staging has no automatic rollback; `--resume-installed` (ADR 0009) only finishes an interrupted staging release whose complete code is installed.

If the rollback failed, the lease was lost or staging failed, retain logs and inspect the failed step, actual manifest and last successful marker. Report partial code state accurately; do not label a copied candidate as released. Prepare a rollback by hand, with its own approval, from the actual candidate/baseline files through the canonical code-only path. Preserve later registrations, signups and editorial edits. A database backup is recovery evidence, not permission to restore it.

Content/template migrations require their own preview, private before-state, conditional write and restore evidence. Refuse a write or restore when an editor has changed its target since preview. For the continuous-editing pipeline, require proof of an admin save and a visitor signup surviving both release and rollback before claiming that behavior. Direct SQL writes require coverage too; WordPress hooks alone do not establish complete attribution.

## Report the result

Report actual deployed SHA/manifest, verification results and receipt locations, or the failed step and remaining recovery action. Separate deployed, verified and approved states. Preserve the existing guards when a planned capability is absent.
