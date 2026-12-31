<?php
/**
 * Login of the main site for the own host, see ADR 0013:
 *
 *   own host    no session: random state into a cookie, its hash and the wanted page to
 *   main site   /dokumentation/konto/anmelden/, there the usual login if needed, then a code to
 *   own host    /konto/anmelden/, which takes the code once and sets its own cookie.
 *
 * Pages have one path segment, so no page can have an address under konto/.
 */

if (!defined('ABSPATH')) exit;

const BIOCO_DOCS_CODE_KEY = 'bioco_docs_code_';
const BIOCO_DOCS_CODE_SECONDS = 60;

/** Called by bioco_docs_answer(). Returns if the request goes on to the reading view. */
function bioco_docs_route_hosts(string $slug, array $query): void {
    if (bioco_docs_host() === '') return;
    if (bioco_docs_on_host()) {
        if ($slug === 'konto/anmelden') bioco_docs_redeem_code();
        if ($slug === 'konto/abmelden' && $_SERVER['REQUEST_METHOD'] === 'POST') bioco_docs_log_out();
        if (!bioco_docs_can_read()) bioco_docs_ask_for_login(bioco_docs_wanted($slug, $query));
        return;
    }
    if ($slug === 'konto/anmelden') bioco_docs_issue_code();
    // The editor of the main site shows pictures (#356) with the login of the main site.
    if (!preg_match('#^datei/\d#', $slug)) bioco_docs_go('https://' . bioco_docs_host() . bioco_docs_wanted($slug, $query));
}

/** Path and arguments of the request on the own host, built anew from what is known. */
function bioco_docs_wanted(string $slug, array $query): string {
    $segments = array_map('rawurlencode', array_filter(explode('/', $slug), 'strlen'));
    return '/' . ($segments ? implode('/', $segments) . '/' : '') . ($query ? '?' . http_build_query($query) : '');
}

/** Own host: without a session. The answer is the same whether the page exists or not. */
function bioco_docs_ask_for_login(string $wanted): void {
    // A second tab keeps the state of the first one, otherwise only one of them could sign in.
    $state = bioco_docs_state() ?: bin2hex(random_bytes(32));
    bioco_docs_set_cookie(BIOCO_DOCS_STATE_COOKIE, $state, time() + HOUR_IN_SECONDS);
    bioco_docs_go(home_url('/dokumentation/konto/anmelden/') . '?' . http_build_query(['zustand' => hash('sha256', $state), 'ziel' => $wanted]));
}

function bioco_docs_state(): string {
    $state = $_COOKIE[BIOCO_DOCS_STATE_COOKIE] ?? '';
    return is_string($state) && preg_match('/^[a-f0-9]{64}$/D', $state) ? $state : '';
}

/** Main site: usual login if needed, then a code for this browser, account, session and page. */
function bioco_docs_issue_code(): void {
    global $wpdb;
    [$state, $wanted] = array_map(static fn($name) => is_string($_GET[$name] ?? null) ? wp_unslash($_GET[$name]) : '', ['zustand', 'ziel']);
    if (!preg_match('/^[a-f0-9]{64}$/D', $state)) bioco_docs_login_failed();
    // The host in front is fixed. This keeps the path from being read as another address.
    if (!preg_match('#^/(?!/)[!-\[\]-~]{0,2000}$#D', $wanted)) $wanted = '/';
    if (!is_user_logged_in()) {
        bioco_docs_go(wp_login_url(home_url('/dokumentation/konto/anmelden/') . '?' . http_build_query(['zustand' => $state, 'ziel' => $wanted])));
    }
    $user = wp_get_current_user();
    $token = wp_get_session_token();
    if ($token === '' || !bioco_docs_can_read()) bioco_docs_login_failed();
    // Beside the sessions of WordPress. They go with the account and are no editorial content.
    $wpdb->query($wpdb->prepare("DELETE FROM {$wpdb->usermeta} WHERE meta_key LIKE %s AND meta_value < %s",
        $wpdb->esc_like(BIOCO_DOCS_CODE_KEY) . '%', (string) time()));
    $code = bin2hex(random_bytes(32));
    // The token alone opens nothing: every cookie also needs the keys in wp-config.php.
    $stored = $wpdb->insert($wpdb->usermeta, [
        'user_id' => $user->ID,
        'meta_key' => BIOCO_DOCS_CODE_KEY . hash('sha256', $code),
        'meta_value' => (time() + BIOCO_DOCS_CODE_SECONDS) . '|' . wp_json_encode(
            ['state' => $state, 'wanted' => $wanted, 'token' => $token, 'proof' => bioco_docs_proof('code', $user, $token)]),
    ]);
    if (!$stored) bioco_docs_login_failed();
    bioco_docs_go('https://' . bioco_docs_host() . '/konto/anmelden/?code=' . $code);
}

