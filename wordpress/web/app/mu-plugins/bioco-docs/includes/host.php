<?php
/**
 * The own host of the documentation, for example docs.bioco.ch. It leads to the same
 * WordPress. BIOCO_DOCS_HOST in wp-config.php or in the environment names it. Without a
 * valid value nothing here has any effect, and the documentation stays under /dokumentation/.
 */

if (!defined('ABSPATH')) exit;

/** __Host-: browsers accept such a cookie only as Secure, for the whole host and for no other. */
const BIOCO_DOCS_SESSION_COOKIE = '__Host-bioco-docs';
const BIOCO_DOCS_STATE_COOKIE = '__Host-bioco-docs-login';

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
    return in_array(preg_replace('/^www\./', '', bioco_docs_host_name($host)), $own, true)
        ? 'BIOCO_DOCS_HOST nennt die Adresse der Website selbst.' : '';
}

/** Valid host in lower case, or '' if the documentation has none. The port is for local tests. */
function bioco_docs_host(): string {
    return bioco_docs_host_problem() === '' ? strtolower((string) bioco_docs_host_setting()) : '';
}

/** Name without port and final dot. A request must not escape the limits below that way. */
function bioco_docs_host_name(string $host): string {
    return strtolower(rtrim((string) preg_replace('/:\d*$/', '', trim($host)), '.'));
}

function bioco_docs_on_host(): bool {
    $host = bioco_docs_host();
    $requested = $_SERVER['HTTP_HOST'] ?? '';
    return $host !== '' && is_string($requested) && bioco_docs_host_name($requested) === bioco_docs_host_name($host);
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
 * First look at every request that reaches WordPress on the own host, before themes and other
 * plugins load. Whatever is not the documentation ends here, and what remains carries only
 * the arguments and cookies of the documentation. Files and PHP scripts that the web server
 * answers without WordPress are up to its host rule, see ADR 0013.
 */
add_action('muplugins_loaded', 'bioco_docs_host_gate', PHP_INT_MIN);
function bioco_docs_host_gate(): void {
    if (!bioco_docs_on_host() || (defined('WP_CLI') && WP_CLI)) return;
    $uri = (string) ($_SERVER['REQUEST_URI'] ?? '');
    $path = parse_url('http://host/' . ltrim($uri, '/'), PHP_URL_PATH);
    $path = is_string($path) ? '/' . ltrim(rawurldecode($path), '/') : '/.';
    bioco_docs_headers();
    // Only the front controller sets this. Login, administration, admin-ajax and cron do not.
    $front = defined('WP_USE_THEMES') && WP_USE_THEMES;
    if ($front && $path === '/robots.txt') bioco_docs_host_text(200, "User-agent: *\nDisallow: /\n");
    if (!$front || bioco_docs_is_foreign_path($path)) bioco_docs_host_text(404, 'Nicht gefunden.');
    $method = $_SERVER['REQUEST_METHOD'] ?? '';
    if (!in_array($method, ['GET', 'HEAD'], true) && !($method === 'POST' && trim($path, '/') === 'konto/abmelden')) {
        bioco_docs_host_text(405, 'Nicht erlaubt.');
    }
    if (!is_ssl()) {
        header('Location: https://' . bioco_docs_host() . '/' . ltrim($uri, '/'));
        bioco_docs_host_text(302, '');
    }
    $_GET = array_intersect_key($_GET, array_flip(['suche', 'seite', 'code']));
    $_POST = array_intersect_key($_POST, array_flip(['token']));
    $_REQUEST = $_GET;
    $_COOKIE = array_intersect_key($_COOKIE, array_flip([BIOCO_DOCS_SESSION_COOKIE, BIOCO_DOCS_STATE_COOKIE]));
    $_FILES = [];
}

/** Paths of WordPress and of files. Pages have neither, so this does not tell which pages exist. */
function bioco_docs_is_foreign_path(string $path): bool {
    return preg_match('#^/+wp-(admin|content|includes|json)(/|$)|\.php(/|$)#i', $path)
        || (str_contains(basename($path), '.') && !preg_match('#(^|/)index\.html$#i', $path));
}

function bioco_docs_host_text(int $status, string $text): void {
    status_header($status);
    header('Content-Type: text/plain; charset=UTF-8');
    exit($text);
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
