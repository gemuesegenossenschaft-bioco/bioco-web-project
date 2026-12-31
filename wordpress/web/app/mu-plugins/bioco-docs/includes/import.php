<?php
/**
 * Import of a bundle from wordpress/scripts/build-docs-bundle.py. Decisions and limits:
 * wordpress/adr/0012-documentation-import.md
 *
 * The database may use MyISAM, so there are no transactions. Instead every step can be
 * repeated: a new page stays an automatic draft until it is complete, and an update first
 * writes down what it is about to change.
 */

if (!defined('ABSPATH')) exit;

/** "<source>:<key>", the identity of an imported page. Titles and addresses may change. */
const BIOCO_DOCS_SOURCE = '_bioco_doc_source';
/** State after the last import: 'fields', and 'pending' while an update is running. */
const BIOCO_DOCS_IMPORT = '_bioco_doc_import';
/** Path on the old site, one value per path. For the redirects of #358. */
const BIOCO_DOCS_OLD_PATH = '_bioco_doc_old_path';

/** Far above what the documentation needs. build-docs-bundle.py names the same text length. */
const BIOCO_DOCS_IMPORT_LIMITS = ['bytes' => 10 * 1024 * 1024, 'pages' => 200, 'versions' => 500, 'all_versions' => 2000,
    'content' => 1024 * 1024, 'text' => 200, 'old_paths' => 100, 'images' => 1000, 'unresolved' => 1000];

const BIOCO_DOCS_IMPORT_SLUG = '/^[a-z0-9]+(-[a-z0-9]+)*$/';

// --- Bundle ------------------------------------------------------------------

/** @return array|WP_Error Checked and sanitised. Nothing after this trusts the file again. */
function bioco_docs_import_read(string $json) {
    try {
        if (strlen($json) > BIOCO_DOCS_IMPORT_LIMITS['bytes']) throw new InvalidArgumentException('Das Paket ist zu gross. Erlaubt sind ' . size_format(BIOCO_DOCS_IMPORT_LIMITS['bytes']) . '.');
        $bundle = json_decode($json, true, 32, JSON_THROW_ON_ERROR);
        if (!is_array($bundle) || ($bundle['format'] ?? null) !== 1) throw new InvalidArgumentException('Das ist kein Paket für die Dokumentation.');
        $source = bioco_docs_import_text($bundle, 'source', BIOCO_DOCS_IMPORT_SLUG);
        if (!is_array($bundle['pages'] ?? null) || !$bundle['pages']) throw new InvalidArgumentException('Das Paket enthält keine Seiten.');
        // Sizes and duplicates of the whole bundle first, before any text is converted.
        bioco_docs_import_check($bundle['pages']);
        return array_map(static fn($page) => bioco_docs_import_read_page($page, $source), array_values($bundle['pages']));
    } catch (JsonException $error) {
        return new WP_Error('bioco_docs_import', 'Die Datei ist kein gültiges JSON.');
    } catch (InvalidArgumentException $error) {
        return new WP_Error('bioco_docs_import', $error->getMessage());
    }
}

function bioco_docs_import_check(array $pages): void {
    $limits = BIOCO_DOCS_IMPORT_LIMITS;
    if (count($pages) > $limits['pages']) throw new InvalidArgumentException('Das Paket enthält zu viele Seiten.');
    $seen = [];
    $versions = 0;
    foreach ($pages as $page) {
        if (!is_array($page)) throw new InvalidArgumentException('Eine Seite im Paket ist unlesbar.');
        $slug = bioco_docs_import_text($page, 'slug', BIOCO_DOCS_IMPORT_SLUG);
        foreach (['Adresse ' . $slug, 'Schlüssel ' . bioco_docs_import_text($page, 'key')] as $value) {
            if (isset($seen[$value])) throw new InvalidArgumentException('Doppelt im Paket: ' . $value);
            $seen[$value] = true;
        }
        foreach (['versions', 'old_paths', 'images', 'unresolved'] as $key) {
            if (!is_array($page[$key] ?? null) || !array_is_list($page[$key])) throw new InvalidArgumentException(sprintf('Ungültige Angabe «%s» bei %s.', $key, $slug));
            if (count($page[$key]) > $limits[$key]) throw new InvalidArgumentException(sprintf('Zu viele Einträge in «%s» bei %s.', $key, $slug));
        }
        foreach ($page['old_paths'] as $path) {
            if (!is_string($path) || mb_strlen($path) > $limits['text']) throw new InvalidArgumentException('Ungültige alte Adresse bei ' . $slug . '.');
        }
        foreach ([$page, ...$page['versions']] as $version) {
            if (!is_array($version)) throw new InvalidArgumentException('Ungültige Fassung bei ' . $slug . '.');
            bioco_docs_import_text($version, 'content', '/^/', $limits['content']);
        }
        $versions += count($page['versions']);
    }
    if ($versions > $limits['all_versions']) throw new InvalidArgumentException('Das Paket enthält zu viele Fassungen.');
}

