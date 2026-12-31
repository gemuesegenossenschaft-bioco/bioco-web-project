<?php
/**
 * Saving a page and importing exclude each other. Both consist of several writes, and
 * neither may see or overwrite half of the other. The lock belongs to the database
 * connection, so it also ends if the request is cut off.
 */

if (!defined('ABSPATH')) exit;

const BIOCO_DOCS_BUSY = 'Die Seite wird gerade importiert oder wurde inzwischen geändert. Nichts wurde gespeichert. Bitte neu laden und nochmals versuchen.';

/**
 * Waits for the lock and keeps it until the request ends, or until $seconds is null. The
 * database answers each time whether this very connection has it.
 */
function bioco_docs_lock(?int $seconds = 10): bool {
    global $wpdb;
    static $retries = null;
    $name = bioco_docs_lock_name();
    if ($seconds === null) {
        $wpdb->reconnect_retries = $retries ?? $wpdb->reconnect_retries;
        $retries = null;
        $wpdb->query($wpdb->prepare('SELECT RELEASE_LOCK(%s)', $name));
        return false;
    }
    if ((string) $wpdb->get_var($wpdb->prepare(
        'SELECT IF(IS_USED_LOCK(%s) = CONNECTION_ID(), 1, GET_LOCK(%s, %d))', $name, $name, $seconds)) !== '1') return false;
    // After a lost connection WordPress would connect again and repeat the write without the
    // lock. Without attempts the request ends there instead.
    $retries ??= $wpdb->reconnect_retries;
    $wpdb->reconnect_retries = 0;
    return true;
}

function bioco_docs_lock_name(): string {
    global $wpdb;
    return 'bioco_docs_' . md5(DB_NAME . $wpdb->prefix);
}

/** Takes the lock. False if that fails, or if the page is no longer as this request has read it. */
function bioco_docs_lock_page(WP_Post $read): bool {
    if (!bioco_docs_lock()) return false;
    clean_post_cache($read->ID);
    $now = get_post($read->ID);
    foreach (['post_title', 'post_content', 'post_name', 'post_status', 'post_modified_gmt'] as $field) {
        if (!$now || $now->$field !== $read->$field) return false;
    }
    return true;
}

/** REST, and with it the block editor: before the request reads the page. */
add_filter('rest_request_before_callbacks', 'bioco_docs_lock_rest', PHP_INT_MAX, 3);
function bioco_docs_lock_rest($response, $handler = null, $request = null) {
    if (is_wp_error($response) || !$request instanceof WP_REST_Request || in_array($request->get_method(), ['GET', 'HEAD', 'OPTIONS'], true)
        || !preg_match('#^/wp/v2/bioco-docs(/|$)#', strtolower($request->get_route()))) return $response;
    return bioco_docs_can_read() && !bioco_docs_lock() ? new WP_Error('bioco_docs_busy', BIOCO_DOCS_BUSY, ['status' => 409]) : $response;
}

/**
 * Every other save, such as quick edit and restoring a version. This filter runs before
 * WordPress chooses the address and writes anything. The page was read before, and all of it
 * is written back, so an import in between would be undone without notice.
 */
add_filter('wp_insert_post_empty_content', 'bioco_docs_lock_save', PHP_INT_MAX, 2);
function bioco_docs_lock_save($empty, $input = []) {
    $read = empty($input['ID']) ? null : get_post($input['ID']);
    if (($read->post_type ?? $input['post_type'] ?? '') !== BIOCO_DOCS_TYPE || (!$read && $input['post_status'] === 'auto-draft')) return $empty;
    if ($read ? bioco_docs_lock_page($read) : bioco_docs_lock()) return $empty;
    wp_die(BIOCO_DOCS_BUSY, '', ['response' => 409]);
}

/** Trash and restore write metadata before they save. */
add_filter('pre_trash_post', 'bioco_docs_lock_trash', PHP_INT_MAX, 2);
add_filter('pre_untrash_post', 'bioco_docs_lock_trash', PHP_INT_MAX, 2);
function bioco_docs_lock_trash($stop, $page = null) {
    if ($stop !== null || !$page instanceof WP_Post || $page->post_type !== BIOCO_DOCS_TYPE || bioco_docs_lock_page($page)) return $stop;
    wp_die(BIOCO_DOCS_BUSY, '', ['response' => 409]);
}
