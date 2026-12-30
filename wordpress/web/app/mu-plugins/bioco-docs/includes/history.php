<?php
/** Versions: complete, with person and date, and restorable including metadata. */

if (!defined('ABSPATH')) exit;

/** Name at the time of saving. It stays when the account is renamed or removed. */
const BIOCO_DOCS_VERSION_AUTHOR = '_bioco_doc_version_author';
/** Status at the time of saving. Makes trash and restore visible in the history. */
const BIOCO_DOCS_VERSION_STATUS = '_bioco_doc_version_status';

add_filter('wp_bioco_doc_revisions_to_keep', 'bioco_docs_keep_all_versions', PHP_INT_MAX);
function bioco_docs_keep_all_versions(): int {
    return -1;
}

/** WordPress saves a version on updates only. The first text needs one too. */
add_action('wp_after_insert_post', 'bioco_docs_first_version', 9, 3);
function bioco_docs_first_version($post_id, $post = null, $update = true): void {
    if (!$update && $post instanceof WP_Post && $post->post_type === BIOCO_DOCS_TYPE) wp_save_post_revision($post_id);
}

add_action('_wp_put_post_revision', 'bioco_docs_describe_version', 20, 2);
function bioco_docs_describe_version($version_id, $page_id = 0): void {
    if (get_post_type($page_id) !== BIOCO_DOCS_TYPE || wp_is_post_autosave($version_id)) return;
    $author = get_userdata((int) get_post($version_id)->post_author);
    // update_post_meta() would write to the page instead of the version.
    update_metadata('post', $version_id, BIOCO_DOCS_VERSION_AUTHOR, $author ? wp_slash($author->display_name) : '');
    update_metadata('post', $version_id, BIOCO_DOCS_VERSION_STATUS, get_post_status($page_id));
}

add_filter('wp_save_post_revision_post_has_changed', 'bioco_docs_status_is_a_change', 20, 3);
function bioco_docs_status_is_a_change($changed, $version = null, $post = null) {
    if ($changed || !$post instanceof WP_Post || $post->post_type !== BIOCO_DOCS_TYPE) return $changed;
    return get_metadata('post', $version->ID, BIOCO_DOCS_VERSION_STATUS, true) !== $post->post_status;
}

/**
 * On restore WordPress saves the new version first and brings back the metadata
 * afterwards. Complete that version, or save one if only metadata differed.
 */
add_action('wp_restore_post_revision', 'bioco_docs_complete_restore', 20, 2);
function bioco_docs_complete_restore($page_id, $restored_id = 0): void {
    if (get_post_type($page_id) !== BIOCO_DOCS_TYPE) return;
    $latest = bioco_docs_latest_version((int) $page_id);
    if ($latest && $latest->ID > $restored_id && $latest->post_modified_gmt === get_post($page_id)->post_modified_gmt
        && $latest->post_content === get_post($page_id)->post_content) {
        // The copy function of WordPress adds values, so clear the old ones first.
        foreach (wp_post_revision_meta_keys(BIOCO_DOCS_TYPE) as $key) delete_metadata('post', $latest->ID, $key);
        wp_save_revisioned_meta_fields($latest->ID, $page_id);
        return;
    }
    wp_save_post_revision($page_id);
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

add_filter('wp_prepare_revision_for_js', 'bioco_docs_name_version', 10, 3);
function bioco_docs_name_version($data, $version = null, $page = null) {
    if ($version instanceof WP_Post && $page instanceof WP_Post && $page->post_type === BIOCO_DOCS_TYPE
        && metadata_exists('post', $version->ID, BIOCO_DOCS_VERSION_AUTHOR)) {
        $data['author']['name'] = bioco_docs_version_author($version);
    }
    return $data;
}

/** Comparison: section, order, archive date and status beside title and text. */
add_filter('wp_get_revision_ui_diff', 'bioco_docs_compare_fields', 10, 3);
function bioco_docs_compare_fields($rows, $from = null, $to = null) {
    if (!$to instanceof WP_Post || !bioco_docs_page_id($to)) return $rows;
    foreach (bioco_docs_fields() + [BIOCO_DOCS_VERSION_STATUS => 'Status'] as $key => $label) {
        $diff = wp_text_diff(bioco_docs_version_value($from, $key), bioco_docs_version_value($to, $key), ['show_split_view' => true]);
        if ($diff) $rows[] = ['id' => $key, 'name' => $label, 'diff' => $diff];
    }
    return $rows;
}

function bioco_docs_version_value($version, string $key): string {
    if (!$version instanceof WP_Post) return '';
    $value = (string) get_metadata('post', $version->ID, $key, true);
    if ($key !== BIOCO_DOCS_VERSION_STATUS) return $value;
    return ['private' => 'Veröffentlicht', 'draft' => 'Entwurf', 'pending' => 'Entwurf', 'trash' => 'Im Papierkorb'][$value] ?? $value;
}
