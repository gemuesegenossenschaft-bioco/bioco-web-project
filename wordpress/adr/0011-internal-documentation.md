# ADR 0011: Internal documentation inside WordPress

Status: accepted for #355 and #356 (parent #354). Import (#357) and the separate host (#358)
follow.

## Decisions

- **Own mu-plugin `bioco-docs`.** Reading view, rights and history have no dependency on
  `bioco-core`, the theme or Divi.
- **Published pages are stored with status `private`.** WordPress and other plugins then
  exclude them from search, feeds, sitemaps, oEmbed and REST by themselves. This also holds
  after a rollback, when the plugin is gone but its pages remain. An explicit REST guard
  answers anonymous requests with 401, the same for existing and missing pages.
- **Rights are granted per request.** `user_has_cap` adds the capabilities of this post type
  to every account. No role in the database changes. Only accounts with `manage_options`
  delete permanently. HTML from accounts without `unfiltered_html` is sanitised on save,
  and only listed core blocks are rendered.
- **Nothing executes the text outside that list.** REST answers contain the raw text only,
  never `content.rendered`. Without that field WordPress does not run `the_content` for them.
  For all other code that renders the current page, such as an SEO plugin, other blocks,
  shortcodes and embeds give nothing. Excerpts are plain text, whichever post is current, and
  the embed cache of WordPress skips the documentation. Posts and pages render as before.
- **History is complete.** Section, order and archive date are revisioned metadata. Each
  version also stores the display name and the status, so the name survives a deleted
  account, and trash and restore are visible. Single versions cannot be deleted. Restoring
  always adds one version and never changes an older one.
- **The comparison uses what is stored.** WordPress collapses whitespace when it looks for a
  change and when it shows one. For this type a changed indentation makes a version and is
  visible in the comparison. Only CRLF and LF count as equal. Automatic saves of an own draft
  go into the page without a version, so the next update first saves that text as one.
- **The stored data protects itself.** WordPress deletes on its own in three cases, and after
  a rollback no hook of this plugin would stop it:
  - Trash older than `EMPTY_TRASH_DAYS`, selected by `_wp_trash_meta_time`. Trashed pages do
    not have this value. The previous status stays, so restoring works.
  - Automatic drafts after seven days. A page with text is stored as `draft` instead.
  - Revisions of a deleted account, selected by `post_author`. Versions have author 0 and
    keep the account number in `_bioco_doc_version_user`. Autosaves keep their author.
- **The reading view answers in `do_parse_request`.** It needs no rewrite rules and runs
  before the main query. Page titles, canonical and slug-guess redirects never see a page.
- **Two seams for #358.** `bioco_docs_url()` builds every address (filter
  `bioco_docs_base_url`), `bioco_docs_can_read()` decides about access.

## Files (#356)

- **Files lie in the home directory of the hosting account,** in `bioco-docs-files-<id>`. No web
  server publishes that directory itself. A place beside the web root is not safe: it can belong
  to the web root of another site. The home comes from the system account that runs PHP and must
  contain the site, both as addressed and after resolving links.
- **No certain place means no upload.** If the home is unknown or published, or a directory on
  the way looks like a website, upload and delivery stop with a message and
  `wp bioco verify --runtime` fails. `BIOCO_DOCS_FILES_DIR` in `wp-config.php` selects another
  place in the home and passes the same checks.
- **Each installation has its own directory.** The id comes from the real path and the site
  address, and a file `.owner` in the directory holds it. A copied installation or database
  shows pages without pictures and cannot read or delete the files of its source.
- **Why not `uploads` with a deny rule.** That protection depends on `.htaccess`, which we
  cannot test on the LiteSpeed host. Image converters also write public copies of what lies in
  `uploads` (ADR 0005). Random directory names, permissions 0700/0600 and a deny rule in the
  storage are additional layers.
- **A file is a private post of type `bioco_doc_file`, not an attachment.** Media library, REST,
  sitemaps and converters therefore do not know it. Its smaller sizes lie beside the original.
  The filter that converters use for new sizes is off for the rest of that request.
- **One address, one check.** `/dokumentation/datei/<number>/` and `/<size>/` behind it pass
  `bioco_docs_can_read()` like every page. The address has no file extension, so rules for
  pictures in a web server or cache do not match. Answers are `private, no-store`.
- **Nobody gets `upload_files`.** In the editor of the documentation a small script leads the
  media requests to `bioco-docs/v1/files`. The button for the media library is gone there for
  every account, because its files are public.
- **Allowed are JPG, PNG, GIF, WebP and PDF.** The content decides and must match the extension.
  The server reads every picture completely and refuses what it cannot read. A PDF needs a
  valid header, cross-reference table, root and end. That proves its structure, not that it is
  harmless. Files are therefore sent with a sandbox policy: scripts in them have no access to
  WordPress.
