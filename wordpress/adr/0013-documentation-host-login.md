# ADR 0013: Own host for the documentation with the login of the main site

Status: accepted for #358 (parent #354). Extends ADR 0011. Going live is #361, steps in
`wordpress/docs/dokumentation-domain.md`.

## Decisions

- **One WordPress, two names.** docs.bioco.ch leads to the same document root as bioco.ch.
  `BIOCO_DOCS_HOST` (constant, otherwise environment) names it. Empty, invalid or equal to the
  main site means: no own host, the documentation stays under `/dokumentation/`. Administrators
  see a notice about a wrong value.
- **The own host serves the documentation and nothing else.** The check runs in
  `muplugins_loaded`, before themes and other plugins. Every PHP file that loads WordPress other
  than `index.php` gets 404, so do paths of WordPress and names with a file extension. Only
  the arguments and cookies of the documentation remain, so other plugins find nothing to act on.
- **Only the own host uses its addresses.** The main site keeps `/dokumentation/` in the editor
  and in stored texts, and redirects readers. Files (#356) stay readable there with the login of
  the main site. The editor therefore works while the own host is broken, and a change of the
  host changes no page.
- **The login is handed over by a code.** A shared cookie for `.bioco.ch` would give the login of
  WordPress to every subdomain. Instead:

  1. The own host puts a random state into a cookie and sends its SHA-256 and the wanted path to
     `/dokumentation/konto/anmelden/` on the main site.
  2. The main site asks for the usual login if there is no session, and creates a code.
  3. The own host takes the code, sets its own cookie and leads to the wanted path.

- **The code** is 256 random bits, valid for 60 seconds and stored as a hash in `usermeta`. It is
  bound to state, account, session, password and path. Deleting its row is the redemption: one
  `DELETE` succeeds for one request only, also in MyISAM. A wrong browser uses it up too.
- **Redirects** start with a fixed host. Only a path is taken from the request.
- **The cookie of the own host** contains account, session token and an HMAC with its own
  purpose. It is no cookie of WordPress, and there is no second session: every request checks
  the session of the main site. Logout, «log out everywhere», a new password, deletion and
  expiry therefore end both. Both cookies are `__Host-`, `Secure`, `HttpOnly` and `SameSite=Lax`.
- **Logging out on the own host** is a POST with its own proof. It destroys the session of the
  main site.
- **Former addresses** are looked up in `_bioco_doc_old_path` (#357) after the login. Before it,
  every address gets the same answer.
- **No loops.** A failed handover ends in a message with a link, never in a redirect.

## What PHP cannot control

Files and PHP scripts that the web server answers without WordPress: pictures, styles, uploads,
`load-styles.php`, scripts of plugins, other applications in the same document root, and page
caches that answer before WordPress. The host rule closes this. It hands every request for the own
host to `index.php`, except the certificate checks under `/.well-known/`:

```sh
python3 wordpress/scripts/generate-production-routing.py --docs-host docs.bioco.ch --docs-host-only
```

It must stand before the rule that lets other hosts of the shared document root through.

## Consequences

- The code appears once in the address of a redirect and thus in the access log of the own host.
  It is used up by then. `Referrer-Policy: no-referrer` keeps it out of other logs.
- A code that nobody redeems stays as a row until the next handover removes it. The row names the
  session token. Without the keys in `wp-config.php` that token opens nothing.
- Whoever changes to another account on bioco.ch without logging out keeps reading docs.bioco.ch
  with the first one. All accounts read the same.
- If the plugin or the setting is missing while the host rule is active, the own host shows
  bioco.ch. The pages of the documentation stay private.
- `WP_HOME` and `WP_SITEURL` must be fixed values and must not follow the requested host.
