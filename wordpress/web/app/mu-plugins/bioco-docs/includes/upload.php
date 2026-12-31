<?php
/**
 * Files in the block editor and in the administration. The editor asks WordPress for
 * attachments; assets/files.js leads these requests to the routes below. No account gets
 * upload rights, and the media library stays out of reach.
 */

if (!defined('ABSPATH')) exit;

add_action('rest_api_init', 'bioco_docs_file_routes');
function bioco_docs_file_routes(): void {
    // The editor reads from the allowed methods whether it may offer an upload.
    $common = ['permission_callback' => 'bioco_docs_file_permission', 'show_in_index' => false];
    register_rest_route('bioco-docs/v1', '/files', [
        ['methods' => 'GET', 'callback' => 'bioco_docs_rest_files'] + $common,
        ['methods' => 'POST', 'callback' => 'bioco_docs_rest_upload'] + $common,
    ]);
    register_rest_route('bioco-docs/v1', '/files/(?P<id>\d+)', [
        ['methods' => 'GET', 'callback' => 'bioco_docs_rest_file'] + $common,
    ]);
}

function bioco_docs_file_permission() {
    return bioco_docs_can_read() ?: new WP_Error('bioco_docs_login', 'Anmeldung erforderlich.', ['status' => 401]);
}

function bioco_docs_rest_upload(WP_REST_Request $request) {
    $page_id = (int) $request['post'];
    if (get_post_type($page_id) !== BIOCO_DOCS_TYPE || !current_user_can('edit_post', $page_id)) {
        return new WP_Error('bioco_docs_file_page', 'Dateien gehören zu einer Seite der Dokumentation.', ['status' => 403]);
    }
    $file = $request->get_file_params()['file'] ?? null;
    if (!is_array($file) || !is_string($file['tmp_name'] ?? null) || (int) $file['error'] !== UPLOAD_ERR_OK || !is_uploaded_file($file['tmp_name'])) {
        return new WP_Error('bioco_docs_file_missing', sprintf('Die Datei kam nicht vollständig an. Erlaubt sind höchstens %s.', size_format(wp_max_upload_size())), ['status' => 400]);
    }
    $id = bioco_docs_store_file($page_id, $file['tmp_name'], (string) $file['name'], get_current_user_id());
    return is_wp_error($id) ? $id : new WP_REST_Response(bioco_docs_file_answer($id), 201);
}

function bioco_docs_rest_file(WP_REST_Request $request) {
    $answer = bioco_docs_file_answer((int) $request['id']);
    return $answer ? new WP_REST_Response($answer) : new WP_Error('bioco_docs_file_unknown', 'Diese Datei gibt es nicht.', ['status' => 404]);
}

/** The media tab, galleries and the link search of the editor read this list. */
function bioco_docs_rest_files(WP_REST_Request $request) {
    // An unknown type finds nothing.
    $types = array_map(static fn($type) => ['image' => 'image', 'file' => 'application/pdf'][$type] ?? 'none/none', wp_parse_list($request['media_type'] ?? []));
    $query = new WP_Query([
        'post_type' => BIOCO_DOCS_FILE_TYPE, 'post_mime_type' => $types, 'post_status' => 'private', 's' => sanitize_text_field((string) $request['search']),
        'post__in' => wp_parse_id_list($request['include'] ?? []), 'orderby' => $request['include'] ? 'post__in' : 'date',
        'posts_per_page' => min(100, max(1, (int) ($request['per_page'] ?? 10))), 'paged' => max(1, (int) $request['page']),
    ]);
    $files = array_filter(array_map('bioco_docs_file_answer', wp_list_pluck($query->posts, 'ID')));
    $response = new WP_REST_Response(array_values($files));
    $response->header('X-WP-Total', (string) $query->found_posts);
    $response->header('X-WP-TotalPages', (string) $query->max_num_pages);
    return $response;
}

