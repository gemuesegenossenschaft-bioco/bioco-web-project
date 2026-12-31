<?php
/**
 * Saving a page and importing exclude each other. Both consist of several writes, and
 * neither may see or overwrite half of the other. The lock belongs to the database
 * connection, so it also ends if the request is cut off.
 */

if (!defined('ABSPATH')) exit;

const BIOCO_DOCS_BUSY = 'Die Dokumentation wird gerade importiert. Bitte in einem Moment nochmals speichern.';

/** Taken once per request and kept until its end, or until $seconds is null. */
function bioco_docs_lock(?int $seconds = 10): bool {
    global $wpdb;
    static $held = false;
    $name = 'bioco_docs_' . md5(DB_NAME . $wpdb->prefix);
    if ($seconds === null) {
        if ($held) $wpdb->query($wpdb->prepare('SELECT RELEASE_LOCK(%s)', $name));
        return $held = false;
    }
    return $held = $held || (string) $wpdb->get_var($wpdb->prepare('SELECT GET_LOCK(%s, %d)', $name, $seconds)) === '1';
}

/** REST, and with it the block editor: before the request reads the page. */
add_filter('rest_request_before_callbacks', 'bioco_docs_lock_rest', PHP_INT_MAX, 3);
function bioco_docs_lock_rest($response, $handler = null, $request = null) {
    if (is_wp_error($response) || !$request instanceof WP_REST_Request || in_array($request->get_method(), ['GET', 'HEAD', 'OPTIONS'], true)
        || !preg_match('#^/wp/v2/bioco-docs(/|$)#', strtolower($request->get_route()))) return $response;
    return bioco_docs_can_read() && !bioco_docs_lock() ? new WP_Error('bioco_docs_busy', BIOCO_DOCS_BUSY, ['status' => 409]) : $response;
}

/**
 * Everything else, such as quick edit and trash. WordPress has read the page before and
 * writes all of it back, so an import in between would be undone without notice.
 */
add_filter('wp_insert_post_data', 'bioco_docs_lock_save', PHP_INT_MAX, 4);
function bioco_docs_lock_save($data, $input = [], $raw = [], $update = false) {
    global $wpdb;
    if (($data['post_type'] ?? '') !== BIOCO_DOCS_TYPE || (!$update && $data['post_status'] === 'auto-draft')) return $data;
    if (!bioco_docs_lock()) wp_die(BIOCO_DOCS_BUSY, '', ['response' => 409]);
    $page_id = (int) ($input['ID'] ?? 0);
    if ($update && $page_id) {
        $columns = ['post_title', 'post_content', 'post_name', 'post_status', 'post_modified_gmt'];
        $read = get_post($page_id, ARRAY_A);
        $now = $wpdb->get_row($wpdb->prepare('SELECT ' . implode(', ', $columns) . " FROM {$wpdb->posts} WHERE ID = %d", $page_id), ARRAY_A);
        foreach ($columns as $column) {
            if ($read[$column] !== $now[$column]) wp_die('Die Seite wurde inzwischen geändert. Bitte neu laden und nochmals speichern.', '', ['response' => 409]);
        }
    }
    // The address was chosen before the lock.
    if ($data['post_name'] !== '' && in_array($data['post_status'], ['publish', 'private', 'future'], true)) {
        $data['post_name'] = wp_unique_post_slug($data['post_name'], $page_id, $data['post_status'], BIOCO_DOCS_TYPE, (int) $data['post_parent']);
    }
    return $data;
}
