<?php
/**
 * Where the files of the documentation lie: in the home directory of the hosting account,
 * which no web server publishes. Releases, image converters and other plugins do not know
 * this place. If it is not certainly private, there is none.
 */

if (!defined('ABSPATH')) exit;

const BIOCO_DOCS_OWNER = '.owner';

/**
 * Identity of this installation. A copy has another path or address, so it gets its own
 * directory and never touches the files of the original.
 */
function bioco_docs_installation(): string {
    $address = preg_replace('#^https?://#', '', strtolower(untrailingslashit((string) get_option('siteurl'))));
    return substr(hash('sha256', bioco_docs_real_path(ABSPATH) . "\n" . $address), 0, 20);
}

/** @return string|WP_Error Absolute path. The directory may not exist yet. */
function bioco_docs_storage() {
    $home = bioco_docs_home();
    if ($home === null) return bioco_docs_storage_error('Das Benutzerverzeichnis des Hostings lässt sich nicht sicher bestimmen.');
    $path = $home . '/bioco-docs-files-' . bioco_docs_installation();
    if (defined('BIOCO_DOCS_FILES_DIR')) {
        $path = untrailingslashit(wp_normalize_path((string) BIOCO_DOCS_FILES_DIR));
        if (preg_match('#(^|/)\.\.?(/|$)#', $path) || !str_starts_with(bioco_docs_real_path($path), $home . '/')) {
            return bioco_docs_storage_error('BIOCO_DOCS_FILES_DIR muss ein vollständiger Pfad im Benutzerverzeichnis des Hostings sein.');
        }
    }
    if (is_link($path) || bioco_docs_is_published($path, $home)) {
        return bioco_docs_storage_error('Er läge in einem Verzeichnis, das öffentlich sein kann.');
    }
    $path = bioco_docs_real_path($path);
    if (is_dir($path) && !bioco_docs_owns($path)) return bioco_docs_storage_error('Das Verzeichnis gehört zu einer anderen Installation.');
    return $path;
}

function bioco_docs_storage_error(string $reason): WP_Error {
    return new WP_Error('bioco_docs_storage', 'Der geschützte Dateispeicher der Dokumentation ist nicht verfügbar. ' . $reason, ['status' => 503]);
}

/** Resolved home directory of the account that runs PHP, or null if that is in doubt. */
function bioco_docs_home(): ?string {
    $home = function_exists('posix_getpwuid') && function_exists('posix_geteuid')
        ? (posix_getpwuid(posix_geteuid())['dir'] ?? '') : (string) getenv('HOME');
    $home = untrailingslashit(wp_normalize_path((string) $home));
    if (!path_is_absolute($home) || !is_dir($home)) return null;
    $real = bioco_docs_real_path($home);
    $inside = static fn($path) => str_starts_with($path, $home . '/') || str_starts_with($path, $real . '/');
    // The site must lie in it both as addressed and after resolving links. This also
    // excludes a home directory that is itself published.
    return $real !== '' && $inside(untrailingslashit(wp_normalize_path(ABSPATH))) && $inside(bioco_docs_real_path(ABSPATH))
        && !in_array($real, bioco_docs_web_roots(), true) ? $real : null;
}

/** @return string[] Directories that are known to be published. */
function bioco_docs_web_roots(): array {
    $roots = [ABSPATH, WP_CONTENT_DIR];
    if (!empty($_SERVER['DOCUMENT_ROOT'])) $roots[] = (string) $_SERVER['DOCUMENT_ROOT'];
    // WordPress in a subdirectory of the site.
    $folder = untrailingslashit((string) parse_url(site_url(), PHP_URL_PATH));
    if ($folder !== '' && str_ends_with(untrailingslashit(ABSPATH), $folder)) $roots[] = substr(untrailingslashit(ABSPATH), 0, -strlen($folder));
    return array_values(array_unique(array_map('bioco_docs_real_path', $roots)));
}

/** Whether a site could publish a path below the home directory, as written or resolved. */
function bioco_docs_is_published(string $path, string $home): bool {
    foreach ([$path, bioco_docs_real_path($path)] as $place) {
        foreach (bioco_docs_web_roots() as $root) {
            if (str_starts_with($place . '/', $root . '/') || str_starts_with($root . '/', $place . '/')) return true;
        }
        for ($folder = $place; strlen($folder) > strlen($home) && dirname($folder) !== $folder; $folder = dirname($folder)) {
            if (in_array(strtolower(basename($folder)), ['public_html', 'www', 'htdocs', 'httpdocs'], true)) return true;
            // The storage has its own .htaccess.
            foreach ($folder === $place ? ['index.php', 'index.html', 'wp-config.php'] : ['index.php', 'index.html', 'wp-config.php', '.htaccess'] as $sign) {
                if (@file_exists($folder . '/' . $sign)) return true;
            }
        }
    }
    return false;
}

/** An empty directory may be prepared by hand. Any other needs the mark of this installation. */
function bioco_docs_owns(string $storage): bool {
    $owner = @file_get_contents($storage . '/' . BIOCO_DOCS_OWNER);
    return $owner === false ? @scandir($storage) === ['.', '..'] : trim($owner) === bioco_docs_installation();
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
    if ((is_dir($storage) || @mkdir($storage, 0700, true)) && !is_file($storage . '/' . BIOCO_DOCS_OWNER)) {
        @file_put_contents($storage . '/' . BIOCO_DOCS_OWNER, bioco_docs_installation());
        // Not the protection itself. It helps if a later setup publishes this directory.
        @file_put_contents($storage . '/.htaccess',
            "<IfModule mod_authz_core.c>\nRequire all denied\n</IfModule>\n<IfModule !mod_authz_core.c>\nDeny from all\n</IfModule>\n");
    }
    $folder = $storage . '/' . bin2hex(random_bytes(16));
    // Checked again, now that the directory exists.
    if (!is_file($storage . '/' . BIOCO_DOCS_OWNER) || bioco_docs_storage() !== $storage || !@mkdir($folder, 0700)) {
        return bioco_docs_storage_error('Das Verzeichnis lässt sich nicht anlegen.');
    }
    return $folder;
}

/** Directory of one file, or null if it is missing or not exactly where it belongs. */
function bioco_docs_folder(string $name): ?string {
    $storage = bioco_docs_storage();
    if (is_wp_error($storage) || !preg_match('/^[a-f0-9]{32}$/D', $name)) return null;
    $folder = $storage . '/' . $name;
    return is_dir($folder) && !is_link($folder) && bioco_docs_real_path($folder) === $folder ? $folder : null;
}

/** Whether nothing of a file is left. Follows no links and removes nothing but plain files. */
function bioco_docs_remove_folder(string $name): bool {
    $storage = bioco_docs_storage();
    if (is_wp_error($storage) || !preg_match('/^[a-f0-9]{32}$/D', $name)) return false;
    if (!file_exists($storage . '/' . $name) && !is_link($storage . '/' . $name)) return true;
    $folder = bioco_docs_folder($name);
    if ($folder === null) return false;
    $files = array_map(static fn($file) => $folder . '/' . $file, array_diff((array) @scandir($folder), ['.', '..']));
    foreach ($files as $file) if (is_link($file) || !is_file($file)) return false;
    foreach ($files as $file) if (!@unlink($file)) return false;
    return @rmdir($folder);
}

/** Bytes in use, including anything a failed upload left behind. */
function bioco_docs_storage_used(): int {
    $storage = bioco_docs_storage();
    return is_wp_error($storage) ? 0 : (int) array_sum(array_map(static fn($file) => (int) @filesize($file), glob($storage . '/*/*') ?: []));
}
