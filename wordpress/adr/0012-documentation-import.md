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
  imports has no SSH access. Both always show a preview first. Only administrators reach them.
- **The bundle is never a file on the server.** PHP deletes the upload with the request. Until
  the import it waits compressed in the database, for one person and at most one hour.
- **Each version from Git becomes a revision** with date, author name, commit and position. The
  name is only text: author 0, no account, also if name or address match one. Email addresses
  do not enter the bundle.
- **WordPress sorts versions by date.** If a commit is not later than the newest version of its
  page, the revision gets the next free second, and the original date is shown.
- **Archiving is a version of its own** by the importing person. The Git author did not do it.
- **The identity of a page is its source and path**, not its title or address. The history is
  compared by the text of each version. A squashed commit is therefore the same version.
- **A page changed in WordPress is a conflict.** The import stores the state it wrote. Any
  difference, also trash or a new address, stops that page and only that page.
- **No transactions.** Staging uses MyISAM. A new page stays an automatic draft until its
  history is complete, and starts again after an interruption. An update first notes the old
  and new state, writes the text only if it is unchanged, and can be completed later.

## Seams

- `bioco_docs_import_image()` turns an image of the source into a block. Until #356 it is a
  line of text with the file name. After a change there, importing the same bundle updates the pages.
- `_bioco_doc_old_path` holds each former path of a page on docs.bioco.ch, for example
  `/seo-plan/`, for the redirects of #358.

## Consequences

- Links between pages are stored as full addresses, like links made in the editor. If the
  address of the documentation changes, a new import updates pages that nobody has edited.
- After a conflict the page is maintained in WordPress. Nothing merges the two texts.
- The successor of an archived page is stored as its address and may follow later.
- Restoring a version from before the archive date also takes the page out of the archive.
- Checklists become list entries with ☑ and ☐, because WordPress has no core block for them.