/** Own host: takes the code, whoever hands it in, and signs in only the browser that asked for it. */
function bioco_docs_redeem_code(): void {
    $code = $_GET['code'] ?? '';
    $data = is_string($code) && preg_match('/^[a-f0-9]{64}$/D', $code) && $_SERVER['REQUEST_METHOD'] === 'GET' ? bioco_docs_take_code($code) : null;
    $state = bioco_docs_state();
    if ($data && ($state === '' || !hash_equals($data['state'], hash('sha256', $state)))) $data = null;
    // Somebody else's link must not replace a session. A second tab arrives here too.
    if (bioco_docs_host_session()) bioco_docs_go('https://' . bioco_docs_host() . ($data['wanted'] ?? '/'));
    $user = $data ? bioco_docs_session_user($data['user'], $data['token'], 'code', $data['proof']) : null;
    if (!$user) bioco_docs_login_failed();
    bioco_docs_set_cookie(BIOCO_DOCS_SESSION_COOKIE, $user->ID . '.' . $data['token'] . '.' . bioco_docs_proof('session', $user, $data['token']));
    bioco_docs_set_cookie(BIOCO_DOCS_STATE_COOKIE, '');
    bioco_docs_go('https://' . bioco_docs_host() . $data['wanted']);
}

/** Deleting one row succeeds for one request only, also without transactions (MyISAM). */
function bioco_docs_take_code(string $code): ?array {
    global $wpdb;
    $row = $wpdb->get_row($wpdb->prepare("SELECT umeta_id, user_id, meta_value FROM {$wpdb->usermeta} WHERE meta_key = %s",
        BIOCO_DOCS_CODE_KEY . hash('sha256', $code)));
    if (!$row || $wpdb->delete($wpdb->usermeta, ['umeta_id' => $row->umeta_id], ['%d']) !== 1) return null;
    [$expires, $data] = explode('|', $row->meta_value, 2);
    return (int) $expires > time() ? ['user' => (int) $row->user_id] + json_decode($data, true) : null;
}

/** Own host: ends the session of the main site, and with it this one. */
function bioco_docs_log_out(): void {
    if ($session = bioco_docs_host_session()) {
        [$user, $token] = $session;
        $given = $_POST['token'] ?? '';
        if (!is_string($given) || !hash_equals(bioco_docs_proof('logout', $user, $token), $given)) {
            bioco_docs_message(403, 'Abmeldung nicht möglich', 'Bitte die Dokumentation neu laden und nochmals abmelden.');
        }
        WP_Session_Tokens::get_instance($user->ID)->destroy($token);
    }
    bioco_docs_set_cookie(BIOCO_DOCS_SESSION_COOKIE, '');
    bioco_docs_set_cookie(BIOCO_DOCS_STATE_COOKIE, '');
    bioco_docs_go(add_query_arg('loggedout', 'true', wp_login_url(home_url('/dokumentation/'))));
}

function bioco_docs_logout_control(): void {
    if (!bioco_docs_on_host()) {
        printf('<a href="%s">Abmelden</a>', esc_url(wp_logout_url(bioco_docs_url())));
    } elseif ($session = bioco_docs_host_session()) {
        printf('<form class="logout" method="post" action="%s"><input type="hidden" name="token" value="%s"><button>Abmelden</button></form>',
            esc_url(bioco_docs_url('konto/abmelden')), esc_attr(bioco_docs_proof('logout', ...$session)));
    }
}

/** No automatic second attempt: with blocked cookies that would never end. */
function bioco_docs_login_failed(): void {
    bioco_docs_message(400, 'Anmeldung nicht abgeschlossen', 'Der Link ist abgelaufen, wurde schon benutzt oder gehört zu einem anderen Browser. '
        . 'Bitte die Dokumentation nochmals öffnen. Klappt es wieder nicht, blockiert der Browser vermutlich Cookies für diese Adresse. '
        . 'Sie sind für die Anmeldung nötig.');
}

function bioco_docs_message(int $status, string $title, string $text): void {
    header('Referrer-Policy: no-referrer');
    status_header($status);
    printf('<!DOCTYPE html><html lang="de-CH"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        . '<meta name="robots" content="noindex, nofollow, noarchive"><title>%1$s – Dokumentation bioco</title><style>%2$s</style></head>'
        . '<body><main><h1>%1$s</h1><p>%3$s</p><p><a href="%4$s">Dokumentation öffnen</a></p></main></body></html>',
        esc_html($title), file_get_contents(dirname(__DIR__) . '/assets/docs.css'), esc_html($text), esc_url('https://' . bioco_docs_host() . '/'));
    exit;
}

/** The address of this request can contain a code and must not travel on. */
function bioco_docs_go(string $url): void {
    header('Referrer-Policy: no-referrer');
    wp_redirect($url);
    exit;
}
