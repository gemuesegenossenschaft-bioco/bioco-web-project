<?php
/** Versions: complete, with person and date, and restorable including metadata. */

if (!defined('ABSPATH')) exit;

/** Name at the time of saving. It stays when the account is renamed or removed. */
const BIOCO_DOCS_VERSION_AUTHOR = '_bioco_doc_version_author';
/** Status at the time of saving. Makes trash and restore visible in the history. */
const BIOCO_DOCS_VERSION_STATUS = '_bioco_doc_version_status';

/** Account number of the person. Not post_author, see bioco_docs_detach_version(). */
const BIOCO_DOCS_VERSION_USER = '_bioco_doc_version_user';

add_filter('wp_bioco_doc_revisions_to_keep', 'bioco_docs_keep_all_versions', PHP_INT_MAX);
function bioco_docs_keep_all_versions(): int {
    return -1;
}

/** WordPress saves a version on updates only. The first text needs one too. */
add_action('wp_after_insert_post', 'bioco_docs_first_version', 9, 3);
function bioco_docs_first_version($post_id, $post = null, $update = true): void {
    if (!$update && $post instanceof WP_Post && $post->post_type === BIOCO_DOCS_TYPE) wp_save_post_revision($post_id);
}

/**
 * Deleting an account also deletes the revisions with its post_author. Versions therefore
 * belong to nobody and name the person in their metadata. This holds without the plugin.
 * Autosaves keep the account, because WordPress finds them by it.
 */
add_filter('wp_insert_post_data', 'bioco_docs_detach_version', PHP_INT_MAX);
function bioco_docs_detach_version($data) {
    if (($data['post_type'] ?? '') === 'revision' && get_post_type((int) $data['post_parent']) === BIOCO_DOCS_TYPE
        && !str_contains($data['post_name'], '-autosave')) $data['post_author'] = 0;
    return $data;
}

add_action('_wp_put_post_revision', 'bioco_docs_describe_version', 20, 2);
function bioco_docs_describe_version($version_id, $page_id = 0): void {
    if (get_post_type($page_id) !== BIOCO_DOCS_TYPE || wp_is_post_autosave($version_id)) return;
    bioco_docs_name_person((int) $version_id, wp_get_current_user());
    update_metadata('post', $version_id, BIOCO_DOCS_VERSION_STATUS, get_post_status($page_id));
    bioco_docs_new_version((int) $page_id, (int) $version_id);
}

function bioco_docs_name_person(int $version_id, WP_User $person): void {
    // update_post_meta() would write to the page instead of the version.
    update_metadata('post', $version_id, BIOCO_DOCS_VERSION_AUTHOR, wp_slash((string) $person->display_name));
    update_metadata('post', $version_id, BIOCO_DOCS_VERSION_USER, $person->ID);
}

/** Version saved by the update of a page that is running or has just finished, or 0. */
function bioco_docs_new_version(int $page_id, ?int $version_id = null): int {
    static $new = [];
    if ($version_id !== null) $new[$page_id] = $version_id;
    return $new[$page_id] ?? 0;
}

/**
 * WordPress writes automatic saves of an own draft into the page and saves no version. Keep
 * that text before the next update replaces it. Only the author of a draft can do this.
 */
add_action('pre_post_update', 'bioco_docs_begin_update');
function bioco_docs_begin_update($post_id): void {
    $page = get_post($post_id);
    if (!$page || $page->post_type !== BIOCO_DOCS_TYPE) return;
    $version_id = wp_save_post_revision($post_id);
    if (is_int($version_id) && $version_id) {
        bioco_docs_name_person($version_id, new WP_User($page->post_status === 'draft' ? (int) $page->post_author : 0));
    }
    bioco_docs_new_version((int) $post_id, 0);
}

/**
 * WordPress collapses whitespace before it compares, and takes a field that was never set
 * for a change. Compare what is stored instead: title, text, fields and status.
 */
