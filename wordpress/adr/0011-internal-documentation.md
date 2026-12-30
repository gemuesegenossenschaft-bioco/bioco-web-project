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
- **History is complete.** Section, order and archive date are revisioned metadata. Each
  version also stores the display name and the status, so the name survives a deleted
  account, and trash and restore are visible. Single versions cannot be deleted. The
  scheduled trash cleanup skips the documentation.
- **The reading view answers in `do_parse_request`.** It needs no rewrite rules and runs
  before the main query. Page titles, canonical and slug-guess redirects never see a page.
- **Two seams for #358.** `bioco_docs_url()` builds every address (filter
  `bioco_docs_base_url`), `bioco_docs_can_read()` decides about access.

## Release

`bioco-docs` is an owned directory in package, sync, verification and OPcache reset. Commits
from before #355 lack it: `may_be_absent()` accepts that only while the loader of that commit
does not name the plugin. A rollback to such a commit removes the directory, because the
older deploy tool does not know it. Pages stay in the database and stay private.

`wp bioco verify --runtime` fails if a page is stored as public.

## Consequences

- The editorial fingerprint covers all posts. Someone who edits the documentation during a
  release stops that release, as with any other content.
- Every account sees the menu item «Dokumentation» in wp-admin.
- An unchanged save creates no version.
- If `EMPTY_TRASH_DAYS` is 0, WordPress has no trash. Administrators then delete at once and
  all other accounts cannot delete.
- A page `/dokumentation/` created in WordPress would be hidden by the reading view.
- Links to a page break if its slug changes. The address `?seite=<number>` keeps working.
