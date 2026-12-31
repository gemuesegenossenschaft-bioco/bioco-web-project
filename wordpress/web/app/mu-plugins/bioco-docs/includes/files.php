<?php
/**
 * A picture or PDF of the documentation. It is a private post of its own type and not an
 * attachment, so the media library, REST, sitemaps and converters never see it. Versions
 * name it by number. Nothing removes it except an administrator.
 */

if (!defined('ABSPATH')) exit;

const BIOCO_DOCS_FILE_TYPE = 'bioco_doc_file';
/** Folder in the storage, type, dimensions and sizes. */
const BIOCO_DOCS_FILE_DATA = '_bioco_doc_file';
const BIOCO_DOCS_FILE_HASH = '_bioco_doc_file_hash';

/** Type by file extension. SVG and HTML can contain scripts and stay out. */
function bioco_docs_file_types(): array {
    return ['jpg' => 'image/jpeg', 'jpeg' => 'image/jpeg', 'png' => 'image/png', 'gif' => 'image/gif',
        'webp' => 'image/webp', 'pdf' => 'application/pdf'];
}

add_action('init', 'bioco_docs_register_files');
function bioco_docs_register_files(): void {
    register_post_type(BIOCO_DOCS_FILE_TYPE, [
        'labels' => [
            'name' => 'Dateien der Dokumentation',
            'singular_name' => 'Datei',
            'menu_name' => 'Dateien',
            'all_items' => 'Dateien',
            'edit_item' => 'Datei umbenennen',
            'search_items' => 'Dateien suchen',
            'not_found' => 'Keine Dateien gefunden',
        ],
        'public' => false,
        // The list in the administration is where files are deleted.
        'show_ui' => true,
        'show_in_menu' => 'edit.php?post_type=' . BIOCO_DOCS_TYPE,
        'show_in_admin_bar' => false,
        'show_in_rest' => false,
        'supports' => ['title'],
        'has_archive' => false,
        'rewrite' => false,
        'query_var' => false,
        'delete_with_user' => false,
        'map_meta_cap' => true,
        'capabilities' => array_fill_keys(['edit_posts', 'edit_others_posts', 'edit_private_posts', 'edit_published_posts',
            'publish_posts', 'read_private_posts', 'delete_posts', 'delete_others_posts', 'delete_private_posts',
            'delete_published_posts'], 'manage_options') + ['create_posts' => 'do_not_allow'],
    ]);
}

/** Private for the same reason as the pages: it also holds while this plugin is missing. */
add_filter('wp_insert_post_data', 'bioco_docs_store_file_private', PHP_INT_MAX);
function bioco_docs_store_file_private($data) {
    if (($data['post_type'] ?? '') !== BIOCO_DOCS_FILE_TYPE) return $data;
    return array_merge($data, ['post_status' => 'private', 'post_password' => '', 'comment_status' => 'closed', 'ping_status' => 'closed']);
}

/**
 * The one way to add a file. Copies a local file and leaves the source alone. The same
 * content under the same name on the same page gives the existing number again, so an
 * import may run twice. Does not check rights: that is up to the caller.
 *
 * @return int|WP_Error Number for bioco_docs_file_url().
 */