add_filter('wp_save_post_revision_post_has_changed', 'bioco_docs_has_changed', 20, 3);
function bioco_docs_has_changed($changed, $version = null, $post = null) {
    if (!$version instanceof WP_Post || !$post instanceof WP_Post || $post->post_type !== BIOCO_DOCS_TYPE) return $changed;
    foreach (array_keys(_wp_post_revision_fields($post)) as $field) {
        if (bioco_docs_lines((string) $post->$field) !== bioco_docs_lines((string) $version->$field)) return true;
    }
    foreach (wp_post_revision_meta_keys(BIOCO_DOCS_TYPE) as $key) {
        if (bioco_docs_stored_field($post->ID, $post->ID, $key) !== bioco_docs_stored_field($version->ID, $post->ID, $key)) return true;
    }
    return get_metadata('post', $version->ID, BIOCO_DOCS_VERSION_STATUS, true) !== $post->post_status;
}

/** Browsers send line ends as CRLF, the block editor as LF. That alone is no change. */
function bioco_docs_lines(string $text): array {
    return explode("\n", str_replace("\r\n", "\n", $text));
}

/** Values of a field, where a missing one counts as its default and an empty one as none. */
function bioco_docs_stored_field(int $id, int $page_id, string $key): array {
    $values = get_metadata_raw('post', $id, $key) ?? get_metadata_default('post', $page_id, $key);
    return array_values(array_filter(array_map(static fn($value) => (string) maybe_serialize($value), (array) $values), 'strlen'));
}

/**
 * On restore WordPress updates the page, saves a version if it sees a change, and brings
 * back the metadata afterwards. Complete exactly that version, or save one if there is
 * none. Older versions never change.
 */
add_action('wp_restore_post_revision', 'bioco_docs_complete_restore', 20);
function bioco_docs_complete_restore($page_id): void {
    if (get_post_type($page_id) !== BIOCO_DOCS_TYPE) return;
    $version_id = bioco_docs_new_version((int) $page_id);
    if (!$version_id) {
        _wp_put_post_revision($page_id);
        return;
    }
    // The copy function of WordPress adds values, so clear the old ones first.
    foreach (wp_post_revision_meta_keys(BIOCO_DOCS_TYPE) as $key) delete_metadata('post', $version_id, $key);
    wp_save_revisioned_meta_fields($version_id, $page_id);
}

/**
 * WordPress sorts versions by local time, which runs backwards for an hour in autumn. Its
 * own functions switch these filters off, so they are switched on for this query.
 */
add_action('pre_get_posts', 'bioco_docs_sort_versions');
function bioco_docs_sort_versions($query): void {
    if ($query instanceof WP_Query && $query->get('post_type') === 'revision' && bioco_docs_page_id((int) $query->get('post_parent'))) {
        $query->set('bioco_docs_utc', true);
        $query->set('suppress_filters', false);
    }
}
add_filter('posts_orderby', 'bioco_docs_order_by_utc', PHP_INT_MAX, 2);
function bioco_docs_order_by_utc($order, $query = null) {
    global $wpdb;
    return $query instanceof WP_Query && $query->get('bioco_docs_utc') ? str_replace("{$wpdb->posts}.post_date ", "{$wpdb->posts}.post_date_gmt ", $order) : $order;
}

/** Autosaves carry no version status and are therefore skipped. */
function bioco_docs_latest_version(int $page_id): ?WP_Post {
    return get_posts([
        'post_type' => 'revision', 'post_status' => 'inherit', 'post_parent' => $page_id, 'numberposts' => 1,
        'orderby' => ['date' => 'DESC', 'ID' => 'DESC'], 'meta_key' => BIOCO_DOCS_VERSION_STATUS,
    ])[0] ?? null;
}

function bioco_docs_version_author(WP_Post $version): string {
    return (string) get_metadata('post', $version->ID, BIOCO_DOCS_VERSION_AUTHOR, true) ?: 'Unbekannt';
}

