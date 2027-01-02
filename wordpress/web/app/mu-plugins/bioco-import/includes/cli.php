<?php
/**
 * WP-CLI surface for the content importer.
 * ============================================================================
 * Deliberately thin: this file only parses flags, enforces the safety rules,
 * and calls the plain functions in the sibling includes. All real logic lives
 * there so it stays reviewable without a WP-CLI bootstrap.
 *
 * Safety model, in order of importance:
 *  1. DRY-RUN IS THE DEFAULT. Nothing is written unless --apply is passed.
 *  2. NO CLOBBER. An existing page with non-empty content is reported and
 *     skipped, never overwritten, unless --force is passed explicitly.
 *  3. IDEMPOTENT. Running twice with --apply produces the same site state as
 *     running once; the second run reports "unchanged" rows.
 *  4. FAIL LOUD. Any error row makes the command exit non-zero, so a CI step
 *     or a shell operator cannot mistake a partial import for a clean one.
 */

if (!defined('ABSPATH')) exit;

class Bioco_Import_CLI_Command {
    /**
     * Internal staging release step. Preserve WordPress and cPanel directives.
     *
     * ## OPTIONS
     *
     * --backup=<path>
     * : Private backup file outside the WordPress root.
     *
     * [--apply]
     * : Install the guard atomically. Dry run otherwise.
     *
     * @subcommand editor-routing-guard
     * @when after_wp_load
     */
    public function editor_routing_guard($args, $assoc_args) {
        try {
            if (!function_exists('bioco_environment_is_declared_staging') || !bioco_environment_is_declared_staging()) throw new RuntimeException('Editor routing guard is a staging release step.');
            $report = bioco_import_install_editor_guard(ABSPATH, (string) ($assoc_args['backup'] ?? ''), !empty($assoc_args['apply']));
            WP_CLI::success(wp_json_encode($report));
        } catch (Throwable $error) { WP_CLI::error($error->getMessage()); }
    }

    /**
     * Install missing consent texts; preserve saved editorial values.
     *
     * ## OPTIONS
     *
     * [--apply]
     * : Write missing texts. Requires --user=<administrator>.
     *
     * @when after_wp_load
     */
    public function consent($args, $assoc_args) {
        try {
            $apply = !empty($assoc_args['apply']);
            if ($apply && !current_user_can('manage_options')) throw new RuntimeException('Consent setup requires --user=<administrator>.');
            $raw = file_get_contents(dirname(__DIR__, 2) . '/bioco-core/content/consent-texts.json');
            if ($raw === false) throw new RuntimeException('Consent seed file is not readable.');
            $seed = json_decode($raw, true, 512, JSON_THROW_ON_ERROR);
            if (!is_array($seed)) throw new RuntimeException('Consent seed must be a JSON object.');
            bioco_consent_seed_texts($seed, $apply);
            WP_CLI::success($apply ? 'Consent texts initialized.' : 'Dry run complete; nothing changed.');
        } catch (Throwable $error) { WP_CLI::error($error->getMessage()); }
    }

    /**
     * Initialize shared vegetable/depot catalogs without overwriting editor data.
     *
     * ## OPTIONS
     *
     * [--apply]
     * : Write missing catalogs. Requires --user=<administrator>.
     *
     * @when after_wp_load
     */
    public function catalog($args, $assoc_args) {
        try {
            $apply = !empty($assoc_args['apply']);
            if ($apply && !current_user_can('manage_options')) throw new RuntimeException('Catalog writes require --user=<administrator>.');
            foreach (['vegetables', 'depots'] as $kind) {
                WP_CLI::log($kind . ': ' . wp_json_encode(bioco_catalog_seed($kind, $apply)));
            }
            WP_CLI::success($apply ? 'Catalog initialization complete.' : 'Dry run complete; nothing changed.');
        } catch (Throwable $error) { WP_CLI::error($error->getMessage()); }
    }

