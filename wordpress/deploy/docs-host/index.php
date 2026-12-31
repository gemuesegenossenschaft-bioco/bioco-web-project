<?php
/**
 * The only way into WordPress for docs.bioco.ch, in a document root of its own. See
 * wordpress/adr/0013-documentation-host-login.md and wordpress/docs/dokumentation-domain.md.
 *
 * Copy index.php and .htaccess unchanged. The text file bioco-docs-wordpress.txt in the
 * directory above, which no address leads to, opens the host. Its only line is the absolute
 * path of WordPress. Without it, and whenever something else is missing or ends too early,
 * the answer is 503 and shows nothing.
 */

ini_set('display_errors', '0');
$GLOBALS['bioco_docs_open'] = false;

/** Until the documentation answers, output is dropped, whoever flushes it. */
function bioco_docs_open(): void {
    if ($GLOBALS['bioco_docs_open']) return;
    while (ob_get_level() && ob_end_clean());
    $GLOBALS['bioco_docs_open'] = true;
}

function bioco_docs_closed(): void {
    $GLOBALS['bioco_docs_open'] = false;
    bioco_docs_open();
    if (!headers_sent()) {
        header_remove();
        // Replaces a status line that WordPress has set. http_response_code() does not.
        header('HTTP/1.1 503 Service Unavailable', true, 503);
        header('Content-Type: text/html; charset=UTF-8');
        header('Cache-Control: private, no-store');
        header('X-Robots-Tag: noindex, nofollow, noarchive');
        header('Retry-After: 600');
    }
    exit('<!DOCTYPE html><html lang="de-CH"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
        . '<title>Nicht verfügbar</title><h1>Nicht verfügbar</h1><p>Diese Adresse ist zurzeit geschlossen.</p></html>');
}

// WordPress may end the request itself: installation, maintenance, database error, fatal error.
register_shutdown_function(static function (): void {
    if (!$GLOBALS['bioco_docs_open']) bioco_docs_closed();
});
ob_start(static fn(string $output): string => $GLOBALS['bioco_docs_open'] ? $output : '');

try {
    // Read as text, never run or shown.
    $bioco_docs_path = dirname(__DIR__) . '/bioco-docs-wordpress.txt';
    $bioco_docs_path = is_file($bioco_docs_path) ? trim((string) file_get_contents($bioco_docs_path, false, null, 0, 4096)) : '';
    $bioco_docs_path = preg_match('#^/[^\x00-\x1f]+$#D', $bioco_docs_path) ? realpath($bioco_docs_path) : false;
    // Checked before WordPress runs: without the plugin nothing would hold back the website.
    foreach (['wp-load.php', 'wp-content/mu-plugins/bioco-mu-loader.php', 'wp-content/mu-plugins/bioco-docs/includes/host.php'] as $bioco_docs_file) {
        if (!$bioco_docs_path || !is_file($bioco_docs_path . '/' . $bioco_docs_file)) bioco_docs_closed();
    }
    if (!is_file($bioco_docs_path . '/wp-config.php') && !is_file(dirname($bioco_docs_path) . '/wp-config.php')) bioco_docs_closed();

    // Marks this way in, with what the server itself says about the connection. Read before
    // wp-config.php, which may believe headers that a browser can send.
    define('BIOCO_DOCS_ENTRY', in_array(strtolower((string) ($_SERVER['HTTPS'] ?? '')), ['on', '1'], true)
        || (!isset($_SERVER['HTTPS']) && (string) ($_SERVER['SERVER_PORT'] ?? '') === '443') ? 'https' : 'http');
    // Page caches: no drop-in that answers early, and nothing stored.
    define('DONOTCACHEPAGE', true);
    $GLOBALS['wp_filter']['enable_loading_advanced_cache_dropin'][10]['bioco_docs'] = ['function' => static fn() => false, 'accepted_args' => 0];

    require $bioco_docs_path . '/wp-load.php';
    if (function_exists('bioco_docs_serve')) bioco_docs_serve();
} catch (Throwable $bioco_docs_error) {
    error_log('bioco docs host: ' . $bioco_docs_error->getMessage());
}
bioco_docs_closed();
