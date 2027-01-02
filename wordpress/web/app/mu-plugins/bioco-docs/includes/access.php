<?php
/** Who may do what. Nothing here is stored: roles in the database stay as they are. */

if (!defined('ABSPATH')) exit;

/** The one check for reading. On the own host the account comes from its session, see host.php. */
function bioco_docs_can_read(): bool {
    return is_user_logged_in() && current_user_can('read_private_bioco_docs');
}

function bioco_docs_can_delete_forever(): bool {
    return current_user_can('manage_options');
}

/** Every account gets the capabilities of this post type and no others. */
add_filter('user_has_cap', 'bioco_docs_grant', 10, 4);
function bioco_docs_grant($capabilities, $required = [], $args = [], $user = null) {
    if (!$user instanceof WP_User || !$user->exists()) return $capabilities;
    return array_merge($capabilities, array_fill_keys(bioco_docs_capabilities(), true));
}

/** Documentation page that a post or one of its versions belongs to, or 0. */
function bioco_docs_page_id($post): int {
    $post = get_post($post);
    if ($post && in_array($post->post_type, ['revision', BIOCO_DOCS_UNFINISHED], true)) $post = get_post($post->post_parent);
    return $post && $post->post_type === BIOCO_DOCS_TYPE ? $post->ID : 0;
}

/**
 * Editing a page must not open arbitrary metadata that other plugins act on. Fields
 * registered for REST keep their own rule: the block editor sends all of them with
 * every save, for example footnotes and the change flag of Secure Custom Fields.
 */
add_filter('map_meta_cap', 'bioco_docs_limit_metadata', 10, 4);
function bioco_docs_limit_metadata($caps, $cap = '', $user_id = 0, $args = []) {
    if (!in_array($cap, ['add_post_meta', 'edit_post_meta', 'delete_post_meta'], true)
        || empty($args[0]) || !bioco_docs_page_id($args[0])) return $caps;
    $registered = get_registered_meta_keys('post', BIOCO_DOCS_TYPE) + get_registered_meta_keys('post');
    return empty($registered[$args[1] ?? '']['show_in_rest']) ? ['manage_options'] : $caps;
}

/**
 * REST: anonymous requests get the same answer for every page, existing or not.
 * Runs per request, therefore also inside batch and embedded requests.
 */
add_filter('rest_request_before_callbacks', 'bioco_docs_guard_rest', PHP_INT_MAX, 3);
function bioco_docs_guard_rest($response, $handler = null, $request = null) {
    if (!$request instanceof WP_REST_Request) return $response;
    $route = strtolower($request->get_route());
    if (preg_match('#^/wp/v2/(bioco-docs|types/bioco_doc)(/|$)#', $route)) {
        if (!bioco_docs_can_read()) {
            return new WP_Error('bioco_docs_login', 'Anmeldung erforderlich.', ['status' => 401]);
        }
        if ($request->get_method() === 'DELETE' && $request['force'] && !bioco_docs_can_delete_forever()) {
            return new WP_Error('bioco_docs_delete', 'Nur Administratoren löschen endgültig.', ['status' => 403]);
        }
    }
    // With a page as context WordPress would let its editors render any dynamic block.
    if (str_starts_with($route, '/wp/v2/block-renderer/') && $request['post_id']
        && bioco_docs_page_id((int) $request['post_id']) && !current_user_can('edit_posts')) {
        return new WP_Error('bioco_docs_block', 'Keine Berechtigung.', ['status' => 403]);
    }
    return $response;
}

add_filter('rest_post_dispatch', 'bioco_docs_rest_headers', 10, 3);
function bioco_docs_rest_headers($response, $server = null, $request = null) {
    if ($response instanceof WP_REST_Response && $request instanceof WP_REST_Request
        && str_starts_with(strtolower($request->get_route()), '/wp/v2/bioco-docs')) {
        $response->header('Cache-Control', 'private, no-store, no-cache, must-revalidate, max-age=0');
        $response->header('X-Robots-Tag', 'noindex, nofollow, noarchive');
    }
    return $response;
}

add_filter('rest_request_after_callbacks', 'bioco_docs_hide_type', PHP_INT_MAX, 3);
function bioco_docs_hide_type($response, $handler = null, $request = null) {
    if ($request instanceof WP_REST_Request && $request->get_route() === '/wp/v2/types'
        && $response instanceof WP_REST_Response && !bioco_docs_can_read()) {
        $types = $response->get_data();
        unset($types[BIOCO_DOCS_TYPE]);
        $response->set_data($types);
    }
    return $response;
}

/** Pages are private, so the default of WordPress ("publish") would list nothing. */
add_filter('rest_bioco_doc_collection_params', 'bioco_docs_list_private');
function bioco_docs_list_private($params) {
    if (isset($params['status'])) $params['status']['default'] = 'private';
    return $params;
}

/**
 * Permanent deletion: administrators only, never by a schedule, and never a single
 * version. WordPress reads any value except null as "stop, do not delete".
 */
add_filter('pre_delete_post', 'bioco_docs_guard_delete', PHP_INT_MAX, 2);
function bioco_docs_guard_delete($stop, $post = null) {
    static $deleting = [];
    if (!$post instanceof WP_Post || !($page_id = bioco_docs_page_id($post))) return $stop;
    if ($post->post_type !== BIOCO_DOCS_TYPE) {
        if (isset($deleting[$page_id]) || wp_is_post_autosave($post)) return $stop;
        // Left behind by an interrupted import, unless one is running just now.
        return $post->post_type === BIOCO_DOCS_UNFINISHED && bioco_docs_lock_page($post) ? $stop : false;
    }
    // The page may have become something else since WordPress selected it.
    if (!bioco_docs_lock_page($post)) return false;
    if ($post->post_status === 'auto-draft') {
        $deleting[$page_id] = true; // An interrupted import has versions already.
        return $stop;
    }
    if (!bioco_docs_can_delete_forever() || wp_doing_cron() || doing_action('wp_scheduled_delete')) return false;
    $deleting[$page_id] = true;
    return $stop;
}

add_filter('pre_trash_post', 'bioco_docs_guard_trash', PHP_INT_MAX, 2);
function bioco_docs_guard_trash($stop, $post = null) {
    return $post instanceof WP_Post && $post->post_type !== BIOCO_DOCS_TYPE && bioco_docs_page_id($post) ? false : $stop;
}

/** Back from the trash means visible again, not a draft. */
add_filter('wp_untrash_post_status', 'bioco_docs_untrash_status', 10, 3);
function bioco_docs_untrash_status($status, $post_id = 0, $previous = '') {
    return get_post_type($post_id) === BIOCO_DOCS_TYPE && $previous ? $previous : $status;
}

/** Read by `wp bioco verify --runtime`. @return string[] Reasons why pages could be public. */
function bioco_docs_exposure(): array {
    global $wpdb;
    $found = [];
    $type = get_post_type_object(BIOCO_DOCS_TYPE);
    if (!$type || $type->public || $type->publicly_queryable || !$type->exclude_from_search) {
        $found[] = 'Die Dokumentation ist nicht als geschützter Inhaltstyp registriert.';
    }
    $public = (int) $wpdb->get_var($wpdb->prepare(
        "SELECT COUNT(*) FROM {$wpdb->posts} WHERE post_type = %s AND post_status IN ('publish', 'future')", BIOCO_DOCS_TYPE));
    if ($public) $found[] = $public . ' Dokumentationsseite(n) sind öffentlich statt privat gespeichert.';
    $storage = bioco_docs_storage();
    if (is_wp_error($storage)) $found[] = $storage->get_error_message();
    return $found;
}
