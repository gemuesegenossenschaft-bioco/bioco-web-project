<?php
/** Replace legacy marker leaves only; preserve surrounding editorial blocks. */
if (!defined('ABSPATH')) exit;

function bioco_import_native_tree(array $blocks, int &$count): array {
    foreach ($blocks as &$block) {
        if (($block['blockName'] ?? '') === 'divi/text') {
            $html = $block['attrs']['content']['innerContent']['desktop']['value'] ?? '';
            if (is_string($html) && str_contains($html, 'bioco-dynamic')) {
                $tag = new WP_HTML_Tag_Processor($html);
                if (!$tag->next_tag(['tag_name' => 'DIV', 'class_name' => 'bioco-dynamic'])) {
                    throw new RuntimeException('Invalid legacy module marker.');
                }
                // A mixed editorial text module cannot safely become one native module.
                if (!preg_match('~^\s*<div\b[^>]*>\s*</div>\s*$~s', $html)) {
                    throw new RuntimeException('Legacy marker shares a text module with editorial content.');
                }
                $component = $tag->get_attribute('data-bioco-component');
                if (!is_string($component) || !isset(bioco_dynamic_components()[$component])) {
                    throw new RuntimeException('Unknown legacy component.');
                }
                $encoded = $tag->get_attribute('data-bioco-props');
                $decoded = is_string($encoded) ? base64_decode($encoded, true) : false;
                $values = $decoded !== false ? json_decode($decoded, true) : null;
                if (!is_array($values)) throw new RuntimeException('Invalid legacy component values.');
                $fields = array_diff_key($values, ['anchor' => true, 'className' => true]);
                $validated = bioco_native_validate_values($component, $fields);
                if (is_wp_error($validated)) throw new RuntimeException($validated->get_error_message());
                $attrs = $block['attrs'];
                unset($attrs['content']);
                foreach ($fields as $field => $value) {
                    $attrs[$field] = ['innerContent' => ['desktop' => ['value' => $value]]];
                }
                if (!empty($values['anchor'])) $attrs['module']['advanced']['htmlAttributes']['desktop']['value']['id'] = $values['anchor'];
                if (!empty($values['className'])) {
                    $existing = $attrs['module']['advanced']['htmlAttributes']['desktop']['value']['class'] ?? '';
                    $attrs['module']['advanced']['htmlAttributes']['desktop']['value']['class'] = trim($existing . ' ' . $values['className']);
                }
                $block = bioco_import_divi_block('bioco-divi/' . str_replace('_', '-', $component), $attrs);
                $count++;
            }
        }
        if (!empty($block['innerBlocks'])) $block['innerBlocks'] = bioco_import_native_tree($block['innerBlocks'], $count);
    }
    return $blocks;
}

function bioco_import_native_content(string $content): array {
    $count = 0;
    $blocks = bioco_import_native_tree(parse_blocks($content), $count);
    return [$count ? serialize_blocks($blocks) : $content, $count];
}

/**
 * Compare-and-swap works on staging's MyISAM tables as well as InnoDB.
 * $options lists stored option values (null: no such row) the content was computed
 * from. They are compared in the same statement, so no save can slip in between.
 */
/** Replace the content only if the page and the given option rows are still the ones that were read. */
function bioco_import_native_update($page, string $content, array $options = []): void {
    global $wpdb;
    $unchanged = '';
    foreach ($options as $name => $value) {
        $unchanged .= $value === null
            ? $wpdb->prepare(" AND NOT EXISTS (SELECT 1 FROM {$wpdb->options} WHERE option_name = %s)", $name)
            : $wpdb->prepare(" AND EXISTS (SELECT 1 FROM {$wpdb->options} WHERE option_name = %s AND BINARY option_value = BINARY %s)", $name, $value);
    }
    // BINARY prevents a case/accent-insensitive database collation accepting an edit.
    $updated = $wpdb->query($wpdb->prepare(
        // Type, status and date also catch changes that leave the content alone, such as the trash.
        "UPDATE {$wpdb->posts} SET post_content = %s, post_modified = %s, post_modified_gmt = %s WHERE ID = %d AND BINARY post_content = BINARY %s AND post_type = %s AND post_status = %s AND post_modified = %s",
        $content, current_time('mysql'), current_time('mysql', true), $page->ID, $page->post_content, $page->post_type, $page->post_status, $page->post_modified
    ) . $unchanged);
    if ($updated === false) throw new RuntimeException('Cannot save migrated page: ' . $page->post_name);
    if ($updated !== 1) throw new RuntimeException('Concurrent edit: ' . $page->post_name);
}

