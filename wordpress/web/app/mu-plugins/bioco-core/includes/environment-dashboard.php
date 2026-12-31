<?php
/**
 * Dashboard tile: which site is this, and what was last released to it (#346)?
 * Reads the marker that the release commands write after a successful run. It
 * changes nothing and knows nothing about a running or failed release.
 */
if (!defined('ABSPATH')) exit;
// Incomplete deploy: no tile. PHP declares the badge function even if that file returns early.
if (!function_exists('bioco_environment') || !function_exists('bioco_environment_badge')) return;

add_action('wp_dashboard_setup', 'bioco_environment_dashboard_setup');

function bioco_environment_dashboard_setup(): void {
    if (current_user_can('edit_pages')) {
        wp_add_dashboard_widget('bioco_environment_dashboard', 'Stand der Seite', 'bioco_environment_dashboard',
            null, null, 'normal', 'high');
    }
}

/**
 * The only marker fields that may be shown. Anything missing or unexpected is null.
 * Only a rollback writes rolled_back_from; the next release replaces the whole marker.
 */
function bioco_environment_release(): array {
    $marker = get_option('bioco_release_marker');
    if (!is_array($marker)) $marker = [];
    // Staging markers name their site, production markers do not. After a database copy
    // staging must not present the release of bioco.ch as its own.
    $environment = bioco_environment();
    $own = array_key_exists('site', $marker)
        ? is_string($marker['site']) && bioco_environment_host($marker['site']) === bioco_environment_host(home_url('/'))
        : $environment === 'production';
    if (!$own || $environment === 'unclear') $marker = [];
    $commit = fn($value) => is_string($value) && preg_match('/^[0-9a-f]{40}$/D', $value) ? $value : null;
    // The one format the release commands write. Checked first: the parser throws on a null byte.
    $stamp = $marker['timestamp'] ?? null;
    $time = is_string($stamp) && preg_match('/^[0-9]{8}T[0-9]{6}Z$/D', $stamp)
        ? DateTimeImmutable::createFromFormat('Ymd\THis\Z', $stamp, new DateTimeZone('UTC')) : false;
    return [
        // PHP turns 30 February into 2 March: only an unchanged value is a date.
        'time' => $time && $time->format('Ymd\THis\Z') === $stamp ? $time->getTimestamp() : null,
        'commit' => $commit($marker['commit'] ?? null),
        'verified' => ($marker['verify'] ?? null) === 'passed',
        'smoke' => ($marker['smoke'] ?? null) === 'passed',
        'rolled_back' => array_key_exists('rolled_back_from', $marker) ? ($commit($marker['rolled_back_from']) ? true : null) : false,
    ];
}

function bioco_environment_dashboard(): void {
    $badge = bioco_environment_badge();
    $release = bioco_environment_release();
    $unknown = 'unbekannt';
    printf('<p class="bioco-environment bioco-environment--%s"><strong>%s</strong> <span>%s</span></p>',
        esc_attr($badge['environment']), esc_html($badge['label']), esc_html($badge['hint']));
    if ($release['rolled_back']) {
        printf('<div class="notice notice-warning inline"><p>%s</p></div>',
            esc_html('Die Seite wurde auf einen früheren Stand zurückgesetzt.'));
    }
    // Null: the marker does not tell whether this was a release or a rollback.
    $time_label = $release['rolled_back'] === null ? 'Zeitpunkt'
        : ($release['rolled_back'] ? 'Zurückgesetzt am' : 'Letztes bestätigtes Release');
    $rows = [
        $time_label =>
            $release['time'] === null ? $unknown : esc_html(wp_date('d.m.Y, H:i', $release['time']) . ' Uhr'),
        'Bestätigter Code-Stand' => $release['commit'] === null ? $unknown : sprintf('<a href="%s"><code>%s</code></a>',
            esc_url('https://github.com/gemuesegenossenschaft-bioco/bioco-web-project/commit/' . $release['commit']),
            esc_html(substr($release['commit'], 0, 7))),
        'Prüfung' => $release['verified'] ? 'bestanden' : $unknown,
        'Kurztest der wichtigsten Seiten' => $release['smoke'] ? 'bestanden' : $unknown,
    ];
    if ($release['rolled_back'] === null) $rows['Zurückgesetzt'] = $unknown;
    echo '<table class="widefat striped"><tbody>';
    foreach ($rows as $label => $value) printf('<tr><th scope="row">%s</th><td>%s</td></tr>', esc_html($label), $value);
    printf('</tbody></table><p class="description">%s</p>', esc_html('Nach einem abgebrochenen Release kann anderer Code installiert sein.'));
}
