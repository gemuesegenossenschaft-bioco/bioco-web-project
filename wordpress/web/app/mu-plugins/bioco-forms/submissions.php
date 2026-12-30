<?php
/** Durable private form submissions: one option per submission, stored before any mail. */
if (!defined('ABSPATH')) exit;

/** The first request with this key stores the data; an identical retry returns the stored receipt. */
function bioco_forms_submission_accept(string $key, array $data, string $receipt): array {
    $fingerprint = hash('sha256', wp_json_encode($data));
    $accepted = [
        'status' => 'accepted', 'adapter' => 'local',
        'receipt' => $receipt,
        'fingerprint' => $fingerprint, 'data' => $data,
        'created_at' => gmdate('c'), 'notification' => 'pending',
    ];
    // One unique option insertion durably stores the entire registration.
    // No record/mail side effects occur unless this request wins the insert.
    if (add_option($key, $accepted, '', false)) return $accepted + ['replayed' => false];
    $existing = get_option($key, []);
    if (!$existing) return ['status' => 'unavailable'];
    if (($existing['fingerprint'] ?? '') !== $fingerprint) {
        return ['status' => 'validation', 'fieldErrors' => ['submissionId' => bioco_forms_message('shared', 'generic')]];
    }
    if (($existing['status'] ?? '') !== 'accepted' || ($existing['adapter'] ?? '') !== 'local') {
        return ['status' => 'unavailable'];
    }
    return $existing + ['replayed' => true];
}

function bioco_forms_submission_stored(string $key, array $data): bool {
    return (get_option($key, [])['fingerprint'] ?? '') === hash('sha256', wp_json_encode($data));
}

function bioco_forms_submission_notification(string $key, bool $sent): void {
    $record = get_option($key, []);
    if (($record['adapter'] ?? '') !== 'local') return;
    $record['notification'] = $sent ? 'sent' : 'failed';
    update_option($key, $record, false);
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
        "SELECT option_value FROM {$wpdb->options} WHERE option_name REGEXP %s ORDER BY option_id DESC LIMIT 50 OFFSET %d",
        '^' . $key_prefix . '[a-f0-9]{64}$', ($paged - 1) * 50
    ));
    echo '<div class="wrap"><h1>' . esc_html($page['title']) . '</h1><p>' . esc_html($page['intro']) . '</p>';
    foreach ($rows as $row) {
        $record = maybe_unserialize($row->option_value);
        if (!is_array($record) || ($record['adapter'] ?? '') !== 'local') continue;
        echo '<details><summary>' . esc_html($summary($record)) . '</summary><pre>' . esc_html($details($record)) . '</pre></details>';
    }
    echo '<p><a href="' . esc_url(admin_url('tools.php?page=' . $page['slug'] . '&paged=' . ($paged + 1))) . '">' . esc_html($page['more']) . '</a></p></div>';
}