    /**
     * Add missing named Divi design definitions; preserve existing editor values.
     *
     * ## OPTIONS
     *
     * [--apply]
     * : Write missing definitions. Requires --user=<administrator>.
     *
     * @subcommand design-system
     * @when after_wp_load
     */
    public function design_system($args, $assoc_args) {
        try {
            $apply = !empty($assoc_args['apply']);
            $report = Bioco_Divi_Foundation::seed($apply);
            $conflicts = array_filter($report, static fn($line) => str_starts_with($line, 'conflict '));
            $added = array_filter($report, static fn($line) => str_starts_with($line, $apply ? 'added ' : 'would-add '));
            foreach ($report as $line) WP_CLI::log($line);
            if ($conflicts) WP_CLI::error(count($conflicts) . ' conflict(s) must be resolved in Divi before setup can proceed.');
            WP_CLI::success(count($added) . ($apply ? ' definition(s) added.' : ' missing definition(s).'));
        } catch (Throwable $error) { WP_CLI::error($error->getMessage()); }
    }


    /**
     * Konvertiert vorhandene Marker ohne erneuten Inhaltsimport in native Module.
     *
     * ## OPTIONS
     *
     * [--apply]
     * : Schreibt nach vollständiger Vorprüfung. Standard ist dry-run.
     *
     * @subcommand native-modules
     * @when after_wp_load
     */
    public function native_modules($args, $assoc_args) {
        $apply = !empty($assoc_args['apply']);
        $plan = [];
        foreach (get_posts(['post_type' => 'page', 'post_status' => 'any', 'numberposts' => -1]) as $page) {
            try { [$content, $count] = bioco_import_native_content($page->post_content); }
            catch (Throwable $error) { WP_CLI::error($page->post_name . ': ' . $error->getMessage()); }
            if ($count) $plan[] = [$page, $content, $count];
        }
        foreach ($plan as [$page, $content, $count]) {
            if ($apply) {
                try { bioco_import_native_save($page, $content); }
                catch (Throwable $error) { WP_CLI::error($error->getMessage()); }
            }
            WP_CLI::log(($apply ? 'converted ' : 'would-convert ') . $page->post_name . ': ' . $count);
        }
        WP_CLI::success(count($plan) . ' page(s); ' . ($apply ? 'applied' : 'dry-run, no writes'));
    }


    /**
     * Convert shell shortcode leaves to editable Divi modules, preserving the layout.
     *
     * ## OPTIONS
     *
     * [--post=<id>]
     * : Limit the plan to one header/footer layout, including a draft QA copy.
     *
     * [--apply]
     * : Apply the validated plan with concurrent-edit protection. Default is dry-run.
     *
     * @subcommand editable-shell
     * @when after_wp_load
     */
    public function editable_shell($args, $assoc_args) {
        $query = ['post_type' => ['et_header_layout', 'et_footer_layout'], 'post_status' => 'publish', 'numberposts' => -1];
        if (isset($assoc_args['post'])) {
            if (!ctype_digit((string) $assoc_args['post']) || (int) $assoc_args['post'] < 1) {
                WP_CLI::error('--post must be a positive numeric layout ID.');
            }
            $target = get_post((int) $assoc_args['post']);
            if (!$target || !in_array($target->post_type, $query['post_type'], true)) {
                WP_CLI::error('--post must identify a header or footer layout.');
            }
            $query['include'] = [(int) $assoc_args['post']];
            $query['post_status'] = 'any';
        }
        $plan = [];
        foreach (get_posts($query) as $post) {
            try { [$content, $count] = bioco_import_shell_content($post->post_content); }
            catch (Throwable $error) { WP_CLI::error($post->post_name . ': ' . $error->getMessage()); }
            if ($count) $plan[] = [$post, $content, $count];
        }
        foreach ($plan as [$post, $content, $count]) {
            if (!empty($assoc_args['apply'])) {
                try { bioco_import_native_save($post, $content); }
                catch (Throwable $error) { WP_CLI::error($error->getMessage()); }
            }
            WP_CLI::log((empty($assoc_args['apply']) ? 'would-convert ' : 'converted ') . $post->ID . ': ' . $count);
        }
        WP_CLI::success(count($plan) . ' shell layout(s).');
    }

