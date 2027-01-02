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
 * import may run twice. Does not check rights: that is up to the caller. With an account
 * number the file counts against the hourly limit of that account.
 *
 * @return int|WP_Error Number for bioco_docs_file_url().
 */
function bioco_docs_store_file(int $page_id, string $source, string $name, int $account = 0) {
    if (get_post_type($page_id) !== BIOCO_DOCS_TYPE) {
        return new WP_Error('bioco_docs_file_page', 'Dateien gehören zu einer Seite der Dokumentation.', ['status' => 400]);
    }
    return bioco_docs_one_at_a_time(static function () use ($page_id, $source, $name, $account) {
        if ($account && !bioco_docs_within_hourly_limit($account)) {
            return new WP_Error('bioco_docs_file_hourly', 'Zu viele Dateien in kurzer Zeit. Bitte in einer Stunde nochmals versuchen.', ['status' => 429]);
        }
        bioco_docs_remove_broken_entries();
        return bioco_docs_add_file($page_id, $source, bioco_docs_file_name($name));
    });
}

function bioco_docs_add_file(int $page_id, string $source, string $name) {
    $type = bioco_docs_file_check($source, $name);
    if (is_wp_error($type)) return $type;
    $hash = (string) hash_file('sha256', $source);
    foreach (get_posts(['post_type' => BIOCO_DOCS_FILE_TYPE, 'post_status' => 'private', 'post_parent' => $page_id, 'numberposts' => -1,
        'meta_key' => BIOCO_DOCS_FILE_HASH, 'meta_value' => $hash]) as $known) {
        if ($known->post_title === $name && bioco_docs_file_path($known->ID)) return $known->ID;
    }
    $total = bioco_docs_file_limits()['total'];
    $full = new WP_Error('bioco_docs_file_full', 'Der Speicher der Dokumentation ist voll. Bitte die Administration informieren.', ['status' => 400]);
    if (bioco_docs_storage_used() + (int) filesize($source) > $total) return $full;
    $folder = bioco_docs_new_folder();
    if (is_wp_error($folder)) return $folder;
    bioco_docs_unfinished_folder(basename($folder));
    // Names on disk are fixed, nothing of the request becomes part of a path.
    $file = 'full.' . array_search($type, bioco_docs_file_types(), true);
    $sizes = $failed = new WP_Error('bioco_docs_storage', 'Die Datei liess sich nicht speichern. Bitte die Administration informieren.', ['status' => 503]);
    if (@copy($source, "$folder/$file") && hash_file('sha256', "$folder/$file") === $hash) {
        @chmod("$folder/$file", 0600);
        $sizes = $type === 'application/pdf' ? [] : bioco_docs_file_sizes($folder, $file, $type);
        // The smaller sizes count too, and nobody knows their weight before they exist.
        if (!is_wp_error($sizes) && bioco_docs_storage_used() > $total) $sizes = $full;
    }
    $id = is_wp_error($sizes) ? $sizes : wp_insert_post(wp_slash([
        'post_type' => BIOCO_DOCS_FILE_TYPE, 'post_status' => 'private', 'post_parent' => $page_id, 'post_title' => $name, 'post_mime_type' => $type,
        'meta_input' => [BIOCO_DOCS_FILE_HASH => $hash],
    ]), true);
    // The data comes last, after everything that others do on saving. It makes the entry complete.
    if (is_int($id) && !add_post_meta($id, BIOCO_DOCS_FILE_DATA, wp_slash(['folder' => basename($folder), 'sizes' =>
        ['full' => ['file' => $file, 'type' => $type] + bioco_docs_file_dimensions("$folder/$file", $type)] + $sizes]), true)) {
        bioco_docs_remove_broken_entries();
        $id = $failed;
    }
    if (is_wp_error($id)) bioco_docs_remove_folder(basename($folder));
    bioco_docs_unfinished_folder('');
    return $id;
}

/** Folder that no entry names yet, or ''. */
function bioco_docs_unfinished_folder(?string $name = null): string {
    static $current = '';
    return $current = $name ?? $current;
}

/**
 * A lost database connection ends the request while a file is being added. Nothing of it may
 * stay: neither the folder nor an entry without its data. There may be no transactions, so
 * this needs a new connection and the lock. If the database stays away, the next upload does it.
 */
