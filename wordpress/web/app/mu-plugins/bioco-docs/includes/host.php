<?php
/**
 * The own host of the documentation, for example docs.bioco.ch. Its document root contains
 * only wordpress/deploy/docs-host, which marks its requests with BIOCO_DOCS_ENTRY and loads
 * this WordPress. BIOCO_DOCS_HOST in wp-config.php or in the environment names the host. Both
 * are needed. The documentation under /dokumentation/ of the main site stays readable anyway.
 */

if (!defined('ABSPATH')) exit;

/** __Host-: browsers accept such a cookie only as Secure, for the whole host and for no other. */
const BIOCO_DOCS_SESSION_COOKIE = '__Host-bioco-docs';
/** One for each login that has begun, followed by the start of the hash that names it. */
const BIOCO_DOCS_STATE_COOKIE = '__Host-bioco-docs-login-';

function bioco_docs_host_setting() {
    if (defined('BIOCO_DOCS_HOST')) return BIOCO_DOCS_HOST;
    $value = getenv('BIOCO_DOCS_HOST');
    return $value === false ? '' : $value;
}

/** Why the setting is not used, or '' if it is valid or empty. */
function bioco_docs_host_problem(): string {
    $host = bioco_docs_host_setting();
    if ($host === '') return '';
    if (!is_string($host) || strlen($host) > 253
        || !preg_match('/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?(?::(\d{1,5}))?$/iD', $host, $match)
        || (int) ($match[1] ?? 443) > 65535 || (int) ($match[1] ?? 443) < 1) {
        return 'BIOCO_DOCS_HOST ist kein gültiger Hostname. Erwartet wird zum Beispiel docs.bioco.ch, ohne https:// und ohne Pfad.';
    }
    $own = array_map(static fn($url) => preg_replace('/^www\./', '', strtolower((string) parse_url((string) $url, PHP_URL_HOST))),
        [home_url('/'), get_option('home'), get_option('siteurl')]);
    return in_array(preg_replace('/^www\./', '', bioco_docs_host_name($host)), $own, true) ? 'BIOCO_DOCS_HOST nennt die Adresse der Website selbst.' : '';
}

/** Valid host in lower case, or '' if the documentation has none. The port is for local tests. */
function bioco_docs_host(): string {
    return bioco_docs_host_problem() === '' ? strtolower((string) bioco_docs_host_setting()) : '';
}

/** Name without port and final dot. A request must not escape the limits below that way. */
function bioco_docs_host_name(string $host): string {
    return strtolower(rtrim((string) preg_replace('/:\d*$/', '', trim($host)), '.'));
}

/** Whether the request names the own host, whichever way it came in. */
function bioco_docs_names_host(): bool {
    $host = bioco_docs_host();
    $requested = $_SERVER['HTTP_HOST'] ?? '';
    return $host !== '' && is_string($requested) && bioco_docs_host_name($requested) === bioco_docs_host_name($host);
}

function bioco_docs_on_host(): bool {
    return defined('BIOCO_DOCS_ENTRY') && bioco_docs_names_host();
}

/**
 * Only the own host uses its addresses. The main site, above all the editor, keeps
 * /dokumentation/: what it stores stays valid, and it works while the own host does not.
 */
add_filter('bioco_docs_base_url', 'bioco_docs_host_base');
function bioco_docs_host_base($url) {
    return bioco_docs_on_host() ? 'https://' . bioco_docs_host() . '/' : $url;
}

/**
 * First look at every request, before themes and other plugins load. On the own host whatever
 * is not the documentation ends here, and what remains carries only the arguments and cookies
 * of the documentation. The way in and the name must fit together: neither opens anything alone.
 */
add_action('muplugins_loaded', 'bioco_docs_host_gate', PHP_INT_MIN);
function bioco_docs_host_gate(): void {
    if (!defined('BIOCO_DOCS_ENTRY')) {
        // The name leads to the document root of the main site, which must not appear under it.
        if (bioco_docs_names_host() && !(defined('WP_CLI') && WP_CLI)) bioco_docs_host_text(404, 'Nicht gefunden.');
        return;
    }
    if (!bioco_docs_on_host()) bioco_docs_closed();
    $uri = (string) ($_SERVER['REQUEST_URI'] ?? '');
    $path = parse_url('http://host/' . ltrim($uri, '/'), PHP_URL_PATH);
    $path = is_string($path) ? '/' . ltrim(rawurldecode($path), '/') : '/.';
    if ($path === '/robots.txt') bioco_docs_host_text(200, "User-agent: *\nDisallow: /\n");
    if (bioco_docs_is_foreign_path($path)) bioco_docs_host_text(404, 'Nicht gefunden.');
    $method = $_SERVER['REQUEST_METHOD'] ?? '';
    $form = $method === 'POST' && in_array(trim($path, '/'), ['konto/anmelden', 'konto/abmelden'], true);
    if (!$form && !in_array($method, ['GET', 'HEAD'], true)) bioco_docs_host_text(405, 'Nicht erlaubt.');
    if (BIOCO_DOCS_ENTRY !== 'https') bioco_docs_host_https($uri, $form);
    $_GET = array_intersect_key($_GET, array_flip(['suche', 'seite']));
    $_POST = array_intersect_key($_POST, array_flip(['token', 'code']));
    $_REQUEST = $_GET;
    $_COOKIE = array_filter($_COOKIE, static fn($name) => $name === BIOCO_DOCS_SESSION_COOKIE || str_starts_with((string) $name, BIOCO_DOCS_STATE_COOKIE), ARRAY_FILTER_USE_KEY);
    $_FILES = [];
}

