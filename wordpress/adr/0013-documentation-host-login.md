# ADR 0013: Own host for the documentation with the login of the main site

Status: accepted for #358 (parent #354). Extends ADR 0011. Going live is #361, steps in
`wordpress/docs/dokumentation-domain.md`.

## Decisions

- **One WordPress, two document roots.** docs.bioco.ch gets its own directory outside the one of
  bioco.ch. It contains `wordpress/deploy/docs-host`: a front controller and an `.htaccess` that
  sends every request to it. Files, PHP scripts, other applications and `.htaccess` files of
  bioco.ch are not there, so they cannot answer. Nothing changes in the routing of production.
  An alias of the main document root was rejected: an `.htaccess` in a subdirectory overrides the
  rules above it, and other applications answer before WordPress.
- **Closed unless complete.** The front controller answers 503 if the path of WordPress, WordPress
  itself, the plugin or a valid `BIOCO_DOCS_HOST` is missing. The path is in a text file above the
  document root. It is read, never run, and no address leads to it.
- **Closed until the documentation answers.** WordPress can end a request itself: installation,
  maintenance, database error, fatal error, another plugin. Until the documentation takes over,
  the front controller drops all output, and a shutdown function turns such an end into the same
  503 without any header of WordPress.
- **One way out.** Every answer of the own host, from pages and files to redirects and errors,
  starts in `bioco_docs_open()` of the front controller. It drops the output and the headers that
  others have queued, then the documentation sets its own. If headers were sent before, only the
  closed page follows, and neither content nor a cookie of the documentation goes out. The
  guarantee starts when the front controller runs and ends when it opens the answer. Code that
  runs earlier, such as a PHP prepend script that sets a cookie and flushes, can leave the closed
  page with status 200 and its own cookie. Code called while the documentation renders can still
  queue a header.
- **Way in and name belong together.** The front controller sets `BIOCO_DOCS_ENTRY`,
  `BIOCO_DOCS_HOST` in `wp-config.php` names the host. A request for that name through the main
  document root gets 404 from WordPress. A request for another name through the front controller
  gets 503.
- **The own host serves the documentation and nothing else.** The check runs in
  `muplugins_loaded`, before themes and other plugins. Paths of WordPress and names with a file
  extension get 404. Only the arguments and cookies of the documentation remain, so other
  plugins find nothing to act on. Styles are inlined.
- **The main site keeps `/dokumentation/`** for editing and reading, with a link to the same page
  on the own host. Stored addresses stay those of the main site and are changed on output. The
  documentation stays readable while the own host is broken or closed.
- **The login is handed over by a code.** A shared cookie for `.bioco.ch` would give the login of
  WordPress to every subdomain. Instead:

  1. The own host puts a random state into a cookie and sends its SHA-256 and the wanted path to
     `/dokumentation/konto/anmelden/` on the main site.
  2. The main site asks for the usual login if there is no session, creates a code and answers
     with a form that posts it. The form submits itself, without JavaScript there is a button.
  3. The own host takes the code, sets its own cookie and leads to the wanted path.

- **The code** is 256 random bits, valid for 60 seconds and stored as a hash in `usermeta`. It is
  bound to state, account, session, password and path. Deleting its row is the redemption: one
  `DELETE` succeeds for one request only, also in MyISAM. A wrong browser uses it up too. As a
  posted field it appears in no address, log or referrer.
- **One state cookie for each login that has begun**, so every tab arrives at its own page. A
  cookie lasts one hour. Five is the number to which each new login cleans up, not a hard limit:
  logins begun at the same moment do not see each other and can exceed it until the next one.
  Fixed slots would let them overwrite each other. The server keeps nothing for a begun login.
  It stores codes only for accounts that are logged in, each valid for 60 seconds.
- **Redirects** start with a fixed host. Only a path is taken from the request.
- **The cookie of the own host** contains account, session token and an HMAC with its own
  purpose. It is no cookie of WordPress, and there is no second session: every request checks
  the session of the main site. Logout, «log out everywhere», a new password, deletion and
  expiry therefore end both. Its cookies are `__Host-`, `Secure`, `HttpOnly` and `SameSite=Lax`.
- **Logging out on the own host** is a POST with its own proof. It destroys the session of the
  main site.
- **HTTPS** is what the server itself reports in `HTTPS` or, without it, as port 443. Headers such
  as `X-Forwarded-Proto` do not count. Plain requests get one redirect with a mark. If the marked
  request is still plain, a message follows, never another redirect.
- **Former addresses** are looked up in `_bioco_doc_old_path` (#357) after the login. Before it,
  every address gets the same answer.
- **Caches.** Every answer is `no-store`, also for LiteSpeed. The front controller switches off the
  `advanced-cache.php` drop-in and sets `DONOTCACHEPAGE`.

## Consequences

- `WP_HOME` and `WP_SITEURL` must be fixed values and must not follow the requested host. `ABSPATH`
  and `siteurl` are the same through both ways, as the file storage of #356 requires.
- A `Content-Security-Policy` for bioco.ch must allow the docs host in `form-action`. Otherwise the
  browser blocks the handover, with the button too. If it only blocks inline scripts, the button
  still works.
- Both hosts must belong to the same domain. Otherwise browsers withhold the state cookie from the
  posted form, and every login ends in a message.
- PHP of the own host needs the version and the account of the main site and must be allowed to
  read its directory.
- The front controller is copied by hand and is not part of a code release. A change to it must
  be copied again.
- A rollback of production, by hand or automatic (ADR 0006), to code without the own host closes
  docs.bioco.ch with 503, because the front controller stays and finds no `host.php`. With the
  next release that has it, the host opens again.
- The import (ADR 0012) stays on the main site. Its screen, its lock and unfinished versions are
  out of reach on the own host.
- If the name led to the document root of bioco.ch, WordPress would refuse it, but files, other
  applications and page caches there (`advanced-cache.php`, LiteSpeed) would answer first. It must therefore never be an alias of that directory.
- The files for certificate checks under `/.well-known/` stay reachable, also while closed.
- A code that nobody redeems stays as a row until the next handover removes it. The row names the
  session token. Without the keys in `wp-config.php` that token opens nothing.
- Whoever changes to another account on bioco.ch without logging out keeps reading docs.bioco.ch
  with the first one. All accounts read the same.