/** The fields of an attachment that the blocks read, or null. */
function bioco_docs_file_answer(int $id): ?array {
    $data = bioco_docs_file_data($id);
    if (!$data) return null;
    $post = get_post($id);
    $title = pathinfo($post->post_title, PATHINFO_FILENAME);
    $sizes = [];
    foreach ($data['sizes'] as $name => $size) {
        $sizes[$name] = ['file' => $size['file'], 'mime_type' => $size['type'], 'width' => $size['width'] ?? 0, 'height' => $size['height'] ?? 0,
            'source_url' => bioco_docs_file_url($id, $name)];
    }
    $image = str_starts_with($data['sizes']['full']['type'], 'image/');
    $full = $sizes['full'];
    return [
        'id' => $id, 'type' => 'attachment', 'status' => 'private', 'post' => $post->post_parent, 'date' => mysql_to_rfc3339($post->post_date),
        'link' => $full['source_url'], 'source_url' => $full['source_url'], 'alt_text' => '',
        'title' => ['raw' => $title, 'rendered' => esc_html($title)], 'caption' => ['raw' => '', 'rendered' => ''],
        'media_type' => $image ? 'image' : 'file', 'mime_type' => $full['mime_type'],
        'media_details' => $image ? ['width' => $full['width'], 'height' => $full['height'], 'sizes' => $sizes] : new stdClass(),
    ];
}

add_filter('rest_post_dispatch', 'bioco_docs_file_headers', 10, 3);
function bioco_docs_file_headers($response, $server = null, $request = null) {
    if ($response instanceof WP_REST_Response && $request instanceof WP_REST_Request && str_starts_with($request->get_route(), '/bioco-docs/')) {
        $response->header('Cache-Control', 'private, no-store, no-cache, must-revalidate, max-age=0');
        $response->header('X-Robots-Tag', 'noindex, nofollow, noarchive');
    }
    return $response;
}

add_action('enqueue_block_editor_assets', 'bioco_docs_file_script');
function bioco_docs_file_script(): void {
    $screen = function_exists('get_current_screen') ? get_current_screen() : null;
    if (!$screen || $screen->post_type !== BIOCO_DOCS_TYPE) return;
    wp_enqueue_script('bioco-docs-files', plugins_url('assets/files.js', __DIR__), ['wp-api-fetch', 'wp-hooks'],
        (string) filemtime(dirname(__DIR__) . '/assets/files.js'), true);
}

add_filter('block_editor_settings_all', 'bioco_docs_file_settings', PHP_INT_MAX, 2);
function bioco_docs_file_settings($settings, $context = null) {
    if (($context->post->post_type ?? '') !== BIOCO_DOCS_TYPE) return $settings;
    return array_merge($settings, [
        'allowedMimeTypes' => ['jpg|jpeg' => 'image/jpeg', 'png' => 'image/png', 'gif' => 'image/gif', 'webp' => 'image/webp', 'pdf' => 'application/pdf'],
        // Both write into the media library.
        'imageEditing' => false,
        'enableOpenverseMediaCategory' => false,
    ]);
}

/** Processing in the browser creates sizes through the routes of the media library. */
add_filter('wp_client_side_media_processing_enabled', 'bioco_docs_without_browser_sizes', PHP_INT_MAX);
function bioco_docs_without_browser_sizes($enabled) {
    global $pagenow;
    $type = $pagenow === 'post-new.php' ? ($_GET['post_type'] ?? '') : ($pagenow === 'post.php' ? get_post_type(absint($_GET['post'] ?? 0)) : '');
    return $type === BIOCO_DOCS_TYPE ? false : $enabled;
}

/** The PDF view of the file block. WordPress keeps it only for addresses in the media library. */
add_filter('wp_kses_allowed_html', 'bioco_docs_allow_pdf_view', 10, 2);
function bioco_docs_allow_pdf_view($tags, $context = '') {
    if (isset($tags['object']['data']['value_callback'])) $tags['object']['data']['value_callback'] = 'bioco_docs_is_pdf_view';
    return $tags;
}

function bioco_docs_is_pdf_view($url): bool {
    return bioco_docs_file_address((string) $url) || _wp_kses_allow_pdf_objects($url);
}