    /**
     * Convert saved accordion items, portal tiles and titled editorial topics.
     *
     * ## OPTIONS
     *
     * [--post=<id>]
     * : Limit the plan to one page, including an unpublished QA copy.
     *
     * [--apply]
     * : Apply the validated plan with concurrent-edit protection. Default is dry-run.
     *
     * @subcommand editable-editorial
     * @when after_wp_load
     */
    public function editable_editorial($args, $assoc_args) {
        $query = ['post_type' => 'page', 'post_status' => 'publish', 'numberposts' => -1];
        if (isset($assoc_args['post'])) {
            if (!ctype_digit((string) $assoc_args['post']) || (int) $assoc_args['post'] < 1) WP_CLI::error('--post must be a positive numeric page ID.');
            $target = get_post((int) $assoc_args['post']);
            if (!$target || $target->post_type !== 'page') WP_CLI::error('--post must identify a page.');
            $query['include'] = [(int) $assoc_args['post']];
            $query['post_status'] = 'any';
        }
        $plan = [];
        foreach (get_posts($query) as $post) {
            try { [$content, $count] = bioco_import_editorial_content($post->post_content); }
            catch (Throwable $error) { WP_CLI::error($post->post_name . ': ' . $error->getMessage()); }
            if ($count) $plan[] = [$post, $content, $count];
        }
        foreach ($plan as [$post, $content, $count]) {
            if (!empty($assoc_args['apply'])) {
                try { bioco_import_native_save($post, $content); }
                catch (Throwable $error) { WP_CLI::error($error->getMessage()); }
            }
            WP_CLI::log((empty($assoc_args['apply']) ? 'would-convert ' : 'converted ') . $post->ID . ': ' . $count);
        }
        WP_CLI::success(count($plan) . ' editorial page(s).');
    }

