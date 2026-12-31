<?php
/**
 * Plugin Name: bioco Core
 * Description: Theme-agnostic block/ACF/helper infrastructure for bioco blocks (#101). Moved out of the bioco block theme so the presentation theme (Divi) can be swapped without losing content or block behavior. See PORTING-THEME-SWAP.md and HARDCASES.md at the repo root.
 * Author: bioco
 */

if (!defined('ABSPATH')) exit;

define('BIOCO_CORE_DIR', __DIR__);

// The loader reports these files if they are missing; the site then runs without badge or tile.
if (is_readable(BIOCO_CORE_DIR . '/includes/environment.php')) require_once BIOCO_CORE_DIR . '/includes/environment.php';
if (is_readable(BIOCO_CORE_DIR . '/includes/environment-badge.php')) require_once BIOCO_CORE_DIR . '/includes/environment-badge.php';
if (is_readable(BIOCO_CORE_DIR . '/includes/environment-dashboard.php')) require_once BIOCO_CORE_DIR . '/includes/environment-dashboard.php';
require_once BIOCO_CORE_DIR . '/includes/helpers.php';
require_once BIOCO_CORE_DIR . '/includes/image-delivery.php';
require_once BIOCO_CORE_DIR . '/includes/event-bindings.php';
require_once BIOCO_CORE_DIR . '/includes/native-loop-empty.php';
require_once BIOCO_CORE_DIR . '/includes/event-loop.php';
require_once BIOCO_CORE_DIR . '/includes/price-bindings.php';
require_once BIOCO_CORE_DIR . '/includes/record-bindings.php';
require_once BIOCO_CORE_DIR . '/includes/media-bindings.php';
require_once BIOCO_CORE_DIR . '/includes/navigation.php';
require_once BIOCO_CORE_DIR . '/includes/redirects.php';
require_once BIOCO_CORE_DIR . '/includes/dynamic-sections.php';
require_once BIOCO_CORE_DIR . '/includes/native-modules.php';
require_once BIOCO_CORE_DIR . '/includes/divi-preset-adapter.php';
require_once BIOCO_CORE_DIR . '/includes/native-form-composition.php';
require_once BIOCO_CORE_DIR . '/includes/native-form-templates.php';
require_once BIOCO_CORE_DIR . '/includes/native-form-outcomes.php';
require_once BIOCO_CORE_DIR . '/includes/price-runtime.php';
require_once BIOCO_CORE_DIR . '/includes/record-layout-runtime.php';
require_once BIOCO_CORE_DIR . '/includes/design-system.php';
require_once BIOCO_CORE_DIR . '/includes/editor-verification.php';
require_once BIOCO_CORE_DIR . '/includes/matomo.php';
require_once BIOCO_CORE_DIR . '/includes/consent.php';
require_once BIOCO_CORE_DIR . '/includes/security.php';

/**
 * ACF Local JSON — this plugin's own acf-json/ dir. The fleet move is complete,
 * so only bioco-core may load field groups; theme JSON paths were a temporary
 * migration-window state (see PORTING-THEME-SWAP.md pattern 3).
 */
add_filter('acf/settings/save_json', fn() => BIOCO_CORE_DIR . '/acf-json');
add_filter('acf/settings/load_json', fn() => [BIOCO_CORE_DIR . '/acf-json']);

/**
 * Gallery filter validation: the repeater must contain exactly one "all" row
 * and every technical key must be unique. These invariants are enforced by the
 * editor, while server-side validation guards against import/JSON-sync edge
 * cases and keeps the filter JavaScript from receiving ambiguous configuration.
 */
add_filter('acf/validate_value/key=field_bioco_gallery_filters', function ($valid, $value) {
    if ($valid !== true) {
        return $valid;
    }

    if ($value === false || $value === null || $value === '') {
        return __('Es muss genau ein Filter mit dem Schlüssel "all" vorhanden sein.', 'bioco');
    }
    if (!is_array($value)) {
        return __('Die Filterkonfiguration ist ungültig.', 'bioco');
    }

    $rows = array_values($value);
    $seen = [];
    $all_count = 0;

    foreach ($rows as $row) {
        if (!is_array($row)) {
            return __('Die Filterkonfiguration ist ungültig.', 'bioco');
        }
        $raw_key = $row['field_bioco_gallery_filter_key'] ?? ($row['key'] ?? '');
        $key = is_string($raw_key) ? $raw_key : '';

        if (!preg_match('/^[a-z][a-z0-9_-]*$/D', $key)) {
            return __('Filter-Schlüssel müssen mit einem Kleinbuchstaben beginnen und dürfen nur Kleinbuchstaben, Zahlen, Bindestriche und Unterstriche enthalten.', 'bioco');
        }
        if (isset($seen[$key])) {
            return __('Jeder Filter-Schlüssel darf nur einmal vorkommen.', 'bioco');
        }
        $seen[$key] = true;

        if ($key === 'all') {
            $all_count++;
        }
    }

    if ($all_count !== 1) {
        return __('Es muss genau ein Filter mit dem Schlüssel "all" vorhanden sein.', 'bioco');
    }

    return $valid;
}, 10, 2);

