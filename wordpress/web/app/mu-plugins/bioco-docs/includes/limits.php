<?php
/** What an account may upload, and what counts as a valid picture or PDF. */

if (!defined('ABSPATH')) exit;

/** Bytes, except: files per account and hour, pixels per picture, seconds to wait for another upload. */
function bioco_docs_file_limits(): array {
    $limits = ['image' => 10 * MB_IN_BYTES, 'pdf' => 25 * MB_IN_BYTES, 'total' => 2 * GB_IN_BYTES,
        'hourly' => 60, 'pixels' => 40000000, 'wait' => 5];
    return array_merge($limits, (array) apply_filters('bioco_docs_file_limits', $limits));
}

/**
 * Runs one upload at a time for the whole installation, because reading a picture needs
 * much memory. The database frees the lock by itself when a request ends or fails.
 */
function bioco_docs_one_at_a_time(callable $work) {
    global $wpdb;
    $lock = 'bioco_docs_' . bioco_docs_installation();
    if ($wpdb->get_var($wpdb->prepare('SELECT GET_LOCK(%s, %d)', $lock, bioco_docs_file_limits()['wait'])) !== '1') {
        return new WP_Error('bioco_docs_file_busy', 'Gerade wird eine andere Datei verarbeitet. Bitte in einer Minute nochmals versuchen.', ['status' => 503]);
    }
    // The lock ends with its connection. WordPress would connect again and go on without it.
    // Without attempts the request ends there instead.
    $retries = $wpdb->reconnect_retries;
    $wpdb->reconnect_retries = 0;
    try {
        return $work();
    } finally {
        $wpdb->reconnect_retries = $retries;
        $wpdb->query($wpdb->prepare('SELECT RELEASE_LOCK(%s)', $lock));
    }
}

/** Counts every attempt, also refused ones. Call it inside the lock. */
function bioco_docs_within_hourly_limit(int $account): bool {
    $key = 'bioco_docs_uploads_' . $account;
    [$start, $count] = get_transient($key) ?: [time(), 0];
    if ($count >= bioco_docs_file_limits()['hourly']) return false;
    set_transient($key, [$start, $count + 1], max(1, $start + HOUR_IN_SECONDS - time()));
    return true;
}

/** The content decides, and the extension must agree with it. @return string|WP_Error Type. */
function bioco_docs_file_check(string $path, string $name) {
    $refuse = static fn($code, $message) => new WP_Error('bioco_docs_file_' . $code, $message, ['status' => 400]);
    $limits = bioco_docs_file_limits();
    $size = is_file($path) ? (int) filesize($path) : 0;
    $image = $size > 0 ? @getimagesize($path) : false;
    $found = $image ? $image['mime'] : ($size > 0 && file_get_contents($path, false, null, 0, 5) === '%PDF-' ? 'application/pdf' : '');
    if (!in_array($found, bioco_docs_file_types(), true)) return $refuse('type', 'Erlaubt sind Bilder (JPG, PNG, GIF, WebP) und PDF.');
    if ((bioco_docs_file_types()[pathinfo($name, PATHINFO_EXTENSION)] ?? '') !== $found) return $refuse('type', 'Die Endung passt nicht zum Inhalt der Datei.');
    $most = $limits[$image ? 'image' : 'pdf'];
    if ($size > $most) return $refuse('size', sprintf($image ? 'Ein Bild darf höchstens %s gross sein.' : 'Ein PDF darf höchstens %s gross sein.', size_format($most)));
    if (!$image) return bioco_docs_is_pdf($path, $size) ? $found : $refuse('broken', 'Das PDF ist beschädigt oder unvollständig. Bitte neu als PDF speichern.');
    if ($image[0] * $image[1] > $limits['pixels']) {
        return $refuse('large', sprintf('Das Bild hat mehr als %d Megapixel. Bitte zuerst verkleinern.', $limits['pixels'] / 1000000));
    }
    return wp_image_editor_supports(['mime_type' => $found]) ? $found : $refuse('unchecked', 'Der Server kann dieses Bildformat nicht prüfen. Bitte als JPG oder PNG speichern.');
}

/** Follows the structure that every PDF reader needs: header, end, cross-reference table, root. */
function bioco_docs_is_pdf(string $path, int $size): bool {
    if (!preg_match('/^%PDF-[12]\.\d[\r\n ]/', (string) file_get_contents($path, false, null, 0, 16))) return false;
    $end = (string) file_get_contents($path, false, null, max(0, $size - 2048));
    if (!preg_match('/startxref\s+(\d{1,10})\s+%%EOF\s*$/D', $end, $match) || (int) $match[1] < 8 || (int) $match[1] >= $size) return false;
    $table = (string) file_get_contents($path, false, null, (int) $match[1], 4 * MB_IN_BYTES);
    if (preg_match('/^\s*xref\s+\d+\s+\d+\s+(?:\d{10} \d{5} [fn]|trailer)/', $table)) {
        $trailer = strpos($table, 'trailer');
        $root = $trailer === false ? '' : substr($table, $trailer, 8192);
    } elseif (preg_match('/^\s*\d+\s+\d+\s+obj\b/', $table)) {
        $root = (string) strstr(substr($table, 0, 8192), 'stream', true);
        if (!preg_match('#/Type\s*/XRef\b#', $root)) return false;
    } else {
        return false;
    }
    return preg_match('#/Root\s+\d+\s+\d+\s+R\b#', $root) === 1;
}