function bioco_docs_store_file(int $page_id, string $source, string $name) {
    if (!bioco_docs_page_id($page_id) || get_post_type($page_id) !== BIOCO_DOCS_TYPE) {
        return new WP_Error('bioco_docs_file_page', 'Dateien gehören zu einer Seite der Dokumentation.', ['status' => 400]);
    }
    $name = bioco_docs_file_name($name);
    $type = bioco_docs_file_check($source, $name);
    if (is_wp_error($type)) return $type;
    $hash = (string) hash_file('sha256', $source);
    foreach (get_posts(['post_type' => BIOCO_DOCS_FILE_TYPE, 'post_status' => 'private', 'post_parent' => $page_id, 'numberposts' => -1,
        'meta_key' => BIOCO_DOCS_FILE_HASH, 'meta_value' => $hash]) as $known) {
        if ($known->post_title === $name && bioco_docs_file_path($known->ID)) return $known->ID;
    }
    $folder = bioco_docs_new_folder();
    if (is_wp_error($folder)) return $folder;
    // Names on disk are fixed, nothing of the request becomes part of a path.
    $file = 'full.' . array_search($type, bioco_docs_file_types(), true);
    if (!@copy($source, "$folder/$file") || hash_file('sha256', "$folder/$file") !== $hash) {
        bioco_docs_remove_folder($folder);
        return new WP_Error('bioco_docs_storage', 'Die Datei liess sich nicht speichern. Bitte die Administration informieren.', ['status' => 503]);
    }
    @chmod("$folder/$file", 0600);
    $sizes = ['full' => ['file' => $file, 'type' => $type] + bioco_docs_file_dimensions("$folder/$file", $type)];
    if (str_starts_with($type, 'image/')) {
        $smaller = bioco_docs_file_sizes($folder, $file, $type);
        if (is_wp_error($smaller)) {
            bioco_docs_remove_folder($folder);
            return $smaller;
        }
        $sizes += $smaller;
    }
    $id = wp_insert_post(wp_slash(['post_type' => BIOCO_DOCS_FILE_TYPE, 'post_status' => 'private', 'post_parent' => $page_id, 'post_title' => $name,
        'meta_input' => [BIOCO_DOCS_FILE_DATA => ['folder' => basename($folder), 'sizes' => $sizes], BIOCO_DOCS_FILE_HASH => $hash]]), true);
    if (is_wp_error($id)) bioco_docs_remove_folder($folder);
    return $id;
}

/** File name without any path, for display and download only. */
function bioco_docs_file_name(string $name): string {
    $name = sanitize_text_field(basename(str_replace('\\', '/', $name)));
    $name = str_replace(['"', '<', '>', ':', '|', '?', '*'], '', $name);
    $ending = strtolower(pathinfo($name, PATHINFO_EXTENSION));
    $stem = trim(mb_substr(pathinfo($name, PATHINFO_FILENAME), 0, 120), " .");
    return ($stem === '' ? 'Datei' : $stem) . ($ending === '' ? '' : '.' . $ending);
}

/** The content decides, and the extension must agree with it. @return string|WP_Error Type. */
function bioco_docs_file_check(string $path, string $name) {
    $expected = bioco_docs_file_types()[pathinfo($name, PATHINFO_EXTENSION)] ?? '';
    $found = '';
    if (is_file($path) && filesize($path) > 0) {
        $image = @getimagesize($path);
        if ($image) $found = $image['mime'];
        elseif (file_get_contents($path, false, null, 0, 5) === '%PDF-') $found = 'application/pdf';
    }
    if ($expected !== '' && $found === $expected) return $found;
    return new WP_Error('bioco_docs_file_type', in_array($found, bioco_docs_file_types(), true)
        ? 'Die Endung passt nicht zum Inhalt der Datei.' : 'Erlaubt sind Bilder (JPG, PNG, GIF, WebP) und PDF.', ['status' => 400]);
}

function bioco_docs_file_dimensions(string $path, string $type): array {
    if (!str_starts_with($type, 'image/')) return [];
    [$width, $height] = getimagesize($path);
    // Phones store upright photos lying down. Browsers turn them by this value.
    $data = $type === 'image/jpeg' && function_exists('exif_read_data') ? @exif_read_data($path) : false;
    return (int) ($data['Orientation'] ?? 1) >= 5 ? ['width' => $height, 'height' => $width] : ['width' => $width, 'height' => $height];
}

/**
 * Smaller sizes under the names that the editor offers. Without an image library only the
 * original exists. An unreadable or very large picture is refused.
 *
 * @return array|WP_Error
 */
