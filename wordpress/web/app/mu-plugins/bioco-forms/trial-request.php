<?php
/** Non-binding trial subscription request (#234). The team confirms availability and start by hand. */
if (!defined('ABSPATH')) exit;
require_once __DIR__ . '/submissions.php';

const BIOCO_TRIAL_REQUEST_KEY = 'bioco_trial_request_';

/** Returns the normalized request, or one message per rejected field. */
function bioco_forms_trial_request_validate(array $body): array {
    $text = static fn(string $field): string => is_string($body[$field] ?? null) ? $body[$field] : '';
    $required = bioco_forms_message('shared', 'required_field');
    $errors = [];
    $data = [
        'submissionId' => $text('submissionId'),
        'name' => sanitize_text_field($text('name')),
        'email' => trim($text('email')),
        'phone' => sanitize_text_field($text('phone')),
        'depot' => $text('depot'),
        'start_date' => $text('start_date'),
        // Optional, but text if present. Null marks any other value: never stored, and different from an empty text.
        'notes' => !array_key_exists('notes', $body) || is_string($body['notes']) ? sanitize_textarea_field($text('notes')) : null,
        'privacy_accept' => ($body['privacy_accept'] ?? null) === true,
    ];
    if (!preg_match('/^[a-f0-9-]{32,64}$/D', $data['submissionId'])) $errors['submissionId'] = bioco_forms_message('shared', 'generic');
    foreach (['name', 'phone'] as $field) if ($data[$field] === '') $errors[$field] = $required;
    // sanitize_email() drops characters, so the reply could go to another address.
    if (!is_email($data['email']) || sanitize_email($data['email']) !== $data['email']) $errors['email'] = bioco_forms_message('shared', 'email');
    if (!in_array($data['depot'], bioco_catalog_names('depots'), true)) $errors['depot'] = $required;
    $date = preg_match('/^\d{4}-\d{2}-\d{2}$/D', $data['start_date']) ? DateTimeImmutable::createFromFormat('!Y-m-d', $data['start_date']) : false;
    if (!$date || $date->format('Y-m-d') !== $data['start_date'] || $data['start_date'] < wp_date('Y-m-d')) $errors['start_date'] = $required;
    if ($data['notes'] === null) $errors['notes'] = bioco_forms_message('shared', 'generic');
    if (!$data['privacy_accept']) $errors['privacy_accept'] = bioco_forms_message('shared', 'privacy');
    return ['data' => $data, 'errors' => $errors];
}

/** Same person, same wishes: ignores case in the address, spacing, and separators in the phone number. */
function bioco_forms_trial_request_content(array $data): string {
    $line = static fn(string $value): string => trim((string) preg_replace('/[\s\p{Z}]+/u', ' ', $value));
    return hash_hmac('sha256', 'trial-request:' . wp_json_encode([
        strtolower($data['email']), $line($data['name']), preg_replace('/[\s\p{Z}().\/-]+/u', '', $data['phone']),
        $data['depot'], $data['start_date'], $line($data['notes']),
    ]), wp_salt('auth'));
}

/** Shared by the notification and the private review page. */
function bioco_forms_trial_request_lines(array $record): string {
    $data = $record['data'];
    $lines = [
        'Unverbindliche Anfrage: keine Buchung und kein Abo.',
        'Verfügbarkeit und Start bitte prüfen und der Person bestätigen.',
        '',
        'Name: ' . $data['name'],
        'E-Mail: ' . $data['email'],
        'Telefon: ' . $data['phone'],
        'Gewünschtes Depot: ' . $data['depot'],
        'Gewünschter Start: ' . DateTimeImmutable::createFromFormat('!Y-m-d', $data['start_date'])->format('d.m.Y'),
        'Datenschutz: akzeptiert',
    ];
    if ($data['notes'] !== '') array_push($lines, '', 'Bemerkungen:', $data['notes']);
    array_push($lines, '', 'Referenz: ' . $record['receipt']);
    return bioco_forms_lines($lines);
}