- **Limits:** 10 MB and 40 megapixels per picture, 25 MB per PDF, 2 GB in total, 60 uploads per
  account and hour. One upload runs at a time, and a lost database connection ends it.
  The filter `bioco_docs_file_limits` changes the limits.
- **Files stay.** Removing a picture from a page or deleting a page keeps the file, because
  older versions and other pages may show it. Administrators delete under «Dokumentation >
  Dateien», which names the pages that use a file. Older versions then lose it too. If a file
  cannot be removed from disk, its record stays and the deletion can be repeated.
- **Seams.** `bioco_docs_store_file()` adds a file (#357) and returns the same number when called
  twice. `bioco_docs_file_url()` builds every address. Pages and versions store file addresses
  without a host, as `/dokumentation/datei/<number>/`. The reading view turns them into the
  current address, so pages survive a new host (#358), its removal and a move of the website.
  Addresses on foreign hosts stay as they are.

## Release

`bioco-docs` is an owned directory in package, sync, verification and OPcache reset. Commits
from before #355 lack it: `may_be_absent()` accepts that only while the loader of that commit
does not name the plugin. A rollback to such a commit removes the directory, because the
older deploy tool does not know it. It first refuses symlinks, special files and unreviewed files there. Pages, trash and versions stay in the database, and
pages stay private.

**If a rollback by hand refuses,** the marker still names the candidate. The output tells how far it got:

- Without the line `step=rollback-code-sync`, the check of the installed files refused. This
  attempt has changed nothing.
- With that line, the sync of the older code has started. The line appears before the sync and
  does not prove that it finished. The sync is complete if `Rollback refuses to remove` or a
  later `step=` line follows, because both come only after the deploy tool has succeeded.
  Without them, treat the installed code as mixed.
- After `Rollback refuses to remove`, the older code is installed, but the cache reset and the
  verification have not run.

The message may name only the plugin directory or no path at all. To recover in every case:

1. Find the entry. First check each owned directory itself, without a slash at the end:
   `ssh <host> ls -ld <wp-content>/<target>`. The line must start with `d`. With `l` the
   directory is a symlink and is itself the entry: rsync would follow it and show nothing.
   Then compare each directory in a checkout of the candidate without writing:
   `rsync -rcni --delete <source>/ <host>:<wp-content>/<target>/`. Lines with `deleting` are
   entries that do not belong there, other lines are changed or missing files. After a complete
   sync only `mu-plugins/bioco-docs` matters. In `bioco-import`, `content-seed` has its own source.
2. Inspect the entry and preserve it by moving it out of the owned directories.
3. Run the same rollback again. The rollback is complete only when it prints
   `rollback-complete`: then the verification has passed and the marker names the older commit.

**The automatic rollback** of a failed release ([ADR 0006](0006-production-code-promotion.md))
refuses the same entries and its last lines name the installed code, the marker and this way to
recover. Three things differ:

- The marker usually still names the older commit, because the failed release had not written its own.
- After `Rollback refuses to remove` it still resets the caches and runs the verification, so the
  older code is live. It counts as failed all the same.
- Step 3 is a new command, `--rollback`, and needs its own approval. If moving the entry already
  restored the older code, it only resets the caches, runs the verification and prints
  `rollback-already-baseline checks=passed` instead of `rollback-complete`. The recovery is then
  complete too. An empty `bioco-docs` directory can stay and does no harm.

Releases and rollbacks do not touch the file storage. It never lies in, above or below the web
root or `wp-content`, also after resolving links. Installing code and removing a later plugin
only write and delete owned directories below `wp-content`. The database backup goes to
`BIOCO_PROD_BACKUP_DIR`, which the operator chooses; it must not lie in the file storage. Without the plugin its addresses give
nothing, and the files are there again after the next release.

`wp bioco verify --runtime` fails if a page is stored as public. Production promotion requires
the check «WordPress documentation» for every commit that contains the plugin.

## Consequences

- The file storage is in neither the database nor `wp-content`. A backup must include it.
- If the path or address of the installation changes, its files must move along: rename the
  directory to the new id and write that id into `.owner`. `wp eval 'echo
  bioco_docs_installation();'` prints it. A second host for the documentation (#358) must
  therefore not change `siteurl`.
- The editorial fingerprint covers all posts. Someone who edits the documentation during a
  release stops that release, as with any other content.
- Every account sees the menu item «Dokumentation» in wp-admin.
- An unchanged save in the editor creates no version.
- If `EMPTY_TRASH_DAYS` is 0, WordPress has no trash. Administrators then delete at once and
  all other accounts cannot delete.
- While the plugin is missing, an administrator could still delete a page by its number, for
  example with WP-CLI.
- A page `/dokumentation/` created in WordPress would be hidden by the reading view.
- Links to a page break if its slug changes. The address `?seite=<number>` keeps working.