function bioco_docs_file_sizes(string $folder, string $file, string $type) {
    [$width, $height] = getimagesize("$folder/$file");
    if ($width * $height > 40000000) {
        // Reading it would exceed the memory of PHP.
        return new WP_Error('bioco_docs_file_large', 'Das Bild hat mehr als 40 Megapixel. Bitte zuerst verkleinern.', ['status' => 400]);
    }
    if (!wp_image_editor_supports(['mime_type' => $type])) return [];
    wp_raise_memory_limit('image');
    // Converters listen here and could write a copy into a public directory. For the rest of
    // the request: an upload or import of the documentation handles no other pictures.
    remove_all_filters('image_make_intermediate_size');
    $sizes = [];
    foreach (['large' => 1024, 'medium' => 300] as $name => $limit) {
        $editor = wp_get_image_editor("$folder/$file");
        if (is_wp_error($editor)) {
            $sizes = new WP_Error('bioco_docs_file_broken', 'Das Bild lässt sich nicht lesen.', ['status' => 400]);
            break;
        }
        // Reducing an animation would stop it.
        if ($type === 'image/gif' || max($width, $height) <= $limit || is_wp_error($editor->resize($limit, $limit))) continue;
        $editor->maybe_exif_rotate();
        $saved = $editor->save("$folder/$name." . pathinfo($file, PATHINFO_EXTENSION), $type);
        if (is_wp_error($saved) || dirname($saved['path']) !== $folder || !in_array($saved['mime-type'], bioco_docs_file_types(), true)) continue;
        @chmod($saved['path'], 0600);
        $sizes[$name] = ['file' => $saved['file'], 'type' => $saved['mime-type'], 'width' => $saved['width'], 'height' => $saved['height']];
    }
    return $sizes;
}

/** Stored sizes by name, 'full' first. Empty if this is not a file of the documentation. */
function bioco_docs_file_data(int $id): array {
    if (get_post_type($id) !== BIOCO_DOCS_FILE_TYPE) return [];
    $data = get_post_meta($id, BIOCO_DOCS_FILE_DATA, true);
    return is_array($data) && preg_match('/^[a-f0-9]{32}$/', $data['folder'] ?? '') ? $data : [];
}

function bioco_docs_file_path(int $id, string $size = 'full'): ?string {
    $data = bioco_docs_file_data($id);
    $file = $data['sizes'][$size]['file'] ?? '';
    $storage = bioco_docs_storage();
    if (is_wp_error($storage) || !preg_match('/^[a-z]+\.[a-z]+$/', $file)) return null;
    $path = $storage . '/' . $data['folder'] . '/' . $file;
    return is_file($path) && !is_link($path) ? $path : null;
}

/**
 * The one place that builds file addresses. They have no file extension on purpose: rules
 * of a web server or cache for pictures then never apply to them.
 */
function bioco_docs_file_url(int $id, string $size = 'full'): string {
    return bioco_docs_url('datei/' . $id . ($size === 'full' ? '' : '/' . $size));
}

/** Number of the file that an address in a page names, whatever base it was built with, or 0. */
function bioco_docs_file_id(string $url, ?string &$size = null): int {
    if (!preg_match('#^(.*/)datei/(\d+)(?:/([a-z]+))?/?$#', $url, $match)) return 0;
    $bases = [bioco_docs_url(), home_url('/dokumentation/')];
    foreach ($bases as $base) $bases[] = (string) parse_url($base, PHP_URL_PATH);
    $size = $match[3] ?? 'full';
    return in_array(set_url_scheme($match[1], 'https'), array_map(static fn($base) => set_url_scheme($base, 'https'), $bases), true) ? (int) $match[2] : 0;
}

/**
 * Pages store the address of the day they were written. When showing them, use the current
 * one, so old versions keep their pictures after the documentation moved to another host.
 */
function bioco_docs_current_file_urls(string $html): string {
    $tags = new WP_HTML_Tag_Processor($html);
    while ($tags->next_tag()) {
        foreach (['src', 'href', 'data'] as $name) {
            $url = $tags->get_attribute($name);
            if (!is_string($url) || !($id = bioco_docs_file_id($url, $size))) continue;
            $tags->set_attribute($name, bioco_docs_file_url($id, $size));
            // WordPress hides the PDF view until a script runs that this page does not have.
            if ($name === 'data') $tags->remove_attribute('hidden');
        }
    }
    return $tags->get_updated_html();
}

