# ADR 0012: Import of the documentation with its Git history

Status: accepted for #357 (parent #354). Extends ADR 0011. How to use it:
`wordpress/docs/dokumentation-import.md`.

## Decisions

- **Two halves with one file between them.** `build-docs-bundle.py` runs locally, reads
  Markdown and Git, and writes one JSON bundle. The plugin `bioco-docs` checks and imports it.
  Texts, mapping and bundle never enter this public repository, and the tool refuses paths in it.
- **Conversion happens locally.** The packages that MkDocs itself uses read the Markdown, the
  tool turns the result into core blocks. HTML in the Markdown is text. WordPress still
  trusts nothing: it sanitises every text and refuses blocks that the reading view does not know.
- **Beside WP-CLI there is a screen** under «Dokumentation > Import», because the person who
  imports has no SSH access. The screen is for administrators and always shows a preview first.
  WP-CLI previews without `--apply`, for anyone with shell access. With `--apply` it imports at
  once and needs an administrator as `--user`.
- **The bundle is not kept as a file on the server.** PHP deletes the upload with the request.
  Until the import it waits compressed in the database, for one person. Import and «Paket
  verwerfen» delete it, and a scheduled task deletes a forgotten one after an hour. That task
  needs a visit to the site, like everything WP-Cron does.
- **Backups can contain the bundle.** A database backup made while the bundle waits includes it
  for as long as that backup is kept. The bundle holds nothing beyond the imported texts except
  file paths and hashes. The pages with all versions are in every later backup anyway.
- **Limits apply before any conversion or write:** 10 MB, 200 pages, 500 versions per page and
  2000 in all, 1 MB per text, 200 characters for titles, addresses, sections and keys.
- **Each version from Git becomes a revision** with date, author name, commit and position. The
  name is only text: author 0, no account, also if name or address match one. Email addresses
  do not enter the bundle.
- **Versions are sorted by their date in UTC**, because local time runs backwards for an hour in
  autumn. If a commit is not later than the newest version of its
  page, the revision gets the next free second, and the original date is shown.
- **Archiving is a version of its own** by the importing person. The Git author did not do it.
- **The identity of a page is its source and a key from the mapping**, not its path, title or
  address. A moved file stays the same page. The history is compared by the text of each
  version. A squashed commit is therefore the same version.
- **A merge counts as a version if it changes the text of the version before it**, for example a
  resolved conflict or a merge that brings the older side back. Commits are in date order, but
  never before their parents. The tool follows a page through every parent, also across moves.
- **The parents of a merge count only if they provably have the same document.** Two branches can
  each add a different page at the same path, so neither path nor similar text is proof. Proof
  is a shared origin: the histories of the page in both parents meet in one commit, or contain
  the same text at the same path, as after a cherry-pick. An empty file proves nothing. With
  three or more parents all must be connected. Otherwise the tool stops, and only `merges` in
  the mapping decides which parents belong to the page. The rule cannot tell two pages
  apart that began with the very same text at the same path, for example from one template.
- **A page changed in WordPress is a conflict.** The import marks its versions and stores the
  state it wrote. Any version by a person, also one that returns to the old text, and any
  difference, also trash or a new address, stops that page and only that page.
- **Saving and importing exclude each other** with one lock of the database connection
  (`lock.php`). Every save, trash, restore and deletion takes it before its first write, waits up
  to ten seconds and otherwise changes nothing. A save that read the page before an import and
  writes it back afterwards is refused, too.
- **A lost connection ends the request.** The lock is gone with it. WordPress would connect again
  and repeat the write, so requests that have the lock are not allowed to reconnect.
- **No transactions.** Staging uses MyISAM. A new page stays an automatic draft until its
  history is complete, and starts again after an interruption. It gets the date of its first
  commit only with the last step, because WordPress removes automatic drafts after a week,
  also without this plugin. An update first notes the old and new state and can be
  completed later.
- **A version counts only when it is complete.** Text, title, dates, author and every field are
  read back from the database. Until then the row has the type `bioco_doc_unfinished`, which is
  never registered. WordPress therefore has no view, REST route, search, export or restore for
  it, also after a rollback without this plugin. One write turns the finished row into a
  revision, and that write is read back, too. If it was stored differently, the row becomes
  unfinished again. The next import completes such rows and deletes those it does not need.
  Deleting the page deletes them, and as automatic drafts WordPress removes them after a week.
  Versions are written without the save filters of other plugins, which must not change old texts. If the
  page itself is stored differently, its old row returns and the import reports the error.
- **Only administrators export the documentation** under «Werkzeuge > Daten exportieren».

## Seams

- `bioco_docs_import_image()` turns an image of the source into a block. Until #356 it is a
  line of text with the file name. After a change there, importing the same bundle updates the pages.
- `_bioco_doc_old_path` holds each former path of a page on docs.bioco.ch, for example
  `/seo-plan/`, for the redirects of #358.

## Consequences

- Links between pages are stored as full addresses, like links made in the editor. If the
  address of the documentation changes, a new import updates pages that nobody has edited.
- After a conflict the page is maintained in WordPress. Nothing merges the two texts.
- The successor of an archived page is stored as its address and may follow later. The link
  then appears by itself. The preview names missing successors and archived pages without one.
- The title is not part of the text. Links to the anchor of the first heading lead to the top.
- Restoring a version from before the archive date also takes the page out of the archive.
- Checklists become list entries with ☑ and ☐, because WordPress has no core block for them.