function bioco_docs_import_text(array $data, string $key, string $pattern = '/\S/u', int $length = BIOCO_DOCS_IMPORT_LIMITS['text']): string {
    $value = $data[$key] ?? null;
    if (!is_string($value) || mb_strlen($value) > $length || !preg_match($pattern, $value)) {
        throw new InvalidArgumentException(sprintf('Ungültige Angabe «%s»%s.', $key, isset($data['slug']) && is_string($data['slug']) ? ' bei ' . $data['slug'] : ''));
    }
    return $value;
}

function bioco_docs_import_read_page(array $page, string $source): array {
    $slug = bioco_docs_import_text($page, 'slug', BIOCO_DOCS_IMPORT_SLUG);
    $section = sanitize_text_field(bioco_docs_import_text($page, 'section'));
    if (!is_int($page['order'] ?? null)) throw new InvalidArgumentException('Ungültige Reihenfolge bei ' . $slug . '.');
    $archived = bioco_docs_import_text($page, 'archived', '/^$|^\d{4}-\d{2}-\d{2}$/');
    if ($archived !== bioco_docs_date($archived)) throw new InvalidArgumentException('Ungültiges Archivdatum bei ' . $slug . '.');
    $versions = [];
    foreach ($page['versions'] as $version) {
        $date = bioco_docs_import_text($version, 'date', '/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(Z|[+-]\d{2}:\d{2})$/');
        if (!strtotime($date)) throw new InvalidArgumentException('Ungültiges Datum bei ' . $slug . '.');
        $author = sanitize_text_field(bioco_docs_import_text($version, 'author'));
        $versions[] = [
            'gmt' => gmdate('Y-m-d H:i:s', strtotime($date)),
            'author' => $author === '' || str_contains($author, '@') ? 'Unbekannt' : $author,
            'commit' => bioco_docs_import_text($version, 'commit', '/^[0-9a-f]{40,64}$/'),
            'hash' => bioco_docs_import_text($version, 'hash', '/^[0-9a-f]{64}$/'),
            'title' => bioco_docs_import_title(bioco_docs_import_text($version, 'title')),
            'content' => bioco_docs_import_content($version['content'], $slug),
        ];
    }
    $successor = bioco_docs_import_text($page, 'successor', '/^$|' . substr(BIOCO_DOCS_IMPORT_SLUG, 1));
    if ($successor === $slug) throw new InvalidArgumentException('Eine Seite kann nicht ihre eigene Nachfolgeseite sein: ' . $slug);
    $content = $page['content'];
    preg_match_all('/href="bioco-doc:([a-z0-9-]+)/', $content, $links);
    $strings = static fn(array $values) => array_values(array_filter($values, 'is_string'));
    return [
        'source' => $source . ':' . bioco_docs_import_text($page, 'key'),
        'slug' => $slug,
        'versions' => $versions,
        'old_paths' => array_values(array_unique(preg_grep('#^/[^\s?\#]*$#', $strings($page['old_paths'])))),
        'images' => $strings(array_map(static fn($image) => is_array($image) ? ($image['path'] ?? null) : null, $page['images'])),
        'old_images' => array_sum(array_map(static fn($version) => substr_count($version['content'], '<!-- wp:bioco/import-image'), array_slice($page['versions'], 0, -1))),
        'unresolved' => $strings($page['unresolved']),
        'targets' => array_values(array_unique($links[1])),
        // What the page looks like after the import. Keys as in bioco_docs_import_live().
        'state' => [
            'title' => bioco_docs_import_title(bioco_docs_import_text($page, 'title')),
            'content' => bioco_docs_import_content($content, $slug),
            'slug' => $slug, 'status' => 'private', 'section' => $section, 'order' => (string) $page['order'], 'archived' => $archived,
            'successor' => $successor,
        ],
    ];
}

