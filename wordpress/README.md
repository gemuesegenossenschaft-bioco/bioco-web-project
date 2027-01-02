# bioco WordPress — `wordpress` branch → staging.bioco.ch → bioco.ch

> **Inbetriebnahme:** Schritt-für-Schritt-Anleitung für staging.bioco.ch inkl. Divi-Lizenz und manuellem Inhalts-Import: [`RUNBOOK-STAGING-DIVI.md`](RUNBOOK-STAGING-DIVI.md). Architektur-Umbau (Theme austauschbar): [`PORTING-THEME-SWAP.md`](PORTING-THEME-SWAP.md) + [`HARDCASES.md`](HARDCASES.md) (#101).


Self-hosted WordPress site for bioco.ch: theme-agnostic mu-plugins for blocks/ACF/
content/forms + a **Divi 5** presentation theme + **theme.json**-derived design tokens. Lives on the
`wordpress` branch and deploys to **staging.bioco.ch**, then to production. Background: epic **#73**
and **#101** (theme-agnostic restructure — see `PORTING-THEME-SWAP.md` /
`HARDCASES.md`).

> WordPress has served production since 9 October 2026 and is the only system in this repository. The [root README](../README.md#früheres-system) names the last shared state of `main` and `wordpress` with the former system.

## Layout
```
wordpress/
├── PORTING-THEME-SWAP.md        # #101: theme -> plugin porting pattern catalogue
├── HARDCASES.md                 # #101: non-mechanical porting cases
├── composer.json                # WP core + plugins via Composer (core & plugins gitignored)
├── config/                      # Bedrock config (secrets via .env, server/CI only)
├── web/                         # docroot (point the vhost here)
│   ├── wp/                      # WP core (Composer-managed, gitignored)
│   └── app/                     # wp-content: themes + mu-plugins in git; plugins/uploads gitignored
│       ├── mu-plugins/
│       │   ├── bioco-core/      # theme-agnostic blocks + ACF + shared helpers + block CSS (#101)
│       │   ├── bioco-content/   # CPTs (event, bioco_group)
│       │   ├── bioco-forms/     # form REST handlers, Turnstile, DOI, mail
│       │   ├── bioco-docs/      # internal documentation at /dokumentation/, login required (ADR 0011)
│       │   └── bioco-import/    # JSON seeds -> section plan -> native Divi blocks
│       └── themes/
│           ├── bioco/           # fallback/reference block theme (theme.json token source only)
│           ├── bioco-divi/      # active theme: thin Divi 5 child (presentation only)
│           └── Divi/            # gitignored — licensed, installed via wp-admin, see bioco-divi/README.md
└── .env.example                 # copy to .env on the server; never commit real .env
```

## Theme architecture (#101)

Blocks, ACF field groups, shared render helpers, and block CSS are **theme-agnostic** — they live in
the `bioco-core` mu-plugin and work under any active theme. The active presentation theme is
`bioco-divi` (Divi 5, licensed separately — see `web/app/themes/bioco-divi/README.md` for the manual
install steps). The original `bioco` block theme is kept as a fallback/reference (see its own
`README.md`) and remains fully functional on its own if Divi is ever deactivated. See
`PORTING-THEME-SWAP.md` for the porting patterns and `HARDCASES.md` for the non-mechanical cases
(most notably: design tokens are duplicated as static CSS in `bioco-core/assets/bioco-tokens.css`
since Divi has no `theme.json` to generate them).

## Content import

`content-seed/*.json` and `content-seed/block-content/defaults.json` are the editorial source.
`bioco-import` resolves them into a section plan and composes native Divi blocks. The verifier
compares that same composed tree with stored page content. The retired ACF block serializer and
ACF JSON default fallback are not part of the import path.

The README files in both `content-seed` trees contain historical notes about the former system.
Their references to `cms/migrations/`, `frontend/tests/`, `site/templates/component-registry.json`
and the ProcessWire image field no longer apply; the schema and content rules still do.

## Local dev
```bash
cd wordpress
composer install
cp .env.example .env   # fill DB + salts (https://roots.io/salts.html)
# DDEV (recommended): ddev config --docroot=web --project-type=wordpress && ddev start
```

## Deploy to staging
How code moves from staging to production (German): [`docs/release-ablauf.md`](docs/release-ablauf.md).

The single entry point is `scripts/release-wordpress-staging.sh`; follow
`RUNBOOK-SOFTACULOUS.md`. Local runs and `.github/workflows/deploy-wordpress-staging.yml` invoke the
same implementation. Dry-run is the default; `--apply` performs database backup, owned-code sync,
atomic editor asset guard installation, cache flush, the `wp bioco verify --runtime` gate,
the 22-route render and editor-asset smoke gates, and a release
marker. Pass `--commit=<full-sha> --expected-baseline=<accepted-staging-sha>` from a clean
checkout at the known `origin/wordpress` tip. Both the existing marker and installed code must
match that baseline. A server lease serializes local and CI writers through verification.
The internal `stage-wordpress-code.sh` worker and `deploy-wp-code.sh` are not staging entry points.
WordPress core, uploads, regular plugins, Divi, and admin accounts remain server-owned.

`--package-run-id=<successful-run-id>` downloads and verifies the exact CI package from #280.
Omit it locally to run full validation and build a fresh private package. Dry run creates only
local evidence. CI requires the staging environment variable `STAGING_ACCEPTED_BASELINE`, or
the explicit baseline input on manual dispatch, and waits for the package for its exact SHA.
Private logs and JSON receipts are retained under `output/releases/`. Apply also retains unique
attempt receipts under the private server backup directory, including partial-install evidence.
CI excludes JSON from public artifacts. Failed installations retain the previous success marker and require reviewed
recovery; `--resume-installed=<full-sha>` finishes one whose code is completely installed. See [ADR 0009](adr/0009-staging-package-lease.md).

### Re-baseline the release marker after a history rewrite

`git filter-repo` gives every commit a new ID, so the `bioco_release_marker` option on staging and
production names commits that no longer exist and the next release refuses to start.
`scripts/rebaseline-release-marker.py` (#322) maps the commit IDs in one marker and changes nothing
else. The `backup` and `receipt` paths keep the old ID because the files on the server keep their names.

```bash
# BIOCO_WP_HOST, BIOCO_WP_USER, BIOCO_WP_CONTENT and BIOCO_WP_SSH_PORT as for a staging release
python3 wordpress/scripts/rebaseline-release-marker.py --site=staging \
  --commit-map=/private/commit-map --old-repository=/private/before-rewrite.git
```

Run it from a checkout of the rewritten history. The default is a dry run; `--apply` writes. Each site
needs its own approval. For `--site=production`, point the same `BIOCO_WP_*` variables at production and
set `BIOCO_RELEASE_BACKUP_DIR` to a private directory outside WordPress. The site URL is fixed per
`--site`, and the remote `siteurl` and `home` must match it.

- **Same files:** installed code must match the new commit. Every old commit is compared with its new
  commit in all owned paths, including file modes. This needs the old objects: `--old-repository` is a
  private clone made before the rewrite. Without them the command stops.
- **Removed documents:** the only accepted difference is a document listed in `PURGED_DOCUMENTS`
  (`scripts/wordpress_containment.py`) that the old commit shipped with exactly those bytes and that is
  now gone from both the new commit and the server. Each case is logged as `exception=purged-document`.
- **Commit fields:** only the fields the release commands write are mapped. If another field holds an ID
  from the commit map, the command stops until someone reviews that field.
- **Backup:** the prior marker goes to `<backup directory>/markers/` with mode 600. The server resolves
  symlinks first. Existing directories must be owned by the SSH user with mode 700 and lie outside every
  WordPress installation. Logs and receipts contain the changed IDs, not the marker or the backup path.
  A failed remote step reports only its name and exit status.
- **Writing:** apply holds the site's release lock. One SQL statement compares the exact stored value and
  writes. If the connection drops, the stored marker decides whether the write succeeded.
- **Repeat:** a marker that already has the new IDs is reported as `rebaseline-already-done`.
- **Private files:** keep the commit map and the old clone outside the repository. Git ignores
  `commit-map*`. Logs and receipts go to `output/releases/`.

For staging, the manual workflow `.github/workflows/rebaseline-wordpress-marker.yml` (#326) runs the same
command with the `staging` environment secrets. It shares the concurrency group of the staging release.

Pause staging releases, including merges to `wordpress`, until the marker is re-based. The two never run
at the same time, but GitHub keeps only one waiting run per group: a waiting release and a waiting
re-baseline can still replace each other.

1. Look up the marker commits in the private commit map. The last two staging releases are usually
   `commit` and `previous`: `grep -E '^(<commit>|<previous>) ' /private/commit-map`.
2. Dispatch a dry run from the rewritten `wordpress` branch. Enter only those pairs, without the header;
   accepted IDs appear in the public run log, so never paste the complete map. Rejected input is not
   printed. If the marker names another commit, the run stops and reports which one to add.

   ```bash
   gh workflow run rebaseline-wordpress-marker.yml --ref wordpress \
     -f site=staging -f commit_map='<old> <new> <old> <new>'
   ```
3. Review the log, then repeat the same dispatch with `-f apply=true`.

The workflow fetches each old commit from GitHub by its ID into a temporary repository. If GitHub no
longer serves one, the run stops before it connects to the server. Then run the command locally with the
private clone. The workflow file must also exist on the default branch `main`; otherwise GitHub does
not offer manual dispatch.

A normal release is **code-only**: it never writes content. Editorial pages, events, groups and Divi
builder metadata survive exactly as the editors left them. `wp bioco verify --runtime` is the release
gate for that contract: it accepts editorially changed pages and checks instead that every required
page exists, is non-empty, carries valid Divi block markup and renders visible content in total
(decorative divider/spacer sections may stay individually empty) — see
[ADR 0001](adr/0001-wordpress-release-code-only-vs-seed-import.md).

Importing content is a separate, explicit operation: `wp bioco import` (dry-run preview by default,
`--apply` to write, `--apply --force` to deliberately overwrite existing content after a checked
backup). Its seed-parity check `wp bioco verify` remains the acceptance gate for the first import;
section 6 of `RUNBOOK-SOFTACULOUS.md` documents it.

Saved event details use native Heading, Text, Image and Button modules with event
record bindings. Activate them separately, after native save/reopen verification
on unpublished copies in staging and production:

```bash
wp bioco editable-events
wp --user=<authorized-editor> bioco editable-events --apply \
  --expect=<fingerprint-from-preview> \
  --backup=/home/bioco/backups/event-templates/before-assignment.json
```

The backup directory must already exist with mode 700. The command creates a
private receipt, adds an All Events assignment and preserves event records and
the global header/footer. The event assignment references the default template's
saved header/footer IDs and enabled settings, so their native edits reach event
pages too. It refuses existing custom assignments and concurrent
template edits. Repeating a preview after activation reports `already_applied`;
an apply with that current fingerprint preserves later edits to the saved body.
Restore with `wp --user=<authorized-editor> bioco editable-events
--restore=<receipt-path>`. Restoration removes only the added assignment if its
captured state is unchanged. Both saved layouts remain available for recovery.
An interrupted apply keeps its private receipt and any created, unassigned
layout IDs for inspection. Event feeds/cards are a separate #202 slice.

For older saved event bodies, `bioco-import/includes/article-back-button-adoption.php`
provides a preview-only back-button converter. It is not registered as a CLI command
and performs no writes. Require it explicitly, capture one selected `et_body_layout`
row with `ID`, `post_type`, `post_status`, `post_title`, `post_content` and
`post_modified_gmt`, then call `bioco_import_back_button_plan($record, home_url('/'))`.
Only a back button in a column with both event title and description bindings is
eligible. Saved presets, style IDs, custom CSS, button decoration, additional HTML
attributes and module design settings make the converter preserve that button.
For eligible buttons, saved attributes win over added native secondary-button
defaults, including the existing label, destination, IDs and responsive settings.

`bioco_import_back_button_sql($plan, $plan['fingerprint'])` returns conditional
content-only SQL. The third argument `true` generates restoration SQL. The guards
compare every captured column byte for byte; a concurrent edit must affect zero
rows. Save the complete plan privately before any separately coordinated execution.
An apply and its immediate repetition must affect one and zero rows, respectively.
Restore only against the unchanged converted row and verify the original content
bytes. This path leaves timestamps, post metadata, assignments and presets intact.
The release owner must refresh WordPress/Divi caches after an applied change and
verify native save/reopen on an unpublished, unassigned copy before adopting a
saved body. Local PHP/SQLite tests do not establish hosted MySQL or editor proof.

GitHub Actions requires `STAGING_SSH_HOST`, `STAGING_SSH_USER`, `STAGING_SSH_KEY`,
`STAGING_SSH_KNOWN_HOSTS` (pinned host-key line), and `STAGING_WP_CONTENT` (the absolute
Softaculous `wp-content` path). `STAGING_SSH_PORT` is optional.
Missing configuration fails the release; it never silently skips a step.

## Design tokens
`web/app/themes/bioco/theme.json` holds the site values taken over for pixel parity at the migration (epic #72) and remains the canonical source of these values. Two value decisions are deliberately **deferred to design sign-off** (they change pixels): brand green (live `#2e7d32` vs logo `#39A933`) and the radius scale (`12/18/24` vs `6/12/18`). The real font is **DM Sans** (self-hosted `assets/fonts/dmsans-variable.woff2`), not Inter.

`web/app/mu-plugins/bioco-core/assets/bioco-tokens.css` duplicates these same values as static
`--wp--*` CSS custom properties (#101, `HARDCASES.md` Hard Case 1) — required because Divi has no
`theme.json` to generate them the way the block theme does. If a token value ever changes, update
both files.