function bioco_docs_version_user(WP_Post $version): int {
    return (int) $version->post_author ?: (int) get_metadata('post', $version->ID, BIOCO_DOCS_VERSION_USER, true);
}

add_filter('wp_prepare_revision_for_js', 'bioco_docs_name_version', 10, 3);
function bioco_docs_name_version($data, $version = null, $page = null) {
    if ($version instanceof WP_Post && $page instanceof WP_Post && $page->post_type === BIOCO_DOCS_TYPE
        && metadata_exists('post', $version->ID, BIOCO_DOCS_VERSION_AUTHOR)) {
        $user_id = bioco_docs_version_user($version);
        $data['author'] = ['id' => $user_id, 'avatar' => get_option('show_avatars') ? get_avatar($user_id, 32) : '', 'name' => bioco_docs_version_author($version)];
    }
    return $data;
}

add_filter('rest_prepare_revision', 'bioco_docs_rest_version', 10, 3);
function bioco_docs_rest_version($response, $version = null, $request = null) {
    if (!$response instanceof WP_REST_Response || !$version instanceof WP_Post || !bioco_docs_page_id($version)) return $response;
    if (isset($response->data['author'])) $response->data['author'] = bioco_docs_version_user($version);
    // WordPress 6.9 knows only the whole field here, and rest.php leaves that out.
    if ($request instanceof WP_REST_Request && $request['context'] === 'edit') $response->data['content'] ??= ['raw' => $version->post_content];
    return $response;
}

/** Comparison: section, order, archive date and status beside title and text. */
add_filter('wp_get_revision_ui_diff', 'bioco_docs_compare_fields', 10, 3);
function bioco_docs_compare_fields($rows, $from = null, $to = null) {
    if (!$to instanceof WP_Post || !bioco_docs_page_id($to)) return $rows;
    $rows = array_column((array) $rows, null, 'id');
    $texts = [];
    foreach (_wp_post_revision_fields($to) as $field => $label) {
        // The comparison of WordPress hides whitespace, for example the indentation of code.
        $diff = bioco_docs_compare_text($from instanceof WP_Post ? $from->$field : '', $to->$field);
        if ($diff !== '') $texts[$field] = ['id' => $field, 'name' => $label, 'diff' => $diff];
        elseif (isset($rows[$field])) $texts[$field] = $rows[$field];
    }
    $rows = array_values($texts + $rows);
    foreach (bioco_docs_fields() + [BIOCO_DOCS_VERSION_STATUS => 'Status'] as $key => $label) {
        $diff = wp_text_diff(bioco_docs_version_value($from, $key), bioco_docs_version_value($to, $key), ['show_split_view' => true]);
        if ($diff) $rows[] = ['id' => $key, 'name' => $label, 'diff' => $diff];
    }
    return $rows;
}

/** Like wp_text_diff(), but with whitespace as stored. */
function bioco_docs_compare_text(string $from, string $to): string {
    if (!class_exists('WP_Text_Diff_Renderer_Table', false)) require ABSPATH . WPINC . '/wp-diff.php';
    $renderer = new WP_Text_Diff_Renderer_Table(['show_split_view' => true]);
    $diff = $renderer->render(new Text_Diff(bioco_docs_lines($from), bioco_docs_lines($to)));
    return $diff ? "<table class='diff is-split-view'><tbody>$diff</tbody></table>" : '';
}

function bioco_docs_version_value($version, string $key): string {
    if (!$version instanceof WP_Post) return '';
    $value = (string) get_metadata('post', $version->ID, $key, true);
    if ($key !== BIOCO_DOCS_VERSION_STATUS) return $value;
    return ['private' => 'Veröffentlicht', 'draft' => 'Entwurf', 'pending' => 'Entwurf', 'trash' => 'Im Papierkorb'][$value] ?? $value;
}