/** The way WordPress itself would store it, so that a later comparison sees no change. */
function bioco_docs_import_stored(string $field, string $value): string {
    global $wpdb;
    if (str_starts_with((string) $wpdb->get_col_charset($wpdb->posts, $field), 'utf8') && $wpdb->get_col_charset($wpdb->posts, $field) !== 'utf8mb4') {
        $value = wp_encode_emoji($value);
    }
    return trim(wp_unslash(sanitize_post_field($field, wp_slash($value), 0, 'db')));
}

/** Titles are plain text in the bundle. */
function bioco_docs_import_title(string $title): string {
    return bioco_docs_import_stored('post_title', str_replace('<', '&lt;', trim(preg_replace('/\s+/u', ' ', $title))));
}

/** Resolves links and images, removes everything that an editor could not save, and allows only known blocks. */
function bioco_docs_import_content(string $content, string $slug): string {
    $content = preg_replace_callback('#<!-- wp:bioco/import-image (\{.*?\}) /-->#',
        static fn($match) => bioco_docs_import_image((array) json_decode($match[1], true)), $content);
    $content = preg_replace_callback('/href="bioco-doc:([a-z0-9-]+)/',
        static fn($match) => 'href="' . esc_url(bioco_docs_url($match[1])), $content);
    $content = bioco_docs_each_address($content, 'bioco_docs_shorten');
    $content = wp_kses(filter_block_content($content, 'post'), 'post');
    $allowed = array_diff(bioco_docs_blocks(), ['core/html']);
    $check = static function (array $blocks) use (&$check, $allowed, $slug): void {
        foreach ($blocks as $block) {
            if ($block['blockName'] === null && trim($block['innerHTML']) === '') continue;
            if (!in_array($block['blockName'], $allowed, true)) {
                throw new InvalidArgumentException(sprintf('Nicht erlaubter Block bei %s: %s', $slug, $block['blockName'] ?? 'Text ohne Block'));
            }
            $check($block['innerBlocks']);
        }
    };
    $check(parse_blocks($content));
    return bioco_docs_import_stored('post_content', $content);
}

/**
 * A bundle carries no files. A line with the name shows where an image was, and a person can
 * upload it there in the editor.
 *
 * @param array $image path as written in the source, alt
 */
function bioco_docs_import_image(array $image): string {
    $text = 'Bild nicht übernommen: ' . trim((string) ($image['alt'] ?? '') . ' (' . basename((string) ($image['path'] ?? '')) . ')');
    return '<!-- wp:paragraph --><p><em>' . esc_html($text) . '</em></p><!-- /wp:paragraph -->';
}

// --- Plan --------------------------------------------------------------------

/** Present state of a page, read from the database and not from a cache. */
function bioco_docs_import_live(int $page_id): array {
    clean_post_cache($page_id);
    $page = get_post($page_id);
    $state = ['title' => $page->post_title, 'content' => $page->post_content, 'slug' => $page->post_name, 'status' => $page->post_status];
    foreach (bioco_docs_import_fields() as $name => $key) $state[$name] = (string) get_post_meta($page_id, $key, true);
    return $state;
}

function bioco_docs_import_fields(): array {
    return ['section' => '_bioco_doc_section', 'order' => '_bioco_doc_order', 'archived' => '_bioco_doc_archived', 'successor' => '_bioco_doc_successor'];
}

/** Short form for storing and comparing. */
function bioco_docs_import_digest(array $state): array {
    return array_replace($state, ['content' => hash('sha256', $state['content'])]);
}

