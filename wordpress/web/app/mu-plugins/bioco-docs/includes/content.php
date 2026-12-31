<?php
/** The documentation page: post type, versioned metadata and stored status. */

if (!defined('ABSPATH')) exit;

/** Everything except the title and text that belongs to a version. Label by meta key. */
function bioco_docs_fields(): array {
    return [
        '_bioco_doc_section' => 'Bereich',
        '_bioco_doc_order' => 'Reihenfolge',
        '_bioco_doc_archived' => 'Archiviert seit',
        '_bioco_doc_successor' => 'Nachfolgeseite',
    ];
}

function bioco_docs_capabilities(): array {
    return [
        'edit_bioco_docs', 'edit_others_bioco_docs', 'edit_published_bioco_docs', 'edit_private_bioco_docs',
        'publish_bioco_docs', 'read_private_bioco_docs',
        'delete_bioco_docs', 'delete_others_bioco_docs', 'delete_published_bioco_docs', 'delete_private_bioco_docs',
    ];
}

add_action('init', 'bioco_docs_register');
function bioco_docs_register(): void {
    // Extends classes of WordPress. If they are missing, the type simply has no REST route.
    if (class_exists('WP_REST_Posts_Controller')) require_once __DIR__ . '/rest.php';
    register_post_type(BIOCO_DOCS_TYPE, [
        'labels' => [
            'name' => 'Dokumentation',
            'singular_name' => 'Dokumentationsseite',
            'menu_name' => 'Dokumentation',
            'add_new' => 'Neue Seite',
            'add_new_item' => 'Neue Dokumentationsseite',
            'edit_item' => 'Dokumentationsseite bearbeiten',
            'new_item' => 'Neue Dokumentationsseite',
            'search_items' => 'Dokumentation durchsuchen',
            'not_found' => 'Keine Dokumentationsseiten gefunden',
            'not_found_in_trash' => 'Keine Dokumentationsseiten im Papierkorb',
            'all_items' => 'Alle Seiten',
            // Pages are stored as private, so the editor shows the "privately" text.
            'item_published' => 'Seite veröffentlicht. Alle angemeldeten Konten sehen sie.',
            'item_published_privately' => 'Seite veröffentlicht. Alle angemeldeten Konten sehen sie.',
            'item_updated' => 'Seite gespeichert.',
        ],
        'public' => false,
        'show_ui' => true,
        'show_in_admin_bar' => true,
        'show_in_rest' => true,
        'rest_base' => 'bioco-docs',
        'rest_controller_class' => 'Bioco_Docs_REST_Pages',
        'revisions_rest_controller_class' => 'Bioco_Docs_REST_Versions',
        'menu_icon' => 'dashicons-book',
        'menu_position' => 3,
        // REST needs custom-fields for registered metadata. No author support:
        // the versions name the person, and nobody may set that by hand.
        'supports' => ['title', 'editor', 'revisions', 'custom-fields'],
        'has_archive' => false,
        'rewrite' => false,
        'query_var' => false,
        // The export contains former addresses and names of accounts. Without an account only
        // WP-CLI and cron can export.
        'can_export' => !is_user_logged_in() || current_user_can('manage_options'),
        'delete_with_user' => false,
        'capability_type' => ['bioco_doc', 'bioco_docs'],
        'map_meta_cap' => true,
    ]);
    foreach (array_keys(bioco_docs_fields()) as $key) {
        $order = $key === '_bioco_doc_order';
        register_post_meta(BIOCO_DOCS_TYPE, $key, [
            'type' => $order ? 'integer' : 'string',
            'single' => true,
            'default' => $order ? 0 : '',
            'show_in_rest' => true,
            'revisions_enabled' => true,
            'sanitize_callback' => ['_bioco_doc_order' => 'bioco_docs_integer', '_bioco_doc_archived' => 'bioco_docs_date', '_bioco_doc_successor' => 'bioco_docs_slug'][$key] ?? 'sanitize_text_field',
            'auth_callback' => 'bioco_docs_can_edit_field',
        ]);
    }
}

function bioco_docs_integer($value): int {
    return is_numeric($value) ? (int) $value : 0;
}

function bioco_docs_slug($value): string {
    return is_string($value) ? sanitize_title($value) : '';
}

/** YYYY-MM-DD, or empty for a page that is not archived. */
function bioco_docs_date($value): string {
    $value = is_string($value) ? $value : '';
    return preg_match('/^(\d{4})-(\d{2})-(\d{2})$/', $value, $m) && checkdate((int) $m[2], (int) $m[3], (int) $m[1]) ? $value : '';
}

