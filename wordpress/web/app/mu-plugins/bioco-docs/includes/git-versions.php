<?php
/** Versions taken over from Git: original date, name and commit in the history of WordPress. */

if (!defined('ABSPATH')) exit;

const BIOCO_DOCS_VERSION_COMMIT = '_bioco_doc_version_commit';
/** Original date in UTC. The date of the version itself only has to give the right order. */
const BIOCO_DOCS_VERSION_DATE = '_bioco_doc_version_date';
/** "<position>:<hash of the source text>". */
const BIOCO_DOCS_VERSION_GIT = '_bioco_doc_version_git';
/** Written last, after everything else of an imported version has been read back. */
const BIOCO_DOCS_VERSION_COMPLETE = '_bioco_doc_version_complete';

/** @return array<int, string> Hash of the source text by position in the Git history. */
function bioco_docs_git_versions(int $page_id): array {
    global $wpdb;
    $found = [];
    foreach ($wpdb->get_col($wpdb->prepare(
        "SELECT m.meta_value FROM {$wpdb->posts} r JOIN {$wpdb->postmeta} m ON m.post_id = r.ID AND m.meta_key = %s
         JOIN {$wpdb->postmeta} c ON c.post_id = r.ID AND c.meta_key = %s
         WHERE r.post_parent = %d AND r.post_type = 'revision'", BIOCO_DOCS_VERSION_GIT, BIOCO_DOCS_VERSION_COMPLETE, $page_id)) as $value) {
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
 *
 * @param array $version title, content, gmt, meta (all metadata of the version)
 */
function bioco_docs_put_version(int $page_id, array $version): void {
    global $wpdb;
    $version_id = bioco_docs_incomplete_version($page_id, $version);
    if (!$version_id) {
        $wpdb->insert($wpdb->posts, bioco_docs_version_row($page_id, $version)
            + ['to_ping' => '', 'pinged' => '', 'post_content_filtered' => '', 'comment_status' => 'closed', 'ping_status' => 'closed']);
        $inserted = (int) $wpdb->insert_id;
        clean_post_cache($inserted);
        $version_id = bioco_docs_incomplete_version($page_id, $version);
        if (!$version_id) {
            // Stored differently or not at all. Remove it, so that a repetition starts again.
            if ($inserted) $wpdb->delete($wpdb->posts, ['ID' => $inserted, 'post_parent' => $page_id, 'post_type' => 'revision']);
            throw new RuntimeException('Eine Fassung konnte nicht gespeichert werden.');
        }
    }
    foreach ($version['meta'] as $key => $value) bioco_docs_import_write_meta($version_id, $key, $value);
    bioco_docs_import_write_meta($version_id, BIOCO_DOCS_VERSION_COMPLETE, '1');
}

function bioco_docs_version_row(int $page_id, array $version): array {
    $local = get_date_from_gmt($version['gmt']);
    return ['post_parent' => $page_id, 'post_type' => 'revision', 'post_status' => 'inherit', 'post_name' => $page_id . '-revision-v1',
        'post_title' => $version['title'], 'post_content' => $version['content'], 'post_excerpt' => '', 'post_author' => 0,
        'post_date' => $local, 'post_date_gmt' => $version['gmt'], 'post_modified' => $local, 'post_modified_gmt' => $version['gmt']];
}

/** Version without the mark whose row has exactly these values, or 0. */
function bioco_docs_incomplete_version(int $page_id, array $version): int {
    global $wpdb;
    $row = bioco_docs_version_row($page_id, $version);
    return (int) $wpdb->get_var($wpdb->prepare(
        "SELECT r.ID FROM {$wpdb->posts} r LEFT JOIN {$wpdb->postmeta} m ON m.post_id = r.ID AND m.meta_key = %s
         WHERE m.meta_id IS NULL AND r.post_parent = %d AND " . implode(' AND ', array_map(static fn($name) => "BINARY r.$name = %s", array_keys($row))) . ' LIMIT 1',
        BIOCO_DOCS_VERSION_COMPLETE, $page_id, ...array_values($row)));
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
