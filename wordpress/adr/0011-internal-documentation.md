# ADR 0011: Internal documentation inside WordPress

Status: accepted for #355 (parent #354). Files (#356), import (#357) and the separate
host (#358) follow.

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

## Release

`bioco-docs` is an owned directory in package, sync, verification and OPcache reset. Commits
from before #355 lack it: `may_be_absent()` accepts that only while the loader of that commit
does not name the plugin. A rollback to such a commit removes the directory, because the
older deploy tool does not know it. It first refuses symlinks, special files and unreviewed files there. Pages, trash and versions stay in the database, and
pages stay private.

`wp bioco verify --runtime` fails if a page is stored as public. Production promotion requires
the check «WordPress documentation» for every commit that contains the plugin.

## Consequences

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