add_filter('acf/validate_value/key=field_bioco_gallery_item_category', function ($valid, $value) {
    if ($valid !== true) return $valid;
    if (!is_string($value) || $value === 'all' || !preg_match('/^[a-z][a-z0-9_-]*$/D', $value)) {
        return __('Bildkategorien müssen mit einem Kleinbuchstaben beginnen und dürfen nur Kleinbuchstaben, Zahlen, Bindestriche und Unterstriche enthalten. "all" ist für den Gesamtfilter reserviert.', 'bioco');
    }
    return true;
}, 10, 2);

/**
 * Custom "bioco" block category. Moved here in full (not duplicated in the
 * theme) — unlike the ACF path filter and the block-registration glob below,
 * this filter isn't scoped to a directory of not-yet-migrated blocks, so a
 * second copy in the theme would register the category twice.
 */
add_filter('block_categories_all', function (array $categories) {
    return array_merge(
        [
            [
                'slug' => 'bioco',
                'title' => __('biocò', 'bioco'),
                'icon' => 'admin-site-alt3',
            ],
        ],
        $categories
    );
});

/**
 * Map assets are registered here but enqueued by block metadata only when a
 * depot or Geisshof map is rendered. Both view scripts depend on the local
 * Leaflet build, while viewStyle attaches its CSS to the rendered block.
 */
add_action('init', 'bioco_core_register_map_assets');

function bioco_core_register_map_assets() {
    $leaflet_dir = BIOCO_CORE_DIR . '/assets/vendor/leaflet';
    $leaflet_url = plugin_dir_url(__FILE__) . 'assets/vendor/leaflet/';

    wp_register_style(
        'bioco-leaflet',
        $leaflet_url . 'leaflet.css',
        [],
        (string) filemtime($leaflet_dir . '/leaflet.css')
    );
    wp_register_script(
        'bioco-leaflet',
        $leaflet_url . 'leaflet.js',
        [],
        (string) filemtime($leaflet_dir . '/leaflet.js'),
        true
    );

    $depot_view_path = BIOCO_CORE_DIR . '/blocks/depot-map/view.js';
    wp_register_script(
        'bioco-depot-map-view-script',
        plugin_dir_url(__FILE__) . 'blocks/depot-map/view.js',
        ['bioco-leaflet', 'bioco-consent'],
        (string) filemtime($depot_view_path),
        true
    );
    $geisshof_view_path = BIOCO_CORE_DIR . '/blocks/geisshof-map/view.js';
    wp_register_script(
        'bioco-geisshof-map-view-script',
        plugin_dir_url(__FILE__) . 'blocks/geisshof-map/view.js',
        ['bioco-leaflet', 'bioco-consent'],
        (string) filemtime($geisshof_view_path),
        true
    );
}

/**
 * Shared forms lifecycle runtime (#181) and the six public form view
 * scripts, registered with the same pre-registered-handle pattern as the
 * map blocks above. Every form view script depends on bioco-forms-lifecycle
 * (assets/bioco-forms-lifecycle.js), which owns Turnstile loading, native
 * validity, serialization, pending state and response handling; the thin
 * per-block adapters (view.js) mount through window.BiocoForms. The handles
 * match generate_block_asset_handle() ("bioco/contact-form" ->
 * "bioco-contact-form-view-script"), so both the standard block render and
 * the dynamic-marker seam (bioco_render_dynamic_component in
 * includes/dynamic-sections.php) enqueue exactly these scripts, and
 * bioco_forms_localize_block() can localize onto them before they mount.
 * WordPress prints the runtime before every dependent view script.
 */
add_action('init', 'bioco_core_register_form_assets');

function bioco_core_register_form_assets() {
    $runtime_path = BIOCO_CORE_DIR . '/assets/bioco-forms-lifecycle.js';
    $runtime_deps = [];
    if (file_exists($runtime_path)) {
        wp_register_script(
            'bioco-forms-lifecycle',
            plugin_dir_url(__FILE__) . 'assets/bioco-forms-lifecycle.js',
            [],
            (string) filemtime($runtime_path),
            true
        );
        $runtime_deps = ['bioco-forms-lifecycle'];
    }
    // The dependency list carries bioco-forms-lifecycle only when the runtime
    // was actually registered: WordPress silently omits a dependent script
    // whose dependency handle is missing, which would disable the adapters'
    // own no-runtime fail-closed listeners (they block native GET submission
    // of personal fields). Registering the existing adapters unconditionally
    // keeps that protection live even when the runtime file is absent.
    $form_slugs = [
        'contact-form', 'subscribe-form', 'visit-day-form',
        'waiting-list-form', 'event-signup-form', 'membership-form',
    ];
    foreach ($form_slugs as $slug) {
        $view_path = BIOCO_CORE_DIR . '/blocks/' . $slug . '/view.js';
        if (!file_exists($view_path)) continue;
        wp_register_script(
            'bioco-' . $slug . '-view-script',
            plugin_dir_url(__FILE__) . 'blocks/' . $slug . '/view.js',
            $runtime_deps,
            (string) filemtime($view_path),
            true
        );
    }
}

