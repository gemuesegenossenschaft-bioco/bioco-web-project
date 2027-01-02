<?php
/** "Dokumentation > Import" for administrators, and the same as `wp bioco docs-import`. */

if (!defined('ABSPATH')) exit;

const BIOCO_DOCS_IMPORT_LABELS = ['neu' => 'Neu', 'aktualisiert' => 'Aktualisieren', 'unverändert' => 'Unverändert', 'konflikt' => 'Konflikt', 'fehler' => 'Fehler'];

add_action('admin_menu', 'bioco_docs_import_menu');
function bioco_docs_import_menu(): void {
    add_submenu_page('edit.php?post_type=' . BIOCO_DOCS_TYPE, 'Dokumentation importieren', 'Import', 'manage_options', 'bioco-docs-import', 'bioco_docs_import_screen');
}

// Runs before any output, and only after WordPress has checked the capability.
add_action('load-bioco_doc_page_bioco-docs-import', 'bioco_docs_import_handle');

function bioco_docs_import_address(): string {
    return admin_url('edit.php?post_type=' . BIOCO_DOCS_TYPE . '&page=bioco-docs-import');
}

/**
 * The bundle waits between preview and import in the database, never as a file. It belongs
 * to one person and disappears after the import. The schedule removes a forgotten one after
 * an hour, because WordPress deletes an expired value only when someone reads it.
 */
function bioco_docs_import_store(?string $json): bool {
    $name = 'bioco_docs_import_' . get_current_user_id();
    wp_clear_scheduled_hook('bioco_docs_import_expire', [get_current_user_id()]);
    if ($json !== null) wp_schedule_single_event(time() + HOUR_IN_SECONDS, 'bioco_docs_import_expire', [get_current_user_id()]);
    return $json === null ? delete_transient($name)
        : set_transient($name, ['sum' => hash('sha256', $json), 'data' => base64_encode(gzcompress($json))], HOUR_IN_SECONDS);
}

add_action('bioco_docs_import_expire', 'bioco_docs_import_expire');
function bioco_docs_import_expire($user_id = 0): void {
    delete_transient('bioco_docs_import_' . (int) $user_id);
}

/** @return array{sum: string, json: string}|null As it is in the database now, and not from the memory of this request. */
function bioco_docs_import_stored_bundle(): ?array {
    foreach (['_transient_', '_transient_timeout_'] as $prefix) wp_cache_delete($prefix . 'bioco_docs_import_' . get_current_user_id(), 'options');
    wp_cache_delete('notoptions', 'options');
    $stored = get_transient('bioco_docs_import_' . get_current_user_id());
    $json = is_array($stored) ? gzuncompress(base64_decode($stored['data'])) : false;
    return $json === false ? null : ['sum' => $stored['sum'], 'json' => $json];
}

/** The bundle that the person has seen, or null if another tab has replaced or removed it. */
function bioco_docs_import_shown_bundle(): ?array {
    $stored = bioco_docs_import_stored_bundle();
    return $stored && hash_equals($stored['sum'], (string) wp_unslash($_POST['pruefsumme'] ?? '')) ? $stored : null;
}

function bioco_docs_import_limit(): string {
    return size_format(min(wp_max_upload_size(), BIOCO_DOCS_IMPORT_LIMITS['bytes']));
}

/** Shown once on the next page view. */
function bioco_docs_import_message(array $message): void {
    set_transient('bioco_docs_result_' . get_current_user_id(), $message, HOUR_IN_SECONDS);
}

function bioco_docs_import_handle(): void {
    if (($_SERVER['REQUEST_METHOD'] ?? '') !== 'POST') return;
    nocache_headers();
    if (!$_POST && !$_FILES) {
        // PHP drops the whole request if the file is larger than the server allows.
        bioco_docs_import_message(['error' => 'Die Datei ist zu gross. Erlaubt sind ' . bioco_docs_import_limit() . '.']);
    } else {
        check_admin_referer('bioco-docs-import');
        if (!current_user_can('manage_options')) wp_die('Nur Administratoren importieren.', '', ['response' => 403]);
        bioco_docs_import_step(sanitize_key($_POST['schritt'] ?? ''));
    }
    wp_safe_redirect(bioco_docs_import_address());
    exit;
}

/**
 * Every step holds the lock from before it reads the stored bundle until it is done. A request
 * that had to wait therefore sees what the one before it has left. The import inside takes
 * the same lock and leaves it to this function.
 */