function bioco_import_native_save($page, string $content): void {
    bioco_import_native_update($page, $content);
    clean_post_cache($page->ID);
    // Retain the pre-migration content as a normal WordPress revision. This uses
    // the captured post rather than re-reading a row another editor may now save.
    if (wp_revisions_enabled($page)) {
        $revision = _wp_put_post_revision($page);
        if (is_wp_error($revision)) throw new RuntimeException('Page migrated, but revision failed: ' . $page->post_name);
    }
}

/** Save the captured page as a revision before it is changed, and prove in the database that nothing was filtered out. */
function bioco_import_native_revision($page): int {
    global $wpdb;
    try { $id = _wp_put_post_revision($page); }
    catch (Throwable $error) { throw new RuntimeException('Fehler beim Sichern des alten Stands: ' . $error->getMessage() . ' Die Seite ist nicht geändert, eine Revision kann schon angelegt sein.'); }
    $id = is_wp_error($id) ? 0 : (int) $id;
    // Not get_post(): the object cache may still hold what was meant to be saved.
    if ($id > 0 && (int) $wpdb->get_var($wpdb->prepare(
        "SELECT COUNT(*) FROM {$wpdb->posts} WHERE ID = %d AND post_type = 'revision' AND post_parent = %d AND BINARY post_content = BINARY %s",
        $id, $page->ID, $page->post_content
    )) === 1) return $id;
    throw new RuntimeException('Der alte Stand liess sich nicht unverändert als Revision sichern. Mit --user=<Administrator> versuchen. Die Seite ist nicht geändert.' . ($id > 0 ? bioco_import_native_revision_discard($id) : ''));
}

/** Remove a revision that is not needed. Returns a note for the error message if it stays. */
function bioco_import_native_revision_discard(int $id): string {
    global $wpdb;
    try { wp_delete_post_revision($id); } catch (Throwable $error) {}
    $left = $wpdb->get_var($wpdb->prepare("SELECT COUNT(*) FROM {$wpdb->posts} WHERE ID = %d", $id));
    return $left === null || (int) $left > 0 ? ' Die Revision ' . $id . ' ist noch vorhanden.' : '';
}

/** What the database holds now: true for the new content, false for any other, null if it cannot be read. */
function bioco_import_native_written(int $id, string $content): ?bool {
    global $wpdb;
    try { $saved = $wpdb->get_var($wpdb->prepare("SELECT post_content FROM {$wpdb->posts} WHERE ID = %d", $id)); }
    catch (Throwable $error) { return null; }
    return is_string($saved) ? $saved === $content : null;
}

/** Divi silently keeps its CSS files when no user with edit_posts is set, which is the default in WP-CLI. */
function bioco_import_divi_cache_check(): void {
    foreach (['remove_static_resources', 'get_cache_directory', 'is_file_stale', 'can_write_to_filesystem'] as $method) {
        if (!is_callable(['ET_Core_PageResource', $method])) throw new RuntimeException('Divis CSS-Cache ist nicht erreichbar. Nichts geändert.');
    }
    if (!current_user_can('edit_posts')) throw new RuntimeException('--apply braucht --user=<Login> mit Bearbeitungsrecht, sonst leert Divi seinen CSS-Cache nicht. Nichts geändert.');
    if (!ET_Core_PageResource::can_write_to_filesystem()) throw new RuntimeException('Divi kann seinen CSS-Cache nicht schreiben. Nichts geändert.');
}

/**
 * The direct UPDATE skips save_post, so clear what Divi would clear there. Divi ignores failed
 * file writes, so afterwards look at every file it clears for a page. A file a visitor rebuilt
 * in between is reported too: its date does not prove which content it was built from.
 */
function bioco_import_divi_cache_clear(int $id): void {
    $confirmed = did_action('et_core_static_resources_removed');
    ET_Core_PageResource::remove_static_resources($id, 'all');
    if (did_action('et_core_static_resources_removed') <= $confirmed) throw new RuntimeException('Divi hat das Leeren des CSS-Caches nicht bestätigt.');
    clearstatcache();
    $root = rtrim(ET_Core_PageResource::get_cache_directory(), '/');
    if (!is_dir($root)) return;
    foreach (new RecursiveIteratorIterator(new RecursiveDirectoryIterator($root, FilesystemIterator::SKIP_DOTS | FilesystemIterator::FOLLOW_SYMLINKS)) as $path => $file) {
        $name = basename($path);
        if (!str_starts_with($name, 'et-') || !str_ends_with($name, '.css')) continue;
        $own = dirname($path) === $root || str_starts_with($path, $root . '/' . $id . '/') || preg_match('/(?:tb|tb-for|wpe)-' . $id . '(?!\d)/', $name);
        if ($own && is_file($path) && !ET_Core_PageResource::is_file_stale($path)) {
            throw new RuntimeException('Altes CSS der Seite ist noch gültig: ' . $name . '.');
        }
    }
}