/** @return array action, id, reason, versions (new ones by position), leftover (interrupted new pages) */
function bioco_docs_import_plan_page(array $page): array {
    global $wpdb;
    $plan = ['action' => 'neu', 'id' => 0, 'reason' => '', 'versions' => $page['versions'], 'leftover' => [], 'state' => [], 'record' => []];
    foreach ($wpdb->get_results($wpdb->prepare(
        "SELECT p.ID, p.post_status FROM {$wpdb->posts} p JOIN {$wpdb->postmeta} m ON m.post_id = p.ID
         WHERE p.post_type = %s AND m.meta_key = %s AND BINARY m.meta_value = %s ORDER BY p.ID", BIOCO_DOCS_TYPE, BIOCO_DOCS_SOURCE, $page['source'])) as $row) {
        if ($row->post_status === 'auto-draft') $plan['leftover'][] = (int) $row->ID;
        else $plan['id'] = $plan['id'] ?: (int) $row->ID;
    }
    $conflict = static fn(string $reason) => ['action' => 'konflikt', 'reason' => $reason, 'versions' => []] + $plan;

    if ($plan['id']) {
        $plan['state'] = bioco_docs_import_live($plan['id']);
        $plan['record'] = (array) get_post_meta($plan['id'], BIOCO_DOCS_IMPORT, true);
        if ($plan['state']['status'] === 'trash') return $conflict('Die Seite liegt in WordPress im Papierkorb.');
        if (bioco_docs_edited_since_import($plan['id'])) return $conflict('Die Seite wurde seit dem letzten Import in WordPress geändert.');
        foreach (bioco_docs_import_digest($plan['state']) as $name => $value) {
            // While an update is interrupted, each field has either its old or its new value.
            $ours = [$plan['record']['fields'][$name] ?? null, $plan['record']['pending']['fields'][$name] ?? null];
            if (!in_array($value, $ours, true)) return $conflict('Die Seite wurde seit dem letzten Import in WordPress geändert.');
        }
        $stored = bioco_docs_git_versions($plan['id']);
        if ($stored !== array_slice(array_column($page['versions'], 'hash'), 0, count($stored))) {
            return $conflict('Der Git-Verlauf im Paket passt nicht zum bereits übernommenen Verlauf. Ist das Paket älter?');
        }
        $plan['versions'] = array_slice($page['versions'], count($stored), null, true);
    }
    $other = (int) $wpdb->get_var($wpdb->prepare(
        "SELECT ID FROM {$wpdb->posts} WHERE post_type = %s AND post_name = %s AND post_status <> 'auto-draft' AND ID <> %d LIMIT 1",
        BIOCO_DOCS_TYPE, $page['slug'], $plan['id']));
    if ($other) return $conflict(sprintf('Die Adresse gehört bereits der Seite «%s».', bioco_docs_title(get_post($other))));
    if (!$plan['id']) return $plan;

    $same = !$plan['versions'] && empty($plan['record']['pending']) && $plan['state'] === $page['state']
        && !array_diff($page['old_paths'], get_post_meta($plan['id'], BIOCO_DOCS_OLD_PATH));
    return ['action' => $same ? 'unverändert' : 'aktualisiert'] + $plan;
}

/** Preview: what would happen to each page, and what a person should know before. */
function bioco_docs_import_preview(array $bundle): array {
    $slugs = array_column($bundle, 'slug');
    return array_map(static function (array $page) use ($slugs): array {
        $plan = bioco_docs_import_plan_page($page);
        $missing = static fn(string $slug) => !in_array($slug, $slugs, true) && !bioco_docs_find($slug);
        $notes = $plan['reason'] !== '' ? [$plan['reason']] : [];
        if (!empty($plan['record']['pending']) && $plan['action'] !== 'konflikt') $notes[] = 'Ein unterbrochener Import wird abgeschlossen.';
        foreach ($page['unresolved'] as $address) $notes[] = 'Link ohne Ziel: ' . $address;
        foreach (array_filter($page['targets'], $missing) as $slug) $notes[] = 'Verlinkte Seite fehlt noch: ' . $slug;
        if ($page['state']['successor'] !== '' && $missing($page['state']['successor'])) $notes[] = 'Nachfolgeseite fehlt noch: ' . $page['state']['successor'];
        if ($page['state']['archived'] !== '' && $page['state']['successor'] === '') $notes[] = 'Archivseite ohne Nachfolgeseite';
        foreach ($page['images'] as $path) $notes[] = 'Bild nicht übernommen: ' . $path;
        if ($page['old_images'] && $plan['versions']) $notes[] = $page['old_images'] . ' Bilder in älteren Fassungen nicht übernommen';
        return ['slug' => $page['slug'], 'title' => bioco_docs_import_plain($page['state']['title']), 'section' => $page['state']['archived'] !== '' ? 'Archiv' : $page['state']['section'],
            'action' => $plan['action'], 'versions' => count($plan['versions']), 'notes' => $notes];
    }, $bundle);
}

function bioco_docs_import_plain(string $title): string {
    return html_entity_decode($title, ENT_QUOTES | ENT_HTML5, 'UTF-8');
}

/** @return array<string, int> Number of pages by action. */
function bioco_docs_import_count(array $rows): array {
    return array_count_values(array_column($rows, 'action'));
}

// --- Writing -----------------------------------------------------------------

function bioco_docs_import_running(?bool $change = null): bool {
    static $running = false;
    return $running = $change ?? $running;
}

/** The import saves its versions itself. This stops only the automatic ones, and deletes none. */
add_filter('wp_bioco_doc_revisions_to_keep', 'bioco_docs_import_pause_versions', PHP_INT_MAX);
function bioco_docs_import_pause_versions($number) {
    return bioco_docs_import_running() ? 0 : $number;
}

/** Imports all pages without a conflict. @return array[] Like the preview, with the result. */
function bioco_docs_import_apply(array $bundle): array {
    if (!current_user_can('manage_options')) throw new RuntimeException('Nur Administratoren importieren.');
    global $wpdb;
    $locked = $wpdb->reconnect_retries === 0; // An earlier save of this request keeps its lock.
    if (!bioco_docs_lock()) throw new RuntimeException('Ein anderer Import läuft gerade.');
    ignore_user_abort(true);
    if (function_exists('set_time_limit')) set_time_limit(0);
    bioco_docs_import_running(true);
    try {
        $rows = bioco_docs_import_preview($bundle);
        foreach ($bundle as $index => $page) {
            try {
                $plan = bioco_docs_import_plan_page($page);
                if ($plan['action'] === 'neu') bioco_docs_import_create($page, $plan);
                if ($plan['action'] === 'aktualisiert') bioco_docs_import_update($page, $plan);
                $rows[$index]['action'] = $plan['action'];
                if ($plan['action'] === 'konflikt' && !in_array($plan['reason'], $rows[$index]['notes'], true)) $rows[$index]['notes'][] = $plan['reason'];
            } catch (RuntimeException $error) {
                $rows[$index]['action'] = 'fehler';
                array_unshift($rows[$index]['notes'], $error->getMessage());
            }
        }
        return $rows;
    } finally {
        bioco_docs_import_running(false);
        if (!$locked) bioco_docs_lock(null);
    }
}

/** A new page is invisible until its last step, and an interrupted one starts again. */
function bioco_docs_import_create(array $page, array $plan): void {
    foreach ($plan['leftover'] as $id) wp_delete_post($id, true);
    $id = wp_insert_post(['post_type' => BIOCO_DOCS_TYPE, 'post_status' => 'auto-draft', 'post_title' => 'Import',
        'meta_input' => [BIOCO_DOCS_SOURCE => wp_slash($page['source'])]], true);
    if (is_wp_error($id) || !$id) throw new RuntimeException('Die Seite konnte nicht angelegt werden.');
    bioco_docs_import_write_meta($id, BIOCO_DOCS_SOURCE, $page['source']);
    $draft = array_replace($page['state'], ['status' => 'auto-draft']);
    $dates = bioco_docs_import_dates($id, $page, $plan['versions']);
    // WordPress removes automatic drafts a week after their creation. Until the page is
    // complete, it therefore keeps today's date and not the one of its first commit.
    bioco_docs_import_write_row($id, $draft, $dates['page']);
    bioco_docs_import_write_fields($id, $page);
    bioco_docs_import_write_versions($id, $page, $plan['versions'], $dates);
    bioco_docs_import_write_meta($id, BIOCO_DOCS_IMPORT, ['fields' => bioco_docs_import_digest($page['state'])]);
    bioco_docs_import_write_row($id, $page['state'], $dates['page'], $dates['versions'][0] ?? $dates['page']);
    bioco_docs_import_verify($id, $page);
}

/** First the note, then the text, then the rest. */
function bioco_docs_import_update(array $page, array $plan): void {
    $id = $plan['id'];
    // Dates are fixed once. By its date a repetition recognises an incomplete version.
    $dates = bioco_docs_import_dates($id, $page, $plan['versions'], $plan['record']['pending'] ?? []);
    $before = bioco_docs_import_digest($plan['state']);
    bioco_docs_import_write_meta($id, BIOCO_DOCS_IMPORT, ['fields' => $before,
        'pending' => ['fields' => bioco_docs_import_digest($page['state']), 'dates' => $dates]]);
    $row = array_flip(['title', 'content', 'slug', 'status']);
    if (array_intersect_key($plan['state'], $row) !== array_intersect_key($page['state'], $row) || get_post($id)->post_modified_gmt !== $dates['page']) {
        try {
            bioco_docs_import_write_row($id, $page['state'], $dates['page']);
        } catch (RuntimeException $error) {
            if (empty($plan['record']['pending'])) bioco_docs_import_write_meta($id, BIOCO_DOCS_IMPORT, ['fields' => $before]);
            throw $error;
        }
    }
    bioco_docs_import_write_fields($id, $page);
    bioco_docs_import_write_versions($id, $page, $plan['versions'], $dates);
    bioco_docs_remove_unfinished($id);
    bioco_docs_import_verify($id, $page);
    bioco_docs_import_write_meta($id, BIOCO_DOCS_IMPORT, ['fields' => bioco_docs_import_digest($page['state'])]);
}

/**
 * Dates of the new versions by position, and of the page. WordPress sorts versions by date,
 * so each one is later than all before it, even if a commit is older than the last import.
 */
function bioco_docs_import_dates(int $page_id, array $page, array $versions, array $pending = []): array {
    global $wpdb;
    $last = (string) $wpdb->get_var($wpdb->prepare(
        "SELECT MAX(post_date_gmt) FROM {$wpdb->posts} WHERE post_parent = %d AND post_type = 'revision'", $page_id));
    $after = static fn(string $gmt, string $last) => $last !== '' && $gmt <= $last ? gmdate('Y-m-d H:i:s', strtotime($last . ' +0000') + 1) : $gmt;
    $known = $pending['dates'] ?? [];
    $dates = $known['versions'] ?? [];
    foreach ($versions as $position => $version) {
        $dates[$position] ??= $after($version['gmt'], $last);
        $last = max($last, $dates[$position]);
    }
    // If the page is exactly the last version from Git, it also has its date.
    $from_git = $versions && bioco_docs_import_git_state($page, end($versions)) === $page['state'];
    // The interrupted import keeps its page date only for the same page and versions. A newer bundle
    // can bring others, and the last version may already exist with that date.
    $same = ($pending['fields'] ?? null) === bioco_docs_import_digest($page['state']) && !array_diff_key($versions, $known['versions'] ?? []);
    $page_date = $same ? $known['page'] ?? null : null;
    return ['versions' => $dates, 'page' => $page_date ?? ($from_git ? end($dates) : $after(current_time('mysql', true), $last))];
}

/** The page at the time of a commit: classified as today, not yet archived. */
function bioco_docs_import_git_state(array $page, array $version): array {
    return array_replace($page['state'], ['title' => $version['title'], 'content' => $version['content'], 'archived' => '', 'successor' => '']);
}

/** Writes the page and reads it back. If the database has stored something else, the old row returns. */
function bioco_docs_import_write_row(int $page_id, array $state, string $gmt, ?string $created = null): void {
    global $wpdb;
    $values = ['post_title' => $state['title'], 'post_content' => $state['content'], 'post_name' => $state['slug'], 'post_status' => $state['status'],
        'post_modified' => get_date_from_gmt($gmt), 'post_modified_gmt' => $gmt];
    if ($created !== null) $values += ['post_date' => get_date_from_gmt($created), 'post_date_gmt' => $created];
    $read = static fn() => $wpdb->get_row($wpdb->prepare('SELECT ' . implode(', ', array_keys($values)) . " FROM {$wpdb->posts} WHERE ID = %d", $page_id), ARRAY_A);
    $before = $read();
    $wpdb->update($wpdb->posts, $values, ['ID' => $page_id]);
    $stored = $read();
    if ($before && $stored !== $values && $stored !== $before) $wpdb->update($wpdb->posts, $before, ['ID' => $page_id]);
    clean_post_cache($page_id);
    if ($stored !== $values) throw new RuntimeException('Die Seite konnte nicht gespeichert werden.');
}

/** Writes metadata of a page or version and reads it back from the database. */
function bioco_docs_import_write_meta(int $post_id, string $key, $value): void {
    update_metadata('post', $post_id, $key, wp_slash($value));
    wp_cache_delete($post_id, 'post_meta');
    $stored = get_metadata_raw('post', $post_id, $key);
    if (!is_array($stored) || count($stored) !== 1 || maybe_serialize($stored[0]) !== (string) maybe_serialize($value)) {
        throw new RuntimeException('Eine Angabe wurde nicht gespeichert: ' . $key);
    }
}

function bioco_docs_import_write_fields(int $page_id, array $page): void {
    foreach (bioco_docs_import_fields() as $name => $key) bioco_docs_import_write_meta($page_id, $key, $page['state'][$name]);
    // Old addresses only grow. A redirect that once worked should keep working.
    foreach (array_diff($page['old_paths'], get_post_meta($page_id, BIOCO_DOCS_OLD_PATH)) as $path) {
        add_post_meta($page_id, BIOCO_DOCS_OLD_PATH, wp_slash($path));
    }
}

/** New versions from Git, then one by the importing person if the page differs from the last one. */
function bioco_docs_import_write_versions(int $page_id, array $page, array $versions, array $dates): void {
    $fields = static function (array $state): array {
        $meta = [];
        foreach (bioco_docs_import_fields() as $name => $key) $meta[$key] = $state[$name];
        return $meta;
    };
    foreach ($versions as $position => $version) {
        $state = bioco_docs_import_git_state($page, $version);
        bioco_docs_put_version($page_id, ['title' => $state['title'], 'content' => $state['content'], 'gmt' => $dates['versions'][$position], 'meta' => $fields($state) + [
            // Names from Git are only text. They never point to an account.
            BIOCO_DOCS_VERSION_AUTHOR => $version['author'], BIOCO_DOCS_VERSION_USER => 0, BIOCO_DOCS_VERSION_STATUS => $state['status'],
            BIOCO_DOCS_VERSION_COMMIT => $version['commit'], BIOCO_DOCS_VERSION_DATE => $version['gmt'],
            BIOCO_DOCS_VERSION_GIT => $position . ':' . $version['hash'],
        ]]);
    }
    $state = $page['state'];
    $final = ['title' => $state['title'], 'content' => $state['content'], 'gmt' => $dates['page']];
    $latest = bioco_docs_latest_version($page_id);
    if ($latest) {
        $saved = ['title' => $latest->post_title, 'content' => $latest->post_content, 'slug' => $state['slug'],
            'status' => (string) get_metadata('post', $latest->ID, BIOCO_DOCS_VERSION_STATUS, true)];
        foreach (bioco_docs_import_fields() as $name => $key) $saved[$name] = (string) get_metadata('post', $latest->ID, $key, true);
        if ($saved === $state) return;
    }
    $person = wp_get_current_user();
    bioco_docs_put_version($page_id, $final + ['meta' => $fields($state) + [
        BIOCO_DOCS_VERSION_AUTHOR => $person->display_name, BIOCO_DOCS_VERSION_USER => $person->ID, BIOCO_DOCS_VERSION_STATUS => $state['status'],
    ]]);
}

function bioco_docs_import_verify(int $page_id, array $page): void {
    if (bioco_docs_import_live($page_id) !== $page['state'] || array_diff($page['old_paths'], get_post_meta($page_id, BIOCO_DOCS_OLD_PATH))) throw new RuntimeException('Die gespeicherte Seite weicht vom Paket ab. Bitte erneut importieren und die Vorschau prüfen.');
}