/** Sends the bytes. The caller has checked bioco_docs_can_read(). Never returns. */
function bioco_docs_send_file(int $id, string $size): void {
    $path = bioco_docs_file_path($id, $size);
    $handle = $path && in_array($_SERVER['REQUEST_METHOD'] ?? '', ['GET', 'HEAD'], true) ? @fopen($path, 'rb') : false;
    while (ob_get_level()) ob_end_clean();
    if (!$handle) {
        status_header(404);
        header('Content-Type: text/plain; charset=UTF-8');
        exit('Diese Datei gibt es nicht.');
    }
    @ini_set('zlib.output_compression', '0');
    if (function_exists('set_time_limit')) @set_time_limit(0);
    $type = bioco_docs_file_data($id)['sizes'][$size]['type'];
    $length = (int) fstat($handle)['size'];
    [$first, $last] = bioco_docs_file_range((string) ($_SERVER['HTTP_RANGE'] ?? ''), $length) ?? [0, $length - 1];
    if ($first > $last) {
        status_header(416);
        header("Content-Range: bytes */$length");
        exit;
    }
    $partial = $last - $first + 1 < $length;
    status_header($partial ? 206 : 200);
    if ($partial) header("Content-Range: bytes $first-$last/$length");
    $name = pathinfo(get_post($id)->post_title, PATHINFO_FILENAME) . '.' . array_search($type, bioco_docs_file_types(), true);
    $plain = preg_replace('/[^A-Za-z0-9._ -]+/', '_', remove_accents($name));
    header('Content-Type: ' . $type);
    header('Content-Length: ' . ($last - $first + 1));
    header('Accept-Ranges: bytes');
    header("Content-Disposition: inline; filename=\"$plain\"; filename*=UTF-8''" . rawurlencode($name));
    header('Cross-Origin-Resource-Policy: same-site');
    // The PDF view of browsers does not work inside a sandbox.
    header("Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'" . ($type === 'application/pdf' ? '' : '; sandbox'));
    if ($_SERVER['REQUEST_METHOD'] === 'HEAD') exit;
    fseek($handle, $first);
    for ($left = $last - $first + 1; $left > 0 && !feof($handle) && !connection_aborted(); $left -= strlen($part)) {
        $part = (string) fread($handle, min(1 << 20, $left));
        echo $part;
        flush();
    }
    exit;
}

/**
 * One range, as viewers ask for it. Everything else gets the whole file, which is always
 * allowed. Without a validator that also holds for If-Range.
 *
 * @return int[]|null First and last byte. First after last means: not satisfiable.
 */
function bioco_docs_file_range(string $header, int $length): ?array {
    if (isset($_SERVER['HTTP_IF_RANGE']) || !preg_match('/^bytes=(\d{0,15})-(\d{0,15})$/', $header, $match) || $match[1] . $match[2] === '') return null;
    if ($match[1] === '') return (int) $match[2] === 0 ? [1, 0] : [max(0, $length - (int) $match[2]), $length - 1];
    if ($match[2] !== '' && (int) $match[2] < (int) $match[1]) return null;
    if ((int) $match[1] >= $length) return [1, 0];
    return [(int) $match[1], $match[2] === '' ? $length - 1 : min((int) $match[2], $length - 1)];
}

/** Only an administrator deletes a file, never a schedule. False means "stop, do not delete". */
add_filter('pre_delete_post', 'bioco_docs_guard_file', PHP_INT_MAX, 2);
function bioco_docs_guard_file($stop, $post = null) {
    if (!$post instanceof WP_Post || $post->post_type !== BIOCO_DOCS_FILE_TYPE) return $stop;
    // Without the storage only the record would disappear.
    $allowed = bioco_docs_can_delete_forever() && !wp_doing_cron() && !is_wp_error(bioco_docs_storage());
    return $allowed ? $stop : false;
}

/** The trash of WordPress empties itself. Files therefore have none. */
add_filter('pre_trash_post', 'bioco_docs_no_file_trash', PHP_INT_MAX, 2);
function bioco_docs_no_file_trash($stop, $post = null) {
    return $post instanceof WP_Post && $post->post_type === BIOCO_DOCS_FILE_TYPE ? false : $stop;
}

add_action('before_delete_post', 'bioco_docs_delete_file', PHP_INT_MAX);
function bioco_docs_delete_file($id): void {
    $data = bioco_docs_file_data((int) $id);
    if (!$data) return;
    $storage = bioco_docs_storage();
    if (!is_wp_error($storage)) bioco_docs_remove_folder($storage . '/' . $data['folder']);
}
