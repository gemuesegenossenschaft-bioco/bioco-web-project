<?php
/** The standard block editor and the page list in the administration. */

if (!defined('ABSPATH')) exit;

/** Blocks a page may contain. Also applied when showing it, see bioco_docs_content(). */
function bioco_docs_blocks(): array {
    return array_map(static fn($name) => 'core/' . $name, [
        'paragraph', 'heading', 'list', 'list-item', 'quote', 'table', 'code', 'preformatted', 'separator', 'spacer',
        'group', 'columns', 'column', 'buttons', 'button', 'details', 'image', 'gallery', 'file', 'html', 'footnotes',
    ]);
}

add_filter('allowed_block_types_all', 'bioco_docs_allowed_blocks', PHP_INT_MAX, 2);
function bioco_docs_allowed_blocks($allowed, $context = null) {
    return ($context->post->post_type ?? '') === BIOCO_DOCS_TYPE ? bioco_docs_blocks() : $allowed;
}

/** Divi can switch the site to the classic editor. The documentation keeps the block editor. */
add_filter('use_block_editor_for_post_type', 'bioco_docs_use_block_editor', PHP_INT_MAX, 2);
function bioco_docs_use_block_editor($use, $type = '') {
    return $type === BIOCO_DOCS_TYPE ? true : $use;
}
add_filter('use_block_editor_for_post', 'bioco_docs_use_block_editor_for_page', PHP_INT_MAX, 2);
function bioco_docs_use_block_editor_for_page($use, $post = null) {
    return $post instanceof WP_Post && $post->post_type === BIOCO_DOCS_TYPE ? true : $use;
}

add_filter('et_builder_post_types', 'bioco_docs_without_divi', PHP_INT_MAX);
add_filter('et_builder_third_party_post_types', 'bioco_docs_without_divi', PHP_INT_MAX);
add_filter('et_builder_enabled_builder_post_types', 'bioco_docs_without_divi', PHP_INT_MAX);
function bioco_docs_without_divi($types) {
    return is_array($types) ? array_values(array_diff($types, [BIOCO_DOCS_TYPE])) : $types;
}

add_action('enqueue_block_editor_assets', 'bioco_docs_editor_panel');
function bioco_docs_editor_panel(): void {
    $screen = function_exists('get_current_screen') ? get_current_screen() : null;
    if (!$screen || $screen->post_type !== BIOCO_DOCS_TYPE) return;
    $script = dirname(__DIR__) . '/assets/editor.js';
    wp_enqueue_script('bioco-docs-editor', plugins_url('assets/editor.js', __DIR__),
        ['wp-components', 'wp-core-data', 'wp-data', 'wp-editor', 'wp-element', 'wp-plugins'], (string) filemtime($script), true);
    $pages = array_filter(bioco_docs_pages(), static fn($page) => bioco_docs_archived($page) === '');
    $sections = array_diff(array_keys(bioco_docs_by_section(bioco_docs_pages())), ['Allgemein', 'Archiv']);
    wp_add_inline_script('bioco-docs-editor', 'window.biocoDocs = ' . wp_json_encode([
        'type' => BIOCO_DOCS_TYPE,
        'today' => wp_date('Y-m-d'),
        'sections' => array_values(array_unique(array_merge(['Redaktion', 'Administration'], $sections))),
        'pages' => array_values(array_map(static fn($page) => ['id' => $page->ID, 'value' => $page->post_name, 'label' => bioco_docs_title($page)], $pages)),
        'readUrl' => bioco_docs_url('', ['seite' => '']),
    ], JSON_HEX_TAG | JSON_HEX_AMP) . ';', 'before');
}

add_filter('post_row_actions', 'bioco_docs_row_actions', PHP_INT_MAX, 2);
function bioco_docs_row_actions($actions, $post = null) {
    if (!$post instanceof WP_Post || $post->post_type !== BIOCO_DOCS_TYPE) return $actions;
    if (!bioco_docs_can_delete_forever()) unset($actions['delete']);
    if ($post->post_status === 'trash') return $actions;
    return ['bioco_docs_read' => '<a href="' . esc_url(bioco_docs_page_url($post)) . '">Lesen</a>'] + $actions;
}

add_filter('bulk_actions-edit-bioco_doc', 'bioco_docs_bulk_actions', PHP_INT_MAX);
function bioco_docs_bulk_actions($actions) {
    if (!bioco_docs_can_delete_forever()) unset($actions['delete']);
    return $actions;
}

add_filter('display_post_states', 'bioco_docs_states', PHP_INT_MAX, 2);
function bioco_docs_states($states, $post = null) {
    if (!$post instanceof WP_Post || $post->post_type !== BIOCO_DOCS_TYPE) return $states;
    unset($states['private']);
    if (bioco_docs_archived($post) !== '') $states['bioco_docs_archived'] = 'Archiv';
    return $states;
}
