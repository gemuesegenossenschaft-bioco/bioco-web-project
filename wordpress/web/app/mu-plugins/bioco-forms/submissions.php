<?php
/** Durable private form submissions: one option per submission, stored before any mail. */
if (!defined('ABSPATH')) exit;

/** wpdb logs a failed query with all its values. Every write of a submission goes through here instead. */
function bioco_forms_submission_write(callable $write) {
    global $wpdb;
    $suppressed = $wpdb->suppress_errors(true);
    try { return $write($wpdb); }
    finally { $wpdb->suppress_errors($suppressed); }
}

/**
 * True only for the request that created the row. add_option() cannot tell: for a row that appeared
 * after its own lookup it overwrites the row and reports success, so both requests would send mail.
 */
function bioco_forms_submission_insert(string $key, array $record): bool {
    // The unique option name refuses a duplicate.
    $inserted = bioco_forms_submission_write(static fn($wpdb) => $wpdb->insert($wpdb->options, ['option_name' => $key, 'option_value' => maybe_serialize($record), 'autoload' => 'off']));
    // The next get_option() must see the row, whoever created it.
    $absent = wp_cache_get('notoptions', 'options');
    if (is_array($absent) && isset($absent[$key])) {
        unset($absent[$key]);
        wp_cache_set('notoptions', $absent, 'options');
    }
    wp_cache_delete($key, 'options');
    return $inserted === 1;
}

/** The first request with this key stores the data; an identical retry returns the stored receipt. */
function bioco_forms_submission_accept(string $key, array $data, string $receipt, array $extra = []): array {
    $accepted = $extra + [
        'status' => 'accepted', 'adapter' => 'local',
        'receipt' => $receipt,
        'fingerprint' => bioco_forms_submission_fingerprint($data), 'data' => $data,
        'created_at' => gmdate('c'), 'notification' => 'pending',
    ];
    // One unique row durably stores the entire registration.
    // No record/mail side effects occur unless this request wins the insert.
    if (bioco_forms_submission_insert($key, $accepted)) return $accepted + ['replayed' => false];
    return bioco_forms_submission_existing($key, $data) ?? ['status' => 'unavailable'];
}

/**
 * Like accept(), but another key with the same content within one day answers with the first receipt.
 * $content is a keyed hash, because it reaches the lock name and a query. The database lets one request
 * per content look and store at a time, and frees the lock by itself when a request ends or fails.
 * Without $new, only a recent request with that content counts; null if there is none.
 */
function bioco_forms_submission_accept_once(string $prefix, string $id, array $data, string $receipt, string $content, bool $new = true): ?array {
    global $wpdb;
    $lock = 'bioco_' . substr($content, 0, 48);
    if ((string) $wpdb->get_var($wpdb->prepare('SELECT GET_LOCK(%s, %d)', $lock, 5)) !== '1') return ['status' => 'unavailable'];
    // WordPress would connect again and go on without the lock. Without attempts the request ends there.
    $retries = $wpdb->reconnect_retries;
    $wpdb->reconnect_retries = 0;
    try {
        $stored = $wpdb->get_var($wpdb->prepare(
            "SELECT option_value FROM {$wpdb->options} WHERE option_name LIKE %s AND option_value LIKE %s ORDER BY option_id DESC LIMIT 1",
            $wpdb->esc_like($prefix) . '%', '%' . $wpdb->esc_like(serialize('content') . serialize($content)) . '%'
        ));
        if ($wpdb->last_error !== '') return ['status' => 'unavailable'];
        $record = $stored === null ? [] : maybe_unserialize($stored);
        if ($record && strtotime($record['created_at']) > time() - 86400) {
            // This key now belongs to the first request, so an edited retry is a conflict. No personal data here.
            $same = ['status' => 'accepted', 'adapter' => 'local', 'receipt' => $record['receipt'], 'duplicate' => true,
                'fingerprint' => bioco_forms_submission_fingerprint($data), 'created_at' => gmdate('c')];
            if (bioco_forms_submission_insert($prefix . $id, $same)) return $same + ['replayed' => true];
            return bioco_forms_submission_existing($prefix . $id, $data) ?? ['status' => 'unavailable'];
        }
        if (!$new) return null;
        return bioco_forms_submission_accept($prefix . $id, $data, $receipt, ['content' => $content]);
    } finally {
        $wpdb->reconnect_retries = $retries;
        $wpdb->query($wpdb->prepare('SELECT RELEASE_LOCK(%s)', $lock));
    }
}

function bioco_forms_submission_fingerprint(array $data): string {
    return hash('sha256', wp_json_encode($data));
}

/** The answer for a key that is already stored: the same receipt or a conflict. Null if nothing is stored. */
function bioco_forms_submission_existing(string $key, array $data): ?array {
    $existing = get_option($key, []);
    if (!$existing) return null;
    if (($existing['fingerprint'] ?? '') !== bioco_forms_submission_fingerprint($data)) {
        return ['status' => 'validation', 'conflict' => true, 'fieldErrors' => ['submissionId' => bioco_forms_message('shared', 'generic')]];
    }
    if (($existing['status'] ?? '') !== 'accepted' || ($existing['adapter'] ?? '') !== 'local') {
        return ['status' => 'unavailable'];
    }
    return $existing + ['replayed' => true];
}

function bioco_forms_submission_notification(string $key, bool $sent): void {
    $record = get_option($key, []);
    if (($record['adapter'] ?? '') !== 'local') return;
    $record['notification'] = $sent ? 'sent' : 'failed';
    bioco_forms_submission_write(static fn() => update_option($key, $record, false));
    // A failed update leaves pending visible for manual followup. Never resend.
}

/**
 * Read-only, paginated review. No public REST registration or payload logging.
 * $summary and $details turn one record into plain text; escaping happens here.
 */
function bioco_forms_submission_admin(array $page, string $key_prefix, callable $summary, callable $details): void {
    if (!current_user_can('manage_options')) {
        wp_die('Zugriff verweigert.', '', ['response' => 403]);
        return;
    }
    global $wpdb;
    $paged = max(1, (int) ($_GET['paged'] ?? 1));
    $rows = $wpdb->get_results($wpdb->prepare(
        "SELECT option_value FROM {$wpdb->options} WHERE option_name REGEXP %s AND option_value LIKE %s ORDER BY option_id DESC LIMIT 50 OFFSET %d",
        // Keys of recognized duplicates carry no data.
        '^' . $key_prefix . '[a-f0-9]{64}$', '%' . $wpdb->esc_like(serialize('data') . 'a:') . '%', ($paged - 1) * 50
    ));
    echo '<div class="wrap"><h1>' . esc_html($page['title']) . '</h1><p>' . esc_html($page['intro']) . '</p>';
    foreach ($rows as $row) {
        $record = maybe_unserialize($row->option_value);
        if (!is_array($record) || ($record['adapter'] ?? '') !== 'local' || !isset($record['data'])) continue;
        echo '<details><summary>' . esc_html($summary($record)) . '</summary><pre>' . esc_html($details($record)) . '</pre></details>';
    }
    echo '<p><a href="' . esc_url(admin_url('tools.php?page=' . $page['slug'] . '&paged=' . ($paged + 1))) . '">' . esc_html($page['more']) . '</a></p></div>';
}
