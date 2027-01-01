<?php
/** Versions taken over from Git: original date, name and commit in the history of WordPress. */

if (!defined('ABSPATH')) exit;

const BIOCO_DOCS_VERSION_COMMIT = '_bioco_doc_version_commit';
/** Original date in UTC. The date of the version itself only has to give the right order. */
const BIOCO_DOCS_VERSION_DATE = '_bioco_doc_version_date';
/** "<position>:<hash of the source text>". */
const BIOCO_DOCS_VERSION_GIT = '_bioco_doc_version_git';
/** Written by the import. Every other version of an imported page is an edit by a person. */
const BIOCO_DOCS_VERSION_IMPORTED = '_bioco_doc_version_imported';
/**
 * Type of a version that is not complete yet. It is not registered on purpose: WordPress has no
 * view, REST route, search or export for such a row, also without this plugin. As an automatic
 * draft WordPress removes it after a week.
 */
const BIOCO_DOCS_UNFINISHED = 'bioco_doc_unfinished';

/** @return array<int, string> Hash of the source text by position in the Git history. */
function bioco_docs_git_versions(int $page_id): array {
    global $wpdb;
    $found = [];
    foreach ($wpdb->get_col($wpdb->prepare(
        "SELECT m.meta_value FROM {$wpdb->posts} r JOIN {$wpdb->postmeta} m ON m.post_id = r.ID AND m.meta_key = %s
         WHERE r.post_parent = %d AND r.post_type = 'revision' AND r.post_status = 'inherit'", BIOCO_DOCS_VERSION_GIT, $page_id)) as $value) {
        [$position, $hash] = explode(':', $value, 2);
        $found[(int) $position] = $hash;
    }
    ksort($found);
    return $found;
}

/**
 * Saves one version of a page with a given text and date, or completes the one that an
 * interrupted import left behind. Every date is used once per page, see import.php. The row is
 * written directly: filters for saving belong to the present and must not change old texts.
 * It becomes a version of WordPress only after everything is read back.
 *
 * @param array $version title, content, gmt, meta (all metadata of the version)
 */
function bioco_docs_put_version(int $page_id, array $version): void {
    global $wpdb;
    $row = bioco_docs_version_row($page_id, $version);
    $version_id = bioco_docs_find_version($row);
    if (!$version_id) {
        $wpdb->insert($wpdb->posts, $row
            + ['to_ping' => '', 'pinged' => '', 'post_content_filtered' => '', 'comment_status' => 'closed', 'ping_status' => 'closed']);
        $inserted = (int) $wpdb->insert_id;
        clean_post_cache($inserted);
        $version_id = bioco_docs_find_version($row);
        if (!$version_id) {
            // Stored differently or not at all. Remove it, so that a repetition starts again.
            if ($inserted) $wpdb->delete($wpdb->posts, ['ID' => $inserted, 'post_parent' => $page_id, 'post_type' => BIOCO_DOCS_UNFINISHED]);
            throw new RuntimeException('Eine Fassung konnte nicht gespeichert werden.');
        }
    }
    foreach ($version['meta'] as $key => $value) bioco_docs_import_write_meta($version_id, $key, $value);
    bioco_docs_import_write_meta($version_id, BIOCO_DOCS_VERSION_IMPORTED, '1');
    $finished = ['post_type' => 'revision', 'post_status' => 'inherit'];
    $wpdb->update($wpdb->posts, $finished, ['ID' => $version_id]);
    clean_post_cache($version_id);
    if (bioco_docs_find_version($finished + $row) !== $version_id) {
        $wpdb->update($wpdb->posts, array_intersect_key($row, $finished), ['ID' => $version_id]);
        clean_post_cache($version_id);
        throw new RuntimeException('Eine Fassung konnte nicht abgeschlossen werden.');
    }
}

/** Rows of an interrupted import that no version needs any more. */
add_action('before_delete_post', 'bioco_docs_remove_unfinished');
function bioco_docs_remove_unfinished($page_id): void {
    global $wpdb;
    if (get_post_type($page_id) !== BIOCO_DOCS_TYPE) return;
    foreach ($wpdb->get_col($wpdb->prepare(
        "SELECT ID FROM {$wpdb->posts} WHERE post_parent = %d AND post_type = %s", $page_id, BIOCO_DOCS_UNFINISHED)) as $id) wp_delete_post((int) $id, true);
}

function bioco_docs_version_row(int $page_id, array $version): array {
    $local = get_date_from_gmt($version['gmt']);
    return ['post_parent' => $page_id, 'post_type' => BIOCO_DOCS_UNFINISHED, 'post_status' => 'auto-draft', 'post_name' => $page_id . '-revision-v1',
        'post_title' => $version['title'], 'post_content' => $version['content'], 'post_excerpt' => '', 'post_author' => 0,
        'post_date' => $local, 'post_date_gmt' => $version['gmt'], 'post_modified' => $local, 'post_modified_gmt' => $version['gmt']];
}

/** Version whose row has exactly these values, or 0. */
function bioco_docs_find_version(array $row): int {
    global $wpdb;
    return (int) $wpdb->get_var($wpdb->prepare("SELECT ID FROM {$wpdb->posts} WHERE post_parent = %d AND "
        . implode(' AND ', array_map(static fn($name) => "BINARY $name = %s", array_keys($row))) . ' LIMIT 1', $row['post_parent'], ...array_values($row)));
}

/** Whether a person has saved an imported page, also if it looks the same again. */
function bioco_docs_edited_since_import(int $page_id): bool {
    global $wpdb;
    return (bool) $wpdb->get_var($wpdb->prepare(
        "SELECT r.ID FROM {$wpdb->posts} r LEFT JOIN {$wpdb->postmeta} m ON m.post_id = r.ID AND m.meta_key = %s
         WHERE r.post_parent = %d AND r.post_type = 'revision' AND r.post_status = 'inherit' AND r.post_name = %s AND m.meta_id IS NULL LIMIT 1",
        BIOCO_DOCS_VERSION_IMPORTED, $page_id, $page_id . '-revision-v1'));
}

add_filter('wp_prepare_revision_for_js', 'bioco_docs_show_git_version', 20, 3);
function bioco_docs_show_git_version($data, $version = null, $page = null) {
    if (!$version instanceof WP_Post || !$page instanceof WP_Post || $page->post_type !== BIOCO_DOCS_TYPE) return $data;
    $commit = (string) get_metadata('post', $version->ID, BIOCO_DOCS_VERSION_COMMIT, true);
    if ($commit === '') return $data;
    $data['author']['name'] .= ' (Git ' . substr($commit, 0, 7) . ')';
    $gmt = (string) get_metadata('post', $version->ID, BIOCO_DOCS_VERSION_DATE, true);
    $local = strtotime(get_date_from_gmt($gmt));
    $data['date'] = date_i18n(__('M j, Y @ H:i'), $local);
    $data['dateShort'] = date_i18n(_x('j M Y @ H:i', 'revision date short format'), $local);
    $data['timeAgo'] = sprintf(__('%s ago'), human_time_diff(strtotime($gmt . ' +0000')));
    return $data;
}

add_filter('wp_get_revision_ui_diff', 'bioco_docs_compare_commits', 20, 3);
function bioco_docs_compare_commits($rows, $from = null, $to = null) {
    if (!$to instanceof WP_Post || !bioco_docs_page_id($to)) return $rows;
    $commit = static fn($version) => $version instanceof WP_Post ? (string) get_metadata('post', $version->ID, BIOCO_DOCS_VERSION_COMMIT, true) : '';
    $diff = wp_text_diff($commit($from), $commit($to), ['show_split_view' => true]);
    if ($diff) $rows[] = ['id' => BIOCO_DOCS_VERSION_COMMIT, 'name' => 'Git-Commit', 'diff' => $diff];
    return $rows;
}