add_action('shutdown', 'bioco_docs_remove_unfinished_folder');
function bioco_docs_remove_unfinished_folder(): void {
    global $wpdb;
    $name = bioco_docs_unfinished_folder();
    if ($name === '') return;
    bioco_docs_remove_folder($name);
    $wpdb->reconnect_retries = 1;
    if (!$wpdb->check_connection(false)) return;
    bioco_docs_one_at_a_time(static fn() => bioco_docs_remove_broken_entries($name));
}

/**
 * Removes entries that never received their data, and the entry of $folder. Call it only
 * inside the lock: then no upload is between entry and data. Nothing else creates entries of
 * this type. An entry with data stays, even if its folder is missing.
 */
function bioco_docs_remove_broken_entries(string $folder = ''): void {
    global $wpdb;
    foreach ($wpdb->get_col($wpdb->prepare(
        "SELECT p.ID FROM {$wpdb->posts} p LEFT JOIN {$wpdb->postmeta} m ON m.post_id = p.ID AND m.meta_key = %s
         WHERE p.post_type = %s AND (m.meta_id IS NULL OR (%s <> '' AND m.meta_value LIKE %s))",
        BIOCO_DOCS_FILE_DATA, BIOCO_DOCS_FILE_TYPE, $folder, '%' . $wpdb->esc_like($folder) . '%')) as $id) {
        $wpdb->delete($wpdb->postmeta, ['post_id' => $id]);
        $wpdb->delete($wpdb->posts, ['ID' => $id]);
        clean_post_cache((int) $id);
    }
}

/** File name without any path, for display and download only. */
function bioco_docs_file_name(string $name): string {
    $name = sanitize_text_field(basename(str_replace('\\', '/', $name)));
    $name = str_replace(['"', '<', '>', ':', '|', '?', '*'], '', $name);
    $ending = strtolower(pathinfo($name, PATHINFO_EXTENSION));
    $stem = trim(mb_substr(pathinfo($name, PATHINFO_FILENAME), 0, 120), " .");
    return ($stem === '' ? 'Datei' : $stem) . ($ending === '' ? '' : '.' . $ending);
}

function bioco_docs_file_dimensions(string $path, string $type): array {
    if (!str_starts_with($type, 'image/')) return [];
    [$width, $height] = getimagesize($path);
    // Phones store upright photos lying down. Browsers turn them by this value.
    $data = $type === 'image/jpeg' && function_exists('exif_read_data') ? @exif_read_data($path) : false;
    return (int) ($data['Orientation'] ?? 1) >= 5 ? ['width' => $height, 'height' => $width] : ['width' => $width, 'height' => $height];
}

/**
 * Smaller sizes under the names that the editor offers. Reading the picture once also
 * proves that it is one.
 *
 * @return array|WP_Error
 */