function bioco_docs_can_edit_field($allowed, $key, $post_id, $user_id): bool {
    return user_can($user_id, 'edit_post', $post_id);
}

/**
 * Published pages are stored as private. WordPress and every plugin then treat them
 * as not public by themselves, even while this plugin is missing after a rollback.
 */
add_filter('wp_insert_post_data', 'bioco_docs_store_private', PHP_INT_MAX);
function bioco_docs_store_private($data) {
    if (($data['post_type'] ?? '') !== BIOCO_DOCS_TYPE) return $data;
    if (in_array($data['post_status'], ['publish', 'future'], true)) $data['post_status'] = 'private';
    // WordPress deletes automatic drafts after seven days. Text must not be lost that way.
    if ($data['post_status'] === 'auto-draft' && trim($data['post_content']) !== '') $data['post_status'] = 'draft';
    return array_merge($data, ['post_password' => '', 'comment_status' => 'closed', 'ping_status' => 'closed']);
}

/**
 * The scheduled cleanup of WordPress selects trashed posts by this time. Without it the
 * trash of the documentation is kept, even while this plugin is missing after a rollback.
 */
add_filter('add_post_metadata', 'bioco_docs_without_trash_time', PHP_INT_MAX, 3);
function bioco_docs_without_trash_time($stop, $post_id = 0, $key = '') {
    return $key === '_wp_trash_meta_time' && get_post_type($post_id) === BIOCO_DOCS_TYPE ? false : $stop;
}

add_filter('private_title_format', 'bioco_docs_plain_title', 10, 2);
function bioco_docs_plain_title($format, $post = null) {
    return $post && get_post_type($post) === BIOCO_DOCS_TYPE ? '%s' : $format;
}

/** @return WP_Post[] All readable pages in reading order. */
function bioco_docs_pages(string $search = ''): array {
    $query = new WP_Query([
        'post_type' => BIOCO_DOCS_TYPE, 'post_status' => 'private', 'posts_per_page' => -1,
        'no_found_rows' => true, 'orderby' => 'title', 'order' => 'ASC', 's' => $search,
    ]);
    $pages = $query->posts;
    usort($pages, static fn($a, $b) => [bioco_docs_order($a), mb_strtolower($a->post_title)]
        <=> [bioco_docs_order($b), mb_strtolower($b->post_title)]);
    return $pages;
}

function bioco_docs_order(WP_Post $page): int {
    return (int) get_post_meta($page->ID, '_bioco_doc_order', true);
}

function bioco_docs_archived(WP_Post $page): string {
    return (string) get_post_meta($page->ID, '_bioco_doc_archived', true);
}

add_filter('rest_pre_insert_bioco_doc', 'bioco_docs_refuse_own_successor', 10, 2);
function bioco_docs_refuse_own_successor($page, $request = null) {
    $successor = $request instanceof WP_REST_Request ? $request->get_param('meta')['_bioco_doc_successor'] ?? '' : '';
    if (is_wp_error($page) || !is_string($successor) || $successor === '') return $page;
    $slug = $page->post_name ?? (string) get_post_field('post_name', (int) ($page->ID ?? 0));
    return bioco_docs_slug($successor) === sanitize_title($slug) ? new WP_Error('bioco_docs_successor', 'Eine Seite kann nicht ihre eigene Nachfolgeseite sein.', ['status' => 400]) : $page;
}

/** Page that replaces an archived one. Stored as its address, so it may also follow later. */
function bioco_docs_successor(WP_Post $page): ?WP_Post {
    $slug = (string) get_post_meta($page->ID, '_bioco_doc_successor', true);
    return $slug === '' || $slug === $page->post_name ? null : bioco_docs_find($slug);
}

/** Section of a page. Archived pages leave their section, and it comes back with them. */
function bioco_docs_section(WP_Post $page): string {
    if (bioco_docs_archived($page) !== '') return 'Archiv';
    return (string) get_post_meta($page->ID, '_bioco_doc_section', true) ?: 'Allgemein';
}

/** @return array<string, WP_Post[]> Pages by section: known sections first, archive last. */
function bioco_docs_by_section(array $pages): array {
    $sections = [];
    foreach ($pages as $page) $sections[bioco_docs_section($page)][] = $page;
    $rank = static fn($name) => ['Allgemein' => 0, 'Redaktion' => 1, 'Administration' => 2, 'Archiv' => 4][$name] ?? 3;
    uksort($sections, static fn($a, $b) => [$rank($a), mb_strtolower($a)] <=> [$rank($b), mb_strtolower($b)]);
    return $sections;
}