    /**
     * Stellt eine gespeicherte Timeline auf das aktuelle Import-Layout um.
     *
     * Geschrieben wird nur, wenn der Abschnitt samt Texten und alles, was er aus
     * Presets und Variablen erbt, exakt einem bekannten Fingerabdruck entspricht
     * (bioco_import_timeline_fingerprints()). Jede Abweichung bricht für die ganze
     * Seite ab. Dann die Timeline von Hand in Divi umstellen oder den Stand mit
     * --dump prüfen und seine Fingerabdrücke per Pull Request aufnehmen.
     *
     * ## OPTIONS
     *
     * --post=<id>
     * : Die Seite, auch eine unveröffentlichte Testkopie.
     *
     * [--dry-run]
     * : Nur prüfen und Fingerabdrücke ausgeben. Das ist der Standard.
     *
     * [--dump]
     * : Zusätzlich den verglichenen Stand als JSON ausgeben. Nicht mit --apply.
     *
     * [--apply]
     * : Alten Stand als Revision sichern, geschützt gegen gleichzeitige Änderungen
     * speichern und danach Divis CSS-Cache genau dieser Seite leeren. Braucht
     * --user=<Login> mit Bearbeitungsrecht für die Seite, am besten Administrator,
     * und aktive Revisionen. Währenddessen nicht in Divi arbeiten: Neu angelegte
     * Variablen-Modi bemerkt der Befehl nicht. Auf einer schon umgestellten Seite
     * wird nur der Cache geleert.
     *
     * [--restore=<revision>]
     * : Den alten Inhalt aus der Revision zurückholen, deren Nummer --apply genannt
     * hat. Geht nur, solange Inhalt, Titel und Auszug seit der Umstellung unverändert
     * sind, sonst bricht der Befehl ab. Leert danach den CSS-Cache der Seite und braucht
     * dasselbe --user. Schreibt sofort, mit --dry-run nur prüfen. Nicht mit --apply oder --dump.
     *
     * ## EXAMPLES
     *
     *     wp bioco timeline-layout --post=34 --apply --user=<Login>
     *     wp bioco timeline-layout --post=34 --restore=<Revision> --user=<Login>
     *
     * @subcommand timeline-layout
     * @when after_wp_load
     */
    public function timeline_layout($args, $assoc_args) {
        $apply = !empty($assoc_args['apply']);
        if ($apply && (!empty($assoc_args['dry-run']) || !empty($assoc_args['dump']))) WP_CLI::error('--apply lässt sich nicht mit --dry-run oder --dump verbinden.');
        $restore = array_key_exists('restore', $assoc_args);
        if ($restore && ($apply || !empty($assoc_args['dump']))) WP_CLI::error('--restore lässt sich nicht mit --apply oder --dump verbinden.');
        $revision = $assoc_args['restore'] ?? '';
        if ($restore && (!is_string($revision) || !ctype_digit($revision) || (int) $revision < 1)) WP_CLI::error('--restore braucht die Nummer der Revision.');
        $id = (string) ($assoc_args['post'] ?? '');
        if (!ctype_digit($id) || (int) $id < 1) WP_CLI::error('--post must be a positive numeric page ID.');
        $post = get_post((int) $id);
        if (!$post || $post->post_type !== 'page') WP_CLI::error('--post must identify a page.');
        if ($post->post_status === 'trash') WP_CLI::error('The page is in the trash.');
        $write = $apply || ($restore && empty($assoc_args['dry-run']));
        $done = $restore ? 'zurückgestellt' : 'umgestellt';
        $problems = $options = [];
        try {
            if ($write) bioco_import_divi_cache_check((int) $post->ID);
            if ($restore) {
                $revision = (int) $revision;
                $former = $content = bioco_import_native_revision_content($revision, (int) $post->ID);
                $written = bioco_import_timeline_written($former);
                if ($written === null) throw new RuntimeException('Revision ' . $revision . ' enthält keinen bekannten alten Stand der Timeline. Nichts geändert.');
                $change = $post->post_content !== $former;
                if ($change && ($post->post_content !== $written || !bioco_import_native_is_kept($revision, (int) $post->ID, $former))) {
                    throw new RuntimeException('Die Seite wurde seit der Umstellung geändert, der Rückweg würde das überschreiben. Nichts geändert. Von Hand in Divi anpassen.');
                }
            } else {
                // Read the stored presets first: the save then proves they are still the checked ones.
                $options = Bioco_Divi_Foundation::timeline_preset_options();
                $plan = bioco_import_timeline_plan($post->post_content, ['Bioco_Divi_Foundation', 'timeline_presets']);
                foreach ($plan['fingerprints'] as $name => $fingerprint) WP_CLI::log($name . ': ' . $fingerprint);
                if (!empty($assoc_args['dump'])) WP_CLI::log($plan['dump']);
                if ($plan['state'] === null) throw new RuntimeException('Unbekannter Stand der Timeline, nichts geändert. Von Hand in Divi umstellen oder den Fingerabdruck neu aufnehmen.');
                $change = $plan['state'] === 'former';
                if ($change && Bioco_Divi_Foundation::timeline_modes()) throw new RuntimeException('In Divi sind Variablen-Modi oder -Gruppen eingerichtet. Ihre gleichzeitige Änderung lässt sich beim Speichern nicht ausschliessen. Von Hand in Divi umstellen.');
                if ($change && !wp_revisions_enabled($post)) throw new RuntimeException('Revisionen sind für diese Seite ausgeschaltet, der alte Stand ginge verloren. Nichts geändert.');
                $former = $post->post_content;
                $content = $plan['content'];
                if ($change && $write) {
                    $revision = bioco_import_native_revision($post);
                    WP_CLI::log('Alter Stand gesichert als Revision ' . $revision . '.');
                }
            }
            if ($change && $write) {
                try { bioco_import_native_update($post, $content, $options, $revision, $former); }
                catch (Throwable $error) {
                    // A hook can fail after the database has already saved the page.
                    $saved = bioco_import_native_written((int) $post->ID, $content);
                    if ($saved === null) throw new RuntimeException($error->getMessage() . ' Ob die Seite ' . $done . ' ist, liess sich nicht feststellen. Die Revision ' . $revision . ' bleibt erhalten.');
                    if (!$saved) {
                        // Drop the backup only if no row was written and the page still holds its content.
                        $spare = !$restore && $error->getCode() === BIOCO_IMPORT_NOT_WRITTEN && bioco_import_native_written((int) $post->ID, $former) === true;
                        $note = $spare ? bioco_import_native_revision_discard($revision) : ($restore ? '' : ' Die Revision ' . $revision . ' bleibt erhalten.');
                        throw new RuntimeException($error->getMessage() . $note);
                    }
                    $problems[] = $error->getMessage();
                }
            }
        } catch (Throwable $error) { WP_CLI::error($post->post_name . ': ' . $error->getMessage()); }
        if ($write) {
            // The page is saved from here on, so every later problem has to say so.
            try { clean_post_cache((int) $post->ID); }
            catch (Throwable $error) { $problems[] = $error->getMessage(); }
            try { bioco_import_divi_cache_clear((int) $post->ID); }
            catch (Throwable $error) { $problems[] = $error->getMessage(); }
            if ($problems) WP_CLI::error($post->post_name . ': Die Seite ist ' . $done . ', aber danach gab es Probleme: ' . implode(' ', $problems) . ' Befehl erneut ausführen oder das statische CSS in den Divi-Optionen leeren.');
            WP_CLI::log('Divi-CSS-Cache der Seite geleert.');
        }
        if (!$change) WP_CLI::success('unchanged ' . $post->ID . ': bereits ' . $done . '.');
        else WP_CLI::success(($write ? '' : 'would-') . ($restore ? 'restore' : 'convert') . ($write ? ($restore ? 'd ' : 'ed ') : ' ') . $post->ID . '.');
    }