function bioco_docs_import_step(string $step): void {
    $busy = [
        'vorschau' => 'Das Paket wurde nicht angenommen. Bitte später nochmals hochladen.',
        'verwerfen' => 'Das Paket wurde nicht entfernt. Bitte später nochmals verwerfen.',
        'import' => 'Es wurde nichts importiert. Bitte später nochmals versuchen.',
    ];
    if (!isset($busy[$step])) return;
    if (!bioco_docs_lock()) {
        bioco_docs_import_message(['error' => 'Gerade läuft ein Import oder eine Seite wird gespeichert. ' . $busy[$step]]);
        return;
    }
    try {
        if ($step === 'vorschau') bioco_docs_import_receive();
        if ($step === 'verwerfen' && bioco_docs_import_shown_bundle()) bioco_docs_import_store(null);
        if ($step === 'import') bioco_docs_import_run();
    } finally {
        bioco_docs_lock(null);
    }
}

function bioco_docs_import_receive(): void {
    $file = $_FILES['paket'] ?? null;
    bioco_docs_import_store(null);
    if (!is_array($file) || !is_string($file['tmp_name'] ?? null) || ($file['error'] ?? 1) !== UPLOAD_ERR_OK || !is_uploaded_file($file['tmp_name'])) {
        bioco_docs_import_message(['error' => 'Es wurde keine Datei empfangen. Erlaubt sind ' . bioco_docs_import_limit() . '.']);
        return;
    }
    $json = (string) file_get_contents($file['tmp_name'], false, null, 0, BIOCO_DOCS_IMPORT_LIMITS['bytes'] + 1);
    unlink($file['tmp_name']);
    $bundle = bioco_docs_import_read($json);
    if (is_wp_error($bundle)) bioco_docs_import_message(['error' => $bundle->get_error_message()]);
    elseif (!bioco_docs_import_store($json)) bioco_docs_import_message(['error' => 'Das Paket konnte nicht zwischengespeichert werden.']);
}

function bioco_docs_import_run(): void {
    $stored = bioco_docs_import_shown_bundle();
    if (!$stored) {
        bioco_docs_import_message(['error' => 'Das angezeigte Paket wurde inzwischen ersetzt oder entfernt. Es wurde nichts importiert. Bitte eine neue Vorschau erstellen.']);
        return;
    }
    $bundle = bioco_docs_import_read($stored['json']);
    try {
        if (is_wp_error($bundle)) throw new RuntimeException($bundle->get_error_message());
        $rows = bioco_docs_import_apply($bundle);
        bioco_docs_import_message(['rows' => $rows]);
        if (bioco_docs_import_shown_bundle()) bioco_docs_import_store(null);
        if (bioco_docs_import_shown_bundle()) {
            bioco_docs_import_message(['rows' => $rows, 'error' => 'Das Paket konnte nicht entfernt werden. Bitte die Seite neu laden und es verwerfen.']);
        }
    } catch (RuntimeException $error) {
        bioco_docs_import_message(['error' => $error->getMessage()]);
    }
}

function bioco_docs_import_screen(): void {
    $name = 'bioco_docs_result_' . get_current_user_id();
    $message = get_transient($name) ?: [];
    delete_transient($name);
    $stored = bioco_docs_import_stored_bundle();
    $bundle = $stored ? bioco_docs_import_read($stored['json']) : null;
    echo '<div class="wrap"><h1>Dokumentation importieren</h1>';
    if (isset($message['error'])) echo '<div class="notice notice-error"><p>' . esc_html($message['error']) . '</p></div>';
    if (isset($message['rows'])) {
        $count = bioco_docs_import_count($message['rows']);
        $bad = ($count['fehler'] ?? 0) + ($count['konflikt'] ?? 0);
        echo '<div class="notice notice-' . ($bad ? 'warning' : 'success') . '"><p>Import abgeschlossen: ' . esc_html(bioco_docs_import_summary($message['rows'])) . (isset($message['error']) ? '.' : '. Das Paket wurde entfernt.') . '</p></div>';
        bioco_docs_import_table($message['rows'], true);
    } elseif (is_array($bundle)) {
        bioco_docs_import_show_preview($bundle, $stored['sum']);
    }
    if (!is_array($bundle)) bioco_docs_import_form();
    echo '</div>';
}

function bioco_docs_import_form(): void { ?>
    <p>Lädt ein Paket mit Seiten hoch und zeigt zuerst eine Vorschau. Geschrieben wird erst nach einem weiteren Klick.
        Seiten, die seit dem letzten Import in WordPress geändert wurden, bleiben unberührt.</p>
    <form method="post" enctype="multipart/form-data" action="<?php echo esc_url(bioco_docs_import_address()); ?>">
        <?php wp_nonce_field('bioco-docs-import'); ?>
        <input type="hidden" name="schritt" value="vorschau">
        <p><label for="paket">Paket (JSON-Datei, höchstens <?php echo esc_html(bioco_docs_import_limit()); ?>)</label><br>
            <input type="file" id="paket" name="paket" accept=".json,application/json" required></p>
        <?php submit_button('Vorschau anzeigen'); ?>
    </form>
<?php }

