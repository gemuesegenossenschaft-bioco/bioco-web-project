<?php
/**
 * Where the files of the documentation lie: outside every directory that the web server
 * publishes. Releases, image converters and other plugins do not know this place.
 */

if (!defined('ABSPATH')) exit;

/**
 * BIOCO_DOCS_FILES_DIR, or a directory beside the web root. An error if the web server
 * could publish it, because no file is better than a public one.
 *
 * @return string|WP_Error Absolute path. The directory may not exist yet.
 */
function bioco_docs_storage() {
    $roots = bioco_docs_web_roots();
    if (defined('BIOCO_DOCS_FILES_DIR')) {
        $path = wp_normalize_path((string) BIOCO_DOCS_FILES_DIR);
        if (!path_is_absolute($path) || preg_match('#(^|/)\.\.?(/|$)#', $path)) {
            return new WP_Error('bioco_docs_storage', 'BIOCO_DOCS_FILES_DIR ist kein absoluter Pfad.', ['status' => 503]);
        }
    } else {
        // Hosts with cPanel put further sites into public_html, so go above that.
        $outside = preg_replace('#/public_html(/.*)?$#', '', $roots[0], 1, $nested);
        $base = $nested ? $outside : dirname($roots[0]);
        // The name keeps production and staging on one account apart.
        $name = preg_replace('/[^A-Za-z0-9._-]+/', '-', trim(substr($roots[0], strlen($base)), '/'));
        $path = untrailingslashit($base) . '/bioco-docs-files/' . $name;
    }
    $path = bioco_docs_real_path($path);
    foreach ($roots as $root) {
        if ($path === $root || str_starts_with($path, trailingslashit($root))) $public = true;
    }
    if (isset($public) || str_contains($path . '/', '/public_html/')) {
        return new WP_Error('bioco_docs_storage_public',
            'Der Dateispeicher der Dokumentation läge in einem öffentlichen Verzeichnis. BIOCO_DOCS_FILES_DIR muss ausserhalb liegen.', ['status' => 503]);
    }
    return $path;
}

/** @return string[] Published directories. The first one is the same on the web and in WP-CLI. */
function bioco_docs_web_roots(): array {
    $root = untrailingslashit(bioco_docs_real_path(ABSPATH));
    // WordPress in a subdirectory of the site.
    $folder = untrailingslashit((string) parse_url(site_url(), PHP_URL_PATH));
    if ($folder !== '' && str_ends_with($root, $folder)) $root = substr($root, 0, -strlen($folder));
    $roots = [$root, bioco_docs_real_path(ABSPATH), bioco_docs_real_path(WP_CONTENT_DIR)];
    if (!empty($_SERVER['DOCUMENT_ROOT'])) $roots[] = bioco_docs_real_path((string) $_SERVER['DOCUMENT_ROOT']);
    return array_values(array_unique(array_map('untrailingslashit', $roots)));
}

/** Resolves symlinks, also for a path whose end does not exist yet. */
function bioco_docs_real_path(string $path): string {
    $path = untrailingslashit(wp_normalize_path($path));
    for ($rest = '', $known = $path; $known !== '' && $known !== dirname($known); $known = dirname($known)) {
        $real = @realpath($known);
        if ($real !== false) return untrailingslashit(wp_normalize_path($real)) . $rest;
        $rest = '/' . basename($known) . $rest;
    }
    return $path;
}

/** Creates the directory for one new file. Only the account of the site may open it. @return string|WP_Error */
function bioco_docs_new_folder() {
    $storage = bioco_docs_storage();
    if (is_wp_error($storage)) return $storage;
    $folder = $storage . '/' . bin2hex(random_bytes(16));
    // Resolved again after creation, in case something in the path is a link.
    if (!@mkdir($folder, 0700, true) || bioco_docs_real_path($folder) !== $folder) {
        return new WP_Error('bioco_docs_storage', 'Der geschützte Dateispeicher ist nicht verfügbar. Bitte die Administration informieren.', ['status' => 503]);
    }
    // Not the protection itself. It helps if a later setup publishes this directory.
    if (!file_exists($storage . '/.htaccess')) {
        @file_put_contents($storage . '/.htaccess',
            "<IfModule mod_authz_core.c>\nRequire all denied\n</IfModule>\n<IfModule !mod_authz_core.c>\nDeny from all\n</IfModule>\n");
    }
    return $folder;
}

function bioco_docs_remove_folder(string $folder): void {
    foreach ((array) glob($folder . '/*') as $file) @unlink($file);
    @rmdir($folder);
}