function bioco_docs_file_sizes(string $folder, string $file, string $type) {
    wp_raise_memory_limit('image');
    // Converters listen here and could write a copy into a public directory. For the rest of
    // the request: an upload or import of the documentation handles no other pictures.
    remove_all_filters('image_make_intermediate_size');
    $editor = wp_get_image_editor("$folder/$file");
    if (is_wp_error($editor)) return new WP_Error('bioco_docs_file_broken', 'Das Bild lässt sich nicht lesen.', ['status' => 400]);
    $sizes = [];
    // Reducing an animation would stop it.
    foreach ($type === 'image/gif' ? [] : ['large' => 1024, 'medium' => 300] as $name => $limit) {
        if (max($editor->get_size()) <= $limit || is_wp_error($editor->resize($limit, $limit))) continue;
        if (!$sizes) $editor->maybe_exif_rotate();
        $saved = $editor->save("$folder/$name." . pathinfo($file, PATHINFO_EXTENSION), $type);
        if (is_wp_error($saved) || dirname($saved['path']) !== $folder || !in_array($saved['mime-type'], bioco_docs_file_types(), true)) break;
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
    $folder = $file ? bioco_docs_folder($data['folder']) : null;
    if ($folder === null || !preg_match('/^[a-z]+\.[a-z]+$/D', $file)) return null;
    return is_file("$folder/$file") && !is_link("$folder/$file") ? "$folder/$file" : null;
}

/**
 * The one place that builds file addresses. They have no file extension on purpose: rules
 * of a web server or cache for pictures then never apply to them.
 */
function bioco_docs_file_url(int $id, string $size = 'full'): string {
    return bioco_docs_url('datei/' . $id . ($size === 'full' ? '' : '/' . $size));
}

/** @return string[] Bases of file addresses on the hosts of this installation, without the scheme. */
function bioco_docs_file_bases(): array {
    $bases = [bioco_docs_url(), home_url('/dokumentation/')];
    // The own host of the documentation (#358). The main site must know its addresses as well.
    if (function_exists('bioco_docs_host') && bioco_docs_host() !== '') $bases[] = 'https://' . bioco_docs_host() . '/';
    return array_unique(array_map(static fn($base) => strtolower((string) preg_replace('#^https?:#i', '', $base)), $bases));
}

/**
 * What an address in a page names: number and size of the file, the part before 'datei/' and
 * the query with the fragment. Null for any other address, above all on foreign hosts.
 *
 * @return array{id: int, size: string, base: string, rest: string}|null
 */
function bioco_docs_file_address(string $url): ?array {
    if (!preg_match('~^([^?#]*/)datei/(\d{1,18})(?:/([a-z]+))?/?((?:[?#].*)?)$~sD', $url, $match)) return null;
    [, $base, $id, $size, $rest] = $match;
    $known = preg_match('~^/(?:[^/\\\\\x00-\x20]+/)*dokumentation/$~D', $base)
        || in_array(strtolower((string) preg_replace('#^https?:#i', '', $base)), bioco_docs_file_bases(), true);
    return $known ? ['id' => (int) $id, 'size' => $size ?: 'full', 'base' => $base, 'rest' => $rest] : null;
}

/**
 * Pages and their versions store file addresses without a host. They stay valid when the
 * documentation gets its own host, loses it again, or the website moves. Only fields that
 * hold an address change, never a text such as the description of a picture.
 *
 * WordPress finds the tags and blocks. Inside them only the bytes of the host are cut:
 * set_attribute() and serialize_block_attributes() would also rewrite the rest.
 */
add_filter('wp_insert_post_data', 'bioco_docs_store_file_urls', PHP_INT_MAX);
function bioco_docs_store_file_urls($data) {
    $type = $data['post_type'] ?? '';
    if ($type !== BIOCO_DOCS_TYPE && ($type !== 'revision' || get_post_type((int) $data['post_parent']) !== BIOCO_DOCS_TYPE)) return $data;
    $text = wp_unslash($data['post_content']);
    $new = bioco_docs_each_address($text, 'bioco_docs_shorten');
    return $new === $text ? $data : array_merge($data, ['post_content' => wp_slash($new)]);
}

/**
 * The one way through all fields of a page that hold an address. $change receives the source
 * text, the decoded address and a function that encodes for this place, and returns the new
 * source text.
 */
function bioco_docs_each_address(string $html, callable $change): string {
    return bioco_docs_each_setting(bioco_docs_each_attribute($html, $change), $change);
}

function bioco_docs_each_attribute(string $html, callable $change): string {
    $tags = new class($html) extends WP_HTML_Tag_Processor {
        public function position(): array {
            $this->set_bookmark('tag');
            return [$this->bookmarks['tag']->start, $this->bookmarks['tag']->length];
        }
    };
    $encode = static fn(string $text) => strtr($text, ['&' => '&amp;', '<' => '&lt;', '>' => '&gt;', '"' => '&quot;', "'" => '&#039;', ' ' => '&#032;',
        "\t" => '&#009;', "\n" => '&#010;', "\f" => '&#012;', "\r" => '&#013;']);
    $new = '';
    $done = 0;
    while ($tags->next_tag()) {
        [$start, $length] = $tags->position();
        // Attribute after attribute from the start of the tag. Text after its end is out of reach.
        // Browsers and get_attribute() use the first of several attributes with the same name.
        $names = ['src', 'href', 'data'];
        $tag = preg_replace_callback('~\G([ \t\r\n\f/]*[^ \t\r\n\f/>][^ \t\r\n\f/>=]*+)(?:([ \t\r\n\f]*=[ \t\r\n\f]*)("[^"]*"|\'[^\']*\'|[^ \t\r\n\f>"\'][^ \t\r\n\f>]*))?~', static function ($field) use ($tags, $change, $encode, &$names) {
            $name = strtolower(ltrim($field[1], " \t\r\n\f/"));
            if (!in_array($name, $names, true)) return $field[0];
            $names = array_diff($names, [$name]);
            if (!isset($field[3])) return $field[0];
            $quote = in_array($field[3][0], ['"', "'"], true) ? $field[3][0] : '';
            $raw = $quote ? substr($field[3], 1, -1) : $field[3];
            return $field[1] . $field[2] . $quote . $change($raw, (string) $tags->get_attribute($name), $encode) . $quote;
        }, substr($html, $start, $length));
        $new .= substr($html, $done, $start - $done) . ($tag ?? substr($html, $start, $length));
        $done = $start + $length;
    }
    return $new . substr($html, $done);
}

function bioco_docs_each_setting(string $html, callable $change): string {
    $blocks = new WP_Block_Parser();
    $blocks->document = $html;
    $blocks->offset = 0;
    $encode = static fn(string $text) => substr(serialize_block_attributes([$text]), 2, -2);
    $new = '';
    $done = 0;
    while (($token = $blocks->next_token())[0] !== 'no-more-tokens') {
        [, , $settings, $start, $length] = $token;
        $blocks->offset = $start + $length;
        if (!$settings) continue;
        // String after string of the JSON, a name together with its text.
        $block = preg_replace_callback('~("(?:[^"\\\\]|\\\\.)*+")(?:(\s*:\s*)("(?:[^"\\\\]|\\\\.)*+"))?~s', static function ($field) use ($change, $encode) {
            if (!isset($field[3]) || !in_array(json_decode($field[1]), ['url', 'href'], true)) return $field[0];
            return $field[1] . $field[2] . '"' . $change(substr($field[3], 1, -1), (string) json_decode($field[3]), $encode) . '"';
        }, substr($html, $start, $length));
        $new .= substr($html, $done, $start - $done) . ($block ?? substr($html, $start, $length));
        $done = $start + $length;
    }
    return $new . substr($html, $done);
}

/** Cuts scheme and host, for bioco_docs_each_address(). */
function bioco_docs_shorten(string $raw, string $url, callable $encode): string {
    $base = bioco_docs_file_address($url)['base'] ?? '/';
    if ($base[0] === '/' && ($base[1] ?? '') !== '/') return $raw;
    // Keep the rest as written wherever its start stands there literally.
    $literal = !str_contains($base, 'datei/') && substr_count($raw, 'datei/') === substr_count($url, 'datei/');
    $tail = str_starts_with($raw, $base) ? substr($raw, strlen($base)) : ($literal ? strstr($raw, 'datei/') : $encode(substr($url, strlen($base))));
    return $encode((string) parse_url(home_url('/dokumentation/'), PHP_URL_PATH)) . $tail;
}

/** When showing a page, use the current address. */
function bioco_docs_current_file_urls(string $html): string {
    $tags = new WP_HTML_Tag_Processor($html);
    while ($tags->next_tag()) {
        foreach (['src', 'href', 'data'] as $name) {
            $url = $tags->get_attribute($name);
            if (!is_string($url) || !($file = bioco_docs_file_address($url))) continue;
            $tags->set_attribute($name, bioco_docs_file_url($file['id'], $file['size']) . $file['rest']);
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
    while (ob_get_level() && @ob_end_clean()); // The own host has one that stays.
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
    // A sandbox has an origin of its own: nothing in the file can act on WordPress. The PDF
    // view of some browsers is written in script and stays usable.
    header("Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'; sandbox"
        . ($type === 'application/pdf' ? ' allow-scripts allow-downloads' : ''));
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

/**
 * Only an administrator deletes a file, never a schedule. False means "stop, do not delete".
 * The files go first: if one stays, the record stays too and the deletion can be repeated.
 */
add_filter('pre_delete_post', 'bioco_docs_guard_file', PHP_INT_MAX, 2);
function bioco_docs_guard_file($stop, $post = null) {
    if (!$post instanceof WP_Post || $post->post_type !== BIOCO_DOCS_FILE_TYPE || $stop !== null) return $stop;
    if (!bioco_docs_can_delete_forever() || wp_doing_cron()) return false;
    $data = bioco_docs_file_data($post->ID);
    return !$data || bioco_docs_remove_folder($data['folder']) ? $stop : false;
}

/** The trash of WordPress empties itself. Files therefore have none. */
add_filter('pre_trash_post', 'bioco_docs_no_file_trash', PHP_INT_MAX, 2);
function bioco_docs_no_file_trash($stop, $post = null) {
    return $post instanceof WP_Post && $post->post_type === BIOCO_DOCS_FILE_TYPE ? false : $stop;
}
