<?php
/**
 * Which bioco site is this? The only place that reads environment type and host (#340).
 * If this file is missing, the loader reports it and callers behave as outside
 * production and staging.
 */
if (!defined('ABSPATH')) exit;

/**
 * What people are told: production, staging, other or unclear.
 *
 * bioco.ch and staging.bioco.ch each need their own environment type and vice
 * versa. Every configured hostname and that of the request must agree: a filter
 * on home_url() alone must not turn staging into production. WP-CLI and cron
 * have no request host. Any contradiction is unclear, never production.
 * WordPress reports production if wp-config.php sets no type.
 */
function bioco_environment(): string {
    $known = ['production' => 'bioco.ch', 'staging' => 'staging.bioco.ch'];
    $urls = [get_option('home'), get_option('siteurl'), defined('WP_HOME') ? WP_HOME : '', defined('WP_SITEURL') ? WP_SITEURL : ''];
    if (!empty($_SERVER['HTTP_HOST'])) $urls[] = 'http://' . $_SERVER['HTTP_HOST'];
    $hosts = array_map('bioco_environment_host', [home_url('/'), ...array_filter($urls)]);
    $type = wp_get_environment_type();
    if (isset($known[$type])) return array_unique($hosts) === [$known[$type]] ? $type : 'unclear';
    return array_intersect($hosts, $known) ? 'unclear' : 'other';
}

/** Matomo's condition: type and public address, whatever address this request used. */
function bioco_environment_is_declared_production(): bool {
    return wp_get_environment_type() === 'production' && bioco_environment_host(home_url('/')) === 'bioco.ch';
}

/** For steps that wp-config.php alone switches on: Turnstile test keys and the staging release command. */
function bioco_environment_is_declared_staging(): bool {
    return wp_get_environment_type() === 'staging';
}

function bioco_environment_host($url): string {
    return strtolower((string) parse_url((string) $url, PHP_URL_HOST));
}