    /**
     * Assign the verified native event body without changing event records.
     *
     * ## OPTIONS
     *
     * [--apply]
     * : Append the assignment. Default is a read-only preview.
     *
     * [--expect=<sha256>]
     * : Required preview fingerprint for --apply.
     *
     * [--backup=<path>]
     * : Required private receipt path for --apply.
     *
     * [--restore=<path>]
     * : Guardedly remove the assignment using its private receipt.
     *
     * @subcommand editable-events
     * @when after_wp_load
     */
    public function editable_events($args, $assoc_args) {
        try {
            if (isset($assoc_args['restore'])) {
                if (!empty($assoc_args['apply']) || isset($assoc_args['expect']) || isset($assoc_args['backup'])) throw new RuntimeException('Restore cannot be combined with apply options.');
                if (!current_user_can('edit_others_posts')) throw new RuntimeException('An authorized WordPress user is required.');
                $result = bioco_import_event_template_restore($assoc_args['restore']);
            } else {
                $plan = bioco_import_event_template_plan();
                $result = empty($assoc_args['apply'])
                    ? ['fingerprint' => $plan['fingerprint'], 'already_applied' => (bool) $plan['existing'], 'writes' => 0]
                    : bioco_import_event_template_apply($plan, $assoc_args['expect'] ?? '', $assoc_args['backup'] ?? '');
            }
            WP_CLI::line(wp_json_encode($result));
        } catch (Throwable $error) { WP_CLI::error($error->getMessage()); }
    }

