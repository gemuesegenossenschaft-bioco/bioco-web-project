<?php
/**
 * Shows editors which site they are working on (#340): login page, admin bar and Divi builder.
 * The text is fixed on purpose: a badge that can be edited on one site proves nothing.
 */
if (!defined('ABSPATH')) exit;

require_once __DIR__ . '/environment.php';

add_action('login_enqueue_scripts', 'bioco_environment_badge_style');
add_action('login_header', 'bioco_environment_badge_login');
add_action('admin_enqueue_scripts', 'bioco_environment_badge_assets');
// After the design styles, whose order is fixed.
add_action('wp_enqueue_scripts', 'bioco_environment_badge_assets', 40);
// After the menu toggle, before the WordPress logo.
add_action('admin_bar_menu', 'bioco_environment_badge_admin_bar', 5);

/** Short label and hint, the longer notice where there is room and, on staging, the way to the live site. */
function bioco_environment_badge(): array {
    $environment = bioco_environment();
    [$label, $hint] = [
        'production' => ['LIVE', 'Änderungen sind sofort öffentlich.'],
        'staging' => ['STAGING', 'Inhalte werden nicht auf bioco.ch übernommen.'],
        'other' => ['ENTWICKLUNG', 'Weder staging.bioco.ch noch bioco.ch.'],
        'unclear' => ['UMGEBUNG UNKLAR', 'Umgebungstyp und Adresse passen nicht zusammen.'],
    ][$environment];
    $badge = ['environment' => $environment, 'label' => $label, 'hint' => $hint, 'notice' => $hint, 'url' => '', 'link' => ''];
    if ($environment === 'staging') {
        $badge['notice'] = 'Inhalte auf Staging sind Testinhalte. Sie gelangen nie auf bioco.ch und können durch eine Kopie '
            . 'von bioco.ch überschrieben werden. Neue Seiten und grössere Änderungen als Entwurf auf bioco.ch vorbereiten.';
        $path = bioco_environment_public_path();
        $badge['url'] = 'https://bioco.ch' . $path;
        $badge['link'] = $path === '/' ? 'bioco.ch öffnen' : 'Diese Seite auf bioco.ch öffnen';
    }
    return $badge;
}

/** Path of the public page in view or being edited, otherwise the home page. */
function bioco_environment_public_path(): string {
    $url = '';
    if (!is_user_logged_in()) return '/';
    if (is_admin()) {
        $post = ($screen = get_current_screen()) && $screen->base === 'post' ? get_post() : null;
        if ($post && is_post_publicly_viewable($post)) $url = get_permalink($post);
    } elseif (is_singular()) {
        $id = get_queried_object_id();
        if (is_post_publicly_viewable($id)) $url = get_permalink($id);
    } elseif (!is_404() && !is_search()) {
        // Path only: query strings can hold tokens and IDs that differ on bioco.ch.
        $url = (string) ($_SERVER['REQUEST_URI'] ?? '');
        if (!preg_match('#^/(?!/)#', $url)) $url = '';
    }
    return '/' . ltrim((string) parse_url((string) $url, PHP_URL_PATH), '/');
}

function bioco_environment_badge_style(): void {
    $path = BIOCO_CORE_DIR . '/assets/bioco-environment.css';
    wp_enqueue_style('bioco-environment', plugin_dir_url($path) . 'bioco-environment.css', [], (string) filemtime($path));
}

function bioco_environment_badge_login(): void {
    $badge = bioco_environment_badge();
    printf('<aside class="bioco-environment bioco-environment--%s" aria-label="Umgebung"><strong>%s</strong> <span>%s</span>',
        esc_attr($badge['environment']), esc_html($badge['label']), esc_html($badge['notice']));
    if ($badge['url'] !== '') printf(' <a href="%s">%s</a>', esc_url($badge['url']), esc_html($badge['link']));
    echo '</aside>';
}

/** The script shows the badge where the admin bar is hidden: Divi builder, full-screen block editor. */
function bioco_environment_badge_assets(): void {
    $builder = isset($_GET['et_fb']) && current_user_can('edit_posts');
    if (!is_user_logged_in() || !(is_admin() || is_admin_bar_showing() || $builder)) return;
    bioco_environment_badge_style();
    $path = BIOCO_CORE_DIR . '/assets/bioco-environment.js';
    wp_enqueue_script('bioco-environment', plugin_dir_url($path) . 'bioco-environment.js', [], (string) filemtime($path), true);
    $badge = bioco_environment_badge();
    unset($badge['notice']); // Too long for the floating badge.
    wp_add_inline_script('bioco-environment', 'window.biocoEnvironment = ' . wp_json_encode(
        $badge, JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT
    ) . ';', 'before');
}

function bioco_environment_badge_admin_bar($bar): void {
    if (!is_user_logged_in()) return;
    $badge = bioco_environment_badge();
    $id = 'bioco-environment';
    $bar->add_node(['id' => $id,
        'title' => sprintf('<strong>%s</strong><span class="bioco-environment-hint">%s</span>', esc_html($badge['label']), esc_html($badge['hint'])),
        'meta' => ['class' => 'bioco-environment--' . $badge['environment'], 'tabindex' => 0]]);
    $bar->add_node(['parent' => $id, 'id' => $id . '-notice', 'title' => esc_html($badge['notice'])]);
    if ($badge['url'] !== '') {
        $bar->add_node(['parent' => $id, 'id' => $id . '-link', 'title' => esc_html($badge['link']),
            'href' => esc_url($badge['url']), 'meta' => ['target' => '_blank', 'rel' => 'noopener']]);
    }
}