function bioco_docs_import_show_preview(array $bundle, string $sum): void {
    $rows = bioco_docs_import_preview($bundle);
    $count = bioco_docs_import_count($rows);
    $open = ($count['neu'] ?? 0) + ($count['aktualisiert'] ?? 0); ?>
    <h2>Vorschau</h2>
    <p><strong><?php echo esc_html(bioco_docs_import_summary($rows)); ?>.</strong> Bis jetzt wurde nichts geändert.</p>
    <?php bioco_docs_import_table($rows, false); ?>
    <form method="post" action="<?php echo esc_url(bioco_docs_import_address()); ?>">
        <?php wp_nonce_field('bioco-docs-import'); ?>
        <input type="hidden" name="pruefsumme" value="<?php echo esc_attr($sum); ?>">
        <p class="submit">
            <?php if ($open) : ?><button class="button button-primary" name="schritt" value="import"><?php echo esc_html($open === 1 ? '1 Seite importieren' : $open . ' Seiten importieren'); ?></button><?php endif; ?>
            <button class="button" name="schritt" value="verwerfen">Paket verwerfen</button>
        </p>
    </form>
<?php }

function bioco_docs_import_table(array $rows, bool $done): void { ?>
    <table class="widefat striped">
        <thead><tr><th scope="col">Seite</th><th scope="col">Bereich</th><th scope="col">Aktion</th><th scope="col">Neu aus Git</th><th scope="col">Hinweise</th></tr></thead>
        <tbody>
        <?php foreach ($rows as $row) : ?>
        <tr data-seite="<?php echo esc_attr($row['slug']); ?>" data-aktion="<?php echo esc_attr($row['action']); ?>">
            <td><?php echo $done ? '<a href="' . esc_url(bioco_docs_url($row['slug'])) . '">' . esc_html($row['title']) . '</a>' : esc_html($row['title']); ?><br><code><?php echo esc_html($row['slug']); ?></code></td>
            <td><?php echo esc_html($row['section']); ?></td>
            <td><strong><?php echo esc_html($done && $row['action'] === 'aktualisiert' ? 'Aktualisiert' : BIOCO_DOCS_IMPORT_LABELS[$row['action']]); ?></strong></td>
            <td><?php echo esc_html($row['versions'] === 1 ? '1 Fassung' : $row['versions'] . ' Fassungen'); ?></td>
            <td><?php echo implode('<br>', array_map('esc_html', $row['notes'])); ?></td>
        </tr>
        <?php endforeach; ?>
        </tbody>
    </table>
<?php }

function bioco_docs_import_summary(array $rows): string {
    $parts = [];
    foreach (bioco_docs_import_count($rows) as $action => $number) $parts[] = $number . ' ' . $action;
    return implode(', ', $parts);
}

// --- WP-CLI ------------------------------------------------------------------

if (defined('WP_CLI') && WP_CLI) WP_CLI::add_command('bioco docs-import', 'bioco_docs_import_command');

/**
 * Previews or imports a bundle of documentation pages.
 *
 * ## OPTIONS
 *
 * <file>
 * : Bundle from build-docs-bundle.py. Keep it outside of the web directory.
 *
 * [--apply]
 * : Writes. Without it nothing changes. Needs --user=<administrator>.
 */
function bioco_docs_import_command($args, $flags): void {
    $apply = !empty($flags['apply']);
    if ($apply && !current_user_can('manage_options')) WP_CLI::error('Bitte mit --user=<Administrator> aufrufen.');
    // One byte more than allowed is enough to refuse the file.
    $json = is_file($args[0]) && is_readable($args[0]) ? file_get_contents($args[0], false, null, 0, BIOCO_DOCS_IMPORT_LIMITS['bytes'] + 1) : false;
    if ($json === false) WP_CLI::error('Datei nicht lesbar.');
    $bundle = bioco_docs_import_read($json);
    if (is_wp_error($bundle)) WP_CLI::error($bundle->get_error_message());
    try {
        $rows = $apply ? bioco_docs_import_apply($bundle) : bioco_docs_import_preview($bundle);
    } catch (RuntimeException $error) {
        WP_CLI::error($error->getMessage());
    }
    foreach ($rows as $row) {
        WP_CLI::log(sprintf('%-13s %s, %d neu aus Git', $row['action'], $row['slug'], $row['versions']));
        foreach ($row['notes'] as $note) WP_CLI::log('              ' . $note);
    }
    $summary = bioco_docs_import_summary($rows);
    if (!$apply) WP_CLI::log('Vorschau: ' . $summary . '. Nichts geändert, zum Schreiben --apply angeben.');
    elseif (isset(bioco_docs_import_count($rows)['fehler'])) WP_CLI::error('Unvollständig: ' . $summary . '.');
    else WP_CLI::success($summary . '.');
}