/**
 * Block registration: every block.json found one level under this plugin's
 * blocks/ dir. Additive with the block theme's own (shrinking) glob over its
 * own blocks/ dir — disjoint directories, no double registration as long as
 * a given block only lives in one of the two at a time.
 */
add_action('init', function () {
    register_block_type('bioco/primary-navigation', [
        'api_version' => 2,
        'title' => __('biocò Primärnavigation', 'bioco'),
        'category' => 'theme',
        'supports' => ['html' => false],
        'render_callback' => static fn() => bioco_render_primary_navigation(),
    ]);
    register_block_type('bioco/site-footer', [
        'api_version' => 2,
        'title' => __('biocò Fusszeile', 'bioco'),
        'category' => 'theme',
        'supports' => ['html' => false],
        'render_callback' => static fn() => bioco_render_site_footer(),
    ]);

    $blocks_dir = BIOCO_CORE_DIR . '/blocks';
    if (!is_dir($blocks_dir)) return;
    foreach (glob($blocks_dir . '/*/block.json') as $block_json) {
        register_block_type(dirname($block_json));
    }
});

/**
 * Block CSS: bioco-tokens.css (static --wp--* custom properties, see
 * HARDCASES.md Hard Case 1) enqueued as a hard dependency of bioco-blocks.css
 * so it always loads first — required under Divi, harmless duplication under
 * the block theme. Enqueued on both the front end and the block editor canvas
 * (the theme's original app.css enqueue only covered the front end).
 */
add_action('wp_enqueue_scripts', 'bioco_core_enqueue_block_assets');
add_action('enqueue_block_editor_assets', 'bioco_core_enqueue_block_assets');
add_action('wp_enqueue_scripts', 'bioco_core_enqueue_shell_style', 20);

function bioco_core_enqueue_block_assets() {
    $tokens_path = BIOCO_CORE_DIR . '/assets/bioco-tokens.css';
    $blocks_path = BIOCO_CORE_DIR . '/assets/bioco-blocks.css';

    if (file_exists($tokens_path)) {
        wp_enqueue_style('bioco-tokens', plugin_dir_url(__FILE__) . 'assets/bioco-tokens.css', [], (string) filemtime($tokens_path));
    }
    if (file_exists($blocks_path)) {
        wp_enqueue_style('bioco-blocks', plugin_dir_url(__FILE__) . 'assets/bioco-blocks.css', ['bioco-tokens'], (string) filemtime($blocks_path));
    }
    $navigation_path = BIOCO_CORE_DIR . '/assets/bioco-navigation.js';
    if (file_exists($navigation_path)) {
        wp_enqueue_script('bioco-navigation', plugin_dir_url(__FILE__) . 'assets/bioco-navigation.js', [], (string) filemtime($navigation_path), true);
    }
}

/**
 * Shared navigation/footer shell chrome (#180). Moved out of the bioco
 * fallback theme (assets/app.css) so the active theme never reads site
 * chrome from the fallback theme's directory; the block theme and the Divi
 * child both receive it from here. Front end only: the shell restyles
 * <body> (cream background, overflow clip), which must never leak into the
 * block editor/wp-admin canvas — unlike bioco-tokens/bioco-blocks above,
 * this handle is NOT enqueued on enqueue_block_editor_assets.
 *
 * Priority 20 is theme-agnostic ordering, not theme-specific logic: theme
 * adapters register their base stylesheets at the default priority (10), so
 * the shell's enqueue call happens after theirs. The printed order is then
 * resolved by WordPress dependency resolution at print time: a theme's
 * child style depends on `bioco-shell` (plus `bioco-tokens`), so the
 * resolver emits tokens -> parent -> shell -> child — the shell must never
 * print before a theme's parent/base stylesheet. The Divi child declares
 * those deps in themes/bioco-divi/functions.php.
 */
function bioco_core_enqueue_shell_style() {
    $shell_path = BIOCO_CORE_DIR . '/assets/bioco-shell.css';
    if (file_exists($shell_path)) {
        wp_enqueue_style('bioco-shell', plugin_dir_url(__FILE__) . 'assets/bioco-shell.css', ['bioco-tokens'], (string) filemtime($shell_path));
    }
}
