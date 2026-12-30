<?php
/** Editable Divi library starter for the non-binding trial subscription request (#234). */
if (!defined('ABSPATH')) exit;
require_once __DIR__ . '/utility-layouts.php';

function bioco_trial_request_layout_definition(): array {
    $values = [
        'success_message' => 'Danke für deine Anfrage! Sie ist bei uns angekommen. Das ist noch keine Zusage: Wir prüfen Verfügbarkeit und Start und melden uns persönlich bei dir.',
        'fallback_error' => 'Es ist ein Fehler aufgetreten. Bitte versuche es erneut.',
        'captcha_error' => 'Bitte bestätige, dass du kein Roboter bist.',
        'transport_error' => 'Die Sicherheitsprüfung konnte nicht geladen werden. Bitte lade die Seite neu und versuche es nochmals.',
    ];
    $fields = [
        ['field' => 'trial-request.name', 'label' => 'Name *'],
        ['field' => 'trial-request.email', 'label' => 'E-Mail *'],
        ['field' => 'trial-request.phone', 'label' => 'Telefon *'],
        ['field' => 'trial-request.depot', 'label' => 'Gewünschtes Depot *', 'placeholder' => 'Bitte wählen'],
        ['field' => 'trial-request.start_date', 'label' => 'Gewünschter Start *', 'help' => 'Ein ungefähres Datum genügt.'],
        ['field' => 'trial-request.notes', 'label' => 'Bemerkungen'],
        ['field' => 'trial-request.privacy_accept', 'label' => 'Ich akzeptiere die Datenschutzbestimmungen *'],
    ];
    bioco_form_validate_fields('trial-request', $fields);
    $controls = array_map(static fn(array $field): array => bioco_form_layout_part('form-field', $field), $fields);
    $controls[] = bioco_form_layout_part('form-action', ['action' => 'submit', 'label' => 'Unverbindlich anfragen', 'pending_label' => 'Wird gesendet …']);
    // Same arrangement and saved design as the adopted public forms.
    $form = bioco_form_layout_row(bioco_import_form_design([
        bioco_form_layout_row([bioco_form_layout_part('form-controller', bioco_form_controller_values('trial-request', $values)
            + ['conflict_error' => 'Wir haben deine Anfrage bereits erhalten. Änderungen kannst du hier nicht mehr senden. Schreib uns dafür an info@bioco.ch.'])], 'bioco-form-controller'),
        bioco_form_layout_row($controls, 'bioco-form-fields'),
        bioco_form_layout_row([bioco_import_form_text('<p>' . esc_html($values['success_message']) . '</p>')], 'bioco-form-state-success'),
        bioco_form_layout_row([bioco_form_layout_part('form-action', ['action' => 'error-details', 'label' => $values['fallback_error']])], 'bioco-form-state-error'),
    ]), 'bioco-form-scope');
    $form['attrs']['module']['decoration']['sizing']['desktop']['value'] = ['width' => '100%', 'maxWidth' => '640px', 'alignment' => 'left'];
    return ['title' => 'BIOCO Probeabo-Anfrage', 'content' => serialize_blocks([bioco_utility_section([
        bioco_utility_heading('Probeabo anfragen', 'h2'),
        bioco_utility_text('<p>Möchtest du unser Gemüse kennenlernen? Schick uns eine unverbindliche Anfrage für ein Probeabo. Wir prüfen, ob es in deinem Depot Platz hat, und melden uns persönlich bei dir. Mit der Anfrage buchst du noch nichts.</p>'),
        $form,
    ])])];
}

/** Adds the unassigned library layout once. Pages and existing layouts stay as they are. */
function bioco_import_trial_request_layout(bool $apply = false): array {
    if ($apply && !current_user_can('manage_options')) throw new RuntimeException('Use --user=<administrator>.');
    if (!post_type_exists('et_pb_layout') || !taxonomy_exists('layout_type')) throw new RuntimeException('Divi library is unavailable.');
    $existing = bioco_record_library_posts('trial-request');
    if (count($existing) > 1) throw new RuntimeException('Duplicate trial request layout.');
    if ($existing) return ['action' => 'preserve-existing', 'id' => $existing[0]->ID];
    if (!$apply) return ['action' => 'would-create'];
    $definition = bioco_trial_request_layout_definition();
    $id = wp_insert_post(wp_slash(['post_type' => 'et_pb_layout', 'post_status' => 'publish',
        'post_name' => 'bioco-record-trial-request', 'post_title' => $definition['title'], 'post_content' => $definition['content'],
        'meta_input' => ['_et_pb_use_builder' => 'on', '_et_pb_built_for_post_type' => 'page', '_et_pb_page_layout' => 'et_full_width_page'],
    ]), true);
    if (is_wp_error($id)) throw new RuntimeException($id->get_error_message());
    if (!$id) throw new RuntimeException('Could not create trial request layout.');
    $terms = wp_set_object_terms($id, ['layout'], 'layout_type');
    if (is_wp_error($terms)) { wp_delete_post($id, true); throw new RuntimeException($terms->get_error_message()); }
    return ['action' => 'created', 'id' => $id];
}

if (defined('WP_CLI') && WP_CLI) {
    WP_CLI::add_command('bioco trial-request-layout', function ($args, $flags) {
        try { WP_CLI::line(wp_json_encode(bioco_import_trial_request_layout(isset($flags['apply'])), JSON_UNESCAPED_UNICODE)); }
        catch (Throwable $error) { WP_CLI::error($error->getMessage()); }
    }, ['shortdesc' => 'Preview/create the unassigned Divi layout for trial subscription requests.',
        'synopsis' => [['type' => 'flag', 'name' => 'apply', 'optional' => true]], 'when' => 'after_wp_load']);
}