    /**
     * Importiert die bioco-Inhalte aus den Seed-Dateien in WordPress.
     *
     * Standard ist ein Probelauf (dry-run): es wird NICHTS geschrieben, nur
     * berichtet, was passieren wuerde. Erst --apply schreibt.
     *
     * ## OPTIONS
     *
     * [--apply]
     * : Schreibt die Aenderungen wirklich. Ohne dieses Flag laeuft nur ein Probelauf.
     *
     * [--dry-run]
     * : Erzwingt den Probelauf ausdruecklich. Widerspricht sich mit --apply.
     *
     * [--force]
     * : Ueberschreibt auch Seiten, die bereits eigenen Inhalt haben. Ohne
     * --apply zeigt --force nur den Ueberschreib-Vorschau-Bericht; mit
     * --apply wird tatsaechlich ueberschrieben.
     *
     * [--only=<slugs>]
     * : Nur diese Seiten importieren, Slugs mit Komma getrennt (z. B. home,kontakt).
     *
     * [--seed-dir=<pfad>]
     * : Verzeichnis mit den Seed-JSON-Dateien. Standard: wordpress/content-seed.
     *
     * [--events-json=<quelle>]
     * : Datei oder URL mit dem Events-Export, z. B.
     * https://cms.bioco.ch/api/content/events. Ohne Angabe wird der
     * Events-Import uebersprungen.
     *
     * [--groups-json=<quelle>]
     * : Datei oder URL mit dem Gruppen-Export. Ohne Angabe wird der
     * Gruppen-Import uebersprungen.
     *
     * [--skip-collections]
     * : Events und Gruppen gar nicht anfassen (nur Seiten importieren).
     *
     * [--skip-site-wiring]
     * : Startseite, Permalinks und Hauptmenue nicht setzen.
     *
     * [--collections-only]
     * : Nur Events/Gruppen importieren. Seiten und Site-Wiring bleiben unberührt.
     *
     * [--no-html-report]
     * : Keinen HTML-Bericht unter wp-content/bioco-import-log/ schreiben.
     *
     * ## EXAMPLES
     *
     *     # Probelauf ueber alle Seiten, schreibt nichts
     *     wp bioco import
     *
     *     # Probelauf, der den beabsichtigten Ueberschreib-Umfang zeigt
     *     wp bioco import --force
     *
     *     # Eine einzelne Seite testen
     *     wp bioco import --only=kontakt
     *
     *     # Wirklich importieren, inklusive Events vom alten CMS
     *     wp bioco import --apply --events-json=https://cms.bioco.ch/api/content/events
     *
     * @when after_wp_load
     */
    public function import($args, $assoc_args) {
        $apply = (bool) WP_CLI\Utils\get_flag_value($assoc_args, 'apply', false);
        $explicitDryRun = (bool) WP_CLI\Utils\get_flag_value($assoc_args, 'dry-run', false);
        if ($apply && $explicitDryRun) {
            WP_CLI::error('--apply und --dry-run widersprechen sich. Bitte nur eines angeben.');
        }
        $mode = $apply ? 'apply' : 'dry-run';
        $force = (bool) WP_CLI\Utils\get_flag_value($assoc_args, 'force', false);
        $collectionsOnly = (bool) WP_CLI\Utils\get_flag_value($assoc_args, 'collections-only', false);

        // --force ohne --apply bleibt ein Probelauf, aber er zeigt bewusst
        // den Ueberschreib-Umfang: welche Seiten und Felder beim naechsten
        // --apply --force wirklich ueberschrieben wuerden. Ohne --force
        // werden bereits gefuellte Seiten dagegen nur als skip-existing
        // gemeldet (No-Clobber).
        $seedDir = isset($assoc_args['seed-dir']) && $assoc_args['seed-dir'] !== ''
            ? $assoc_args['seed-dir']
            : BIOCO_IMPORT_DEFAULT_SEED_DIR;
        $only = $this->parse_only($assoc_args);

        try {
            $seeds = bioco_import_load_seeds($seedDir, $only);
        } catch (RuntimeException $e) {
            WP_CLI::error($e->getMessage());
            return;
        }

        WP_CLI::log(sprintf(
            '%s: %d Seed-Datei(en) aus %s%s',
            $apply ? 'IMPORT (schreibend)' : 'PROBELAUF (schreibt nichts)',
            count($seeds),
            $seedDir,
            $force ? ' — mit --force, bestehende Inhalte werden ueberschrieben' : ''
        ));

        $report = bioco_import_report_new();

        if (!$collectionsOnly) {
            bioco_import_run($seeds, $mode, $force, $report);
        }

        if (!WP_CLI\Utils\get_flag_value($assoc_args, 'skip-collections', false)) {
            bioco_import_run_collections(
                isset($assoc_args['events-json']) ? $assoc_args['events-json'] : '',
                isset($assoc_args['groups-json']) ? $assoc_args['groups-json'] : '',
                $mode,
                $force,
                $report
            );
        }

        if (!$collectionsOnly && !WP_CLI\Utils\get_flag_value($assoc_args, 'skip-site-wiring', false)) {
            bioco_import_run_site_wiring($seeds, $mode, $force, $report);
        }

        $this->finish($report, $mode, $force, $assoc_args, $apply);
    }