/** List of all files, administrators only. */
add_filter('post_row_actions', 'bioco_docs_file_actions', PHP_INT_MAX, 2);
function bioco_docs_file_actions($actions, $post = null) {
    if (!$post instanceof WP_Post || $post->post_type !== BIOCO_DOCS_FILE_TYPE) return $actions;
    return [
        'bioco_docs_open' => '<a href="' . esc_url(bioco_docs_file_url($post->ID)) . '">Öffnen</a>',
        'delete' => '<a class="submitdelete" href="' . esc_url((string) get_delete_post_link($post->ID, '', true)) . '">Endgültig löschen</a>',
    ];
}

add_filter('bulk_actions-edit-bioco_doc_file', 'bioco_docs_file_bulk_actions', PHP_INT_MAX);
function bioco_docs_file_bulk_actions(): array {
    return ['delete' => 'Endgültig löschen'];
}

add_filter('manage_bioco_doc_file_posts_columns', 'bioco_docs_file_columns', PHP_INT_MAX);
function bioco_docs_file_columns($columns): array {
    return array_intersect_key((array) $columns, ['cb' => 1, 'title' => 1, 'date' => 1]) + ['bioco_docs_use' => 'Verwendet in'];
}

add_action('manage_bioco_doc_file_posts_custom_column', 'bioco_docs_file_column', 10, 2);
function bioco_docs_file_column($column, $id = 0): void {
    if ($column !== 'bioco_docs_use') return;
    $pages = array_map(static fn($page_id) => bioco_docs_title(get_post($page_id)), bioco_docs_file_pages((int) $id));
    echo esc_html($pages ? implode(', ', $pages) : 'Keiner Seite');
}

/**
 * Reads all pages and versions once per request.
 *
 * @return int[] Pages that show a file now or did so in an older version.
 */
function bioco_docs_file_pages(int $id): array {
    global $wpdb;
    static $pages = null;
    if ($pages !== null) return array_keys($pages[$id] ?? []);
    $pages = [];
    $last = 0;
    // The word 'datei' can be written differently only with a number of HTML or JSON.
    while ($rows = $wpdb->get_results($wpdb->prepare(
        "SELECT c.ID, p.ID page, c.post_content FROM {$wpdb->posts} c JOIN {$wpdb->posts} p ON p.ID = IF(c.post_type = 'revision', c.post_parent, c.ID)
         WHERE c.ID > %d AND c.post_type IN (%s, 'revision') AND p.post_type = %s
         AND (c.post_content LIKE %s OR c.post_content LIKE %s OR c.post_content LIKE %s) ORDER BY c.ID LIMIT 100",
        $last, BIOCO_DOCS_TYPE, BIOCO_DOCS_TYPE, '%datei%', '%&#%', '%' . $wpdb->esc_like('\\u') . '%'))) {
        foreach ($rows as $row) {
            // Other places can load a file too, for example a style. Rather one mention too many.
            preg_match_all('~/datei/(\d{1,18})(?!\d)~', $row->post_content, $match);
            $found = array_map('intval', $match[1]);
            // Without such characters every address stands there literally.
            if (strpbrk($row->post_content, '&\\') !== false) bioco_docs_each_address($row->post_content, static function ($raw, $url) use (&$found) {
                $found[] = bioco_docs_file_address($url)['id'] ?? 0;
                return $raw;
            });
            foreach ($found as $file) $pages[$file][(int) $row->page] = true;
            $last = (int) $row->ID;
        }
    }
    return array_keys($pages[$id] ?? []);
}

add_filter('display_post_states', 'bioco_docs_file_states', PHP_INT_MAX, 2);
function bioco_docs_file_states($states, $post = null) {
    return $post instanceof WP_Post && $post->post_type === BIOCO_DOCS_FILE_TYPE ? [] : $states;
}

add_action('admin_notices', 'bioco_docs_storage_notice');
function bioco_docs_storage_notice(): void {
    $screen = get_current_screen();
    if (!$screen || !in_array($screen->post_type, [BIOCO_DOCS_TYPE, BIOCO_DOCS_FILE_TYPE], true) || !bioco_docs_can_delete_forever()) return;
    $storage = bioco_docs_storage();
    if (is_wp_error($storage)) printf('<div class="notice notice-error"><p>%s</p></div>', esc_html($storage->get_error_message()));
}