function bioco_forms_handle_trial_request(WP_REST_Request $request) {
    $body = bioco_forms_json_body($request);

    $captcha_token = is_string($body['captchaToken'] ?? null) ? sanitize_text_field($body['captchaToken']) : '';
    if (!bioco_forms_verify_turnstile($captcha_token, bioco_forms_client_ip())) {
        return new WP_REST_Response(['success' => false, 'error' => $GLOBALS['bioco_forms_captcha_error']], 400);
    }

    ['data' => $data, 'errors' => $errors] = bioco_forms_trial_request_validate($body);
    $id = hash('sha256', $data['submissionId']);
    // A stored request answers first: the depot list and the date may have changed since.
    $record = isset($errors['submissionId']) ? null : bioco_forms_submission_existing(BIOCO_TRIAL_REQUEST_KEY . $id, $data);
    // The same request from another page view also counts after midnight or a change of the depot list.
    if (!$record && !array_diff(array_keys($errors), ['depot', 'start_date'])) {
        $record = bioco_forms_submission_accept_once(BIOCO_TRIAL_REQUEST_KEY, $id, $data, 'probeabo-' . $id, bioco_forms_trial_request_content($data), !$errors);
    }
    if (!$record) {
        return new WP_REST_Response(['success' => false, 'error' => $GLOBALS['bioco_forms_missing_fields_error'], 'fieldErrors' => $errors], 400);
    }

    if ($record['status'] !== 'accepted') {
        // `conflict`, like `duplicate` below, lets the form say that the original request is stored; its text is saved in Divi.
        return new WP_REST_Response([
            'success' => false, 'error' => $GLOBALS['bioco_forms_generic_error'], 'fieldErrors' => $record['fieldErrors'] ?? [],
        ] + (empty($record['conflict']) ? [] : ['conflict' => true]), $record['status'] === 'validation' ? 400 : 502);
    }

    // The request is stored. A failed notification must never invite a second one.
    if (!$record['replayed']) {
        $sent = false;
        try {
            $sent = bioco_forms_send_mail(bioco_forms_recipient(), 'Probeabo-Anfrage (unverbindlich): ' . $data['name'], bioco_forms_trial_request_lines($record), $data['email']);
        } catch (Throwable $error) {
            // The review page shows the failure.
        }
        bioco_forms_submission_notification(BIOCO_TRIAL_REQUEST_KEY . $id, (bool) $sent);
    }
    return new WP_REST_Response(['success' => true, 'receipt' => $record['receipt']] + (empty($record['duplicate']) ? [] : ['duplicate' => true]), 200);
}

add_action('admin_menu', function () {
    add_management_page('Probeabo-Anfragen', 'Probeabo-Anfragen', 'manage_options', 'bioco-trial-requests', 'bioco_forms_trial_request_admin');
});

function bioco_forms_trial_request_admin(): void {
    $mail = ['sent' => 'gesendet', 'failed' => 'fehlgeschlagen', 'pending' => 'offen'];
    // esc_html() keeps entities, so two depot names could look alike. Notes were stored by WordPress with `<` as an entity.
    $literal = static function (array $record): array {
        $record['data']['depot'] = str_replace('&', '&amp;', $record['data']['depot']);
        return $record;
    };
    bioco_forms_submission_admin([
        'title' => 'Probeabo-Anfragen', 'slug' => 'bioco-trial-requests', 'more' => 'Weitere Anfragen',
        'intro' => 'Unverbindliche Anfragen, keine Mitgliedschaften und keine Abos. Verfügbarkeit und Start manuell bestätigen. Bei «Mail: fehlgeschlagen» oder «Mail: offen» hat das Team eventuell keine Benachrichtigung erhalten.',
    ], BIOCO_TRIAL_REQUEST_KEY,
        static fn(array $record): string => implode(' | ', ['Probeabo-Anfrage', $record['created_at'], $record['data']['name'], $literal($record)['data']['depot'], 'Mail: ' . ($mail[$record['notification']] ?? 'offen')]),
        static fn(array $record): string => bioco_forms_trial_request_lines($literal($record)));
}