/** One redirect with a mark. If that did not help, a proxy hides the connection, and the next one would not help either. */
function bioco_docs_host_https(string $uri, bool $form): void {
    if ($form || isset($_GET['sicher'])) {
        bioco_docs_message(400, 'Keine sichere Verbindung', 'Der Server meldet keine verschlüsselte Verbindung. Die Dokumentation ist nur über https erreichbar.');
    }
    bioco_docs_headers(); // Drops what others have queued, so it comes before our own header.
    header('Location: https://' . bioco_docs_host() . '/' . ltrim($uri, '/') . (str_contains($uri, '?') ? '&' : '?') . 'sicher=1');
    bioco_docs_host_text(302, '');
}

/** Called by the front controller of the own host after WordPress has loaded. Never returns there. */
function bioco_docs_serve(): void {
    if (bioco_docs_on_host()) bioco_docs_answer(true);
}

/** Paths of WordPress and of files. Pages have neither, so this does not tell which pages exist. */
function bioco_docs_is_foreign_path(string $path): bool {
    return preg_match('#^/+wp-(admin|content|includes|json)(/|$)|\.php(/|$)#i', $path)
        || (str_contains(basename($path), '.') && !preg_match('#(^|/)index\.html$#i', $path));
}

function bioco_docs_host_text(int $status, string $text): void {
    bioco_docs_headers();
    status_header($status);
    header('Content-Type: text/plain; charset=UTF-8');
    exit($text);
}

/**
 * Stored links name the main site or have no host. On the own host they lead to the page
 * there, and links to the website still lead to the website.
 */
function bioco_docs_host_links(string $html): string {
    if (!bioco_docs_on_host()) return $html;
    $site = untrailingslashit(home_url());
    $tags = new WP_HTML_Tag_Processor($html);
    while ($tags->next_tag()) {
        foreach (['href', 'src'] as $name) {
            $url = $tags->get_attribute($name);
            if (!is_string($url)) continue;
            if (preg_match('#^/(?!/)#', $url)) $url = $site . $url;
            if (preg_match('#^' . preg_quote($site, '#') . '/dokumentation(?:/(.*)|(?=[?\#])(.*)|)$#Ds', $url, $match)) {
                $url = bioco_docs_url() . ($match[1] ?? '') . ($match[2] ?? '');
            }
            if ($url !== $tags->get_attribute($name)) $tags->set_attribute($name, $url);
        }
    }
    return $tags->get_updated_html();
}

/**
 * Proof for one purpose. It ends with the password, and it cannot stand in for a cookie of
 * WordPress or for another purpose.
 */
function bioco_docs_proof(string $purpose, WP_User $user, string $token): string {
    return hash_hmac('sha256', implode('|', ['bioco-docs', $purpose, bioco_docs_host(), $user->ID, $token, $user->user_pass]), wp_salt('secure_auth'));
}

/** Account, if this session of the main site still exists and the proof fits. */
function bioco_docs_session_user(int $user_id, string $token, string $purpose, string $proof): ?WP_User {
    $user = $user_id > 0 && $token !== '' ? get_userdata($user_id) : false;
    return $user && hash_equals(bioco_docs_proof($purpose, $user, $token), $proof)
        && WP_Session_Tokens::get_instance($user->ID)->verify($token) ? $user : null;
}

/** @return array{WP_User, string}|null Account and session of the main site behind the cookie of the own host. */
function bioco_docs_host_session(): ?array {
    $cookie = $_COOKIE[BIOCO_DOCS_SESSION_COOKIE] ?? '';
    if (!is_string($cookie) || !preg_match('/^(\d{1,18})\.([A-Za-z0-9]{1,200})\.([a-f0-9]{64})$/D', $cookie, $match)) return null;
    $user = bioco_docs_session_user((int) $match[1], $match[2], 'session', $match[3]);
    return $user ? [$user, $match[2]] : null;
}

/** On the own host this cookie alone decides, never one of WordPress or an application password. */
add_filter('determine_current_user', 'bioco_docs_host_user', PHP_INT_MAX);
function bioco_docs_host_user($user_id) {
    if (!bioco_docs_on_host()) return $user_id;
    $session = bioco_docs_host_session();
    return $session ? $session[0]->ID : false;
}

function bioco_docs_set_cookie(string $name, string $value, int $expires = 0): void {
    setcookie($name, $value, ['expires' => $value === '' ? 1 : $expires, 'path' => '/', 'secure' => true, 'httponly' => true, 'samesite' => 'Lax']);
}

add_action('admin_notices', 'bioco_docs_host_notice');
function bioco_docs_host_notice(): void {
    if (!current_user_can('manage_options') || ($problem = bioco_docs_host_problem()) === '') return;
    printf('<div class="notice notice-error"><p>%s</p></div>', esc_html($problem . ' Die Dokumentation bleibt unter /dokumentation/.'));
}