    /**
     * Prueft die importierten Seiten.
     *
     * Zwei Modi:
     *  - Standard (Seed-Paritaet): vergleicht jede Seite Block fuer Block mit
     *    den Seed-Dateien. Abnahme-Gate fuer den ERSTEN Import; lehnt jede
     *    spaetere redaktionelle Aenderung ab.
     *  - --runtime (Runtime-Verifikation): akzeptiert redaktionell geaenderte
     *    Inhalte und prueft stattdessen, dass jede benoetigte Seite existiert,
     *    nicht leer ist, gueltiges Divi-Block-Markup enthaelt und INSGESAMT
     *    sichtbaren Inhalt rendert (dekorative Divider/Spacer-Abschnitte
     *    duerfen einzeln leer bleiben). Das ist das Gate fuer normale
     *    Code-Releases.
     *
     * Beide Modi sind reine Lesevorgaenge: es wird nie etwas geschrieben,
     * auch kein Bericht.
     *
     * ## OPTIONS
     *
     * [--runtime]
     * : Runtime-Verifikation statt Seed-Paritaet.
     *
     * [--only=<slugs>]
     * : Nur diese Seiten pruefen, Slugs mit Komma getrennt.
     *
     * [--seed-dir=<pfad>]
     * : Verzeichnis mit den Seed-JSON-Dateien. Standard: wordpress/content-seed.
     *
     * ## EXAMPLES
     *
     *     wp bioco verify
     *     wp bioco verify --only=home
     *     wp bioco verify --runtime
     *
     * @when after_wp_load
     */
    public function verify($args, $assoc_args) {
        $runtime = (bool) WP_CLI\Utils\get_flag_value($assoc_args, 'runtime', false);
        $seedDir = isset($assoc_args['seed-dir']) && $assoc_args['seed-dir'] !== ''
            ? $assoc_args['seed-dir']
            : BIOCO_IMPORT_DEFAULT_SEED_DIR;
        $only = $this->parse_only($assoc_args);

        try {
            $seeds = bioco_import_load_seeds($seedDir, $only);
        } catch (RuntimeException $e) {
            WP_CLI::error($e->getMessage());
            return;
        }

        WP_CLI::log(sprintf(
            '%s: %d Seed-Datei(en) aus %s',
            $runtime ? 'RUNTIME-PRUEFUNG' : 'PRUEFUNG (Seed-Paritaet)',
            count($seeds),
            $seedDir
        ));

        $report = bioco_import_report_new();
        if ($runtime) {
            bioco_import_run_runtime_verify($seeds, $report);
        } else {
            bioco_import_run_verify($seeds, $report);
        }

        $this->finish($report, $runtime ? 'runtime-verify' : 'verify', false, $assoc_args, false);
    }

    // ---------------------------------------------------------------------
    // Helpers
    // ---------------------------------------------------------------------

    private function parse_only(array $assoc_args) {
        if (empty($assoc_args['only'])) return [];
        $slugs = array_values(array_filter(array_map('trim', explode(',', (string) $assoc_args['only'])), 'strlen'));
        if (!$slugs) {
            WP_CLI::error('--only wurde angegeben, enthaelt aber keinen Slug.');
        }
        return $slugs;
    }

    // Shared tail for both subcommands: print, then set the exit code.
    // Persistente Berichte (HTML-Datei + WP-Debug-Log) gibt es ausschliesslich
    // fuer den schreibenden Apply-Import. Probelauf, Vorschau und beide
    // Verify-Modi sind reine Lesevorgaenge — sie duerfen nichts hinterlassen.
    private function finish(array $report, $mode, $force, array $assoc_args, $apply) {
        bioco_import_report_print_cli($report, $mode, $force);

        if ($apply) {
            if (!WP_CLI\Utils\get_flag_value($assoc_args, 'no-html-report', false)) {
                $htmlPath = bioco_import_report_write_html($report, $mode, $force);
                if ($htmlPath) {
                    WP_CLI::log('HTML-Bericht: ' . $htmlPath);
                }
            }
            $logPath = bioco_import_report_write_log($report, $mode, $force);
            if ($logPath) {
                WP_CLI::log('Log: ' . $logPath);
            }
        }

        if (bioco_import_report_has_failures($report)) {
            WP_CLI::error('Es gibt Fehler oder Abweichungen — siehe die Zeilen oben. Es wurde nichts weiter geaendert.');
            return;
        }

        if ($mode === 'dry-run') {
            WP_CLI::success('Probelauf ohne Fehler. Zum wirklichen Schreiben denselben Befehl mit --apply erneut ausfuehren.');
            return;
        }
        if ($mode === 'verify') {
            WP_CLI::success('Der importierte Stand stimmt mit den Seed-Dateien ueberein.');
            return;
        }
        if ($mode === 'runtime-verify') {
            WP_CLI::success('Runtime-Pruefung bestanden: alle benoetigten Seiten sind vorhanden und rendern insgesamt sichtbaren Inhalt aus gueltigem Divi-Block-Markup.');
            return;
        }
        WP_CLI::success('Import abgeschlossen.');
    }
}
