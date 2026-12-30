<?php
/** Which bioco site is this? The only place that reads environment type and host (#340). */
if (!defined('ABSPATH')) exit;

/**
 * Returns production, staging, other or unclear.
 *
 * bioco.ch and staging.bioco.ch each need their own environment type and vice
 * versa. Any contradiction is unclear, never production. WordPress reports
 * production if wp-config.php sets no type, so an unconfigured copy is unclear.
 */
function bioco_environment(): string {
    $hosts = ['production' => 'bioco.ch', 'staging' => 'staging.bioco.ch'];
    $type = wp_get_environment_type();
    $host = strtolower((string) parse_url(home_url('/'), PHP_URL_HOST));
    if (isset($hosts[$type])) return $hosts[$type] === $host ? $type : 'unclear';
    return in_array($host, $hosts, true) ? 'unclear' : 'other';
}

/**
 * For steps that wp-config.php alone switches on, whatever the host: Turnstile
 * test keys and the staging release command. Anything shown to people uses
 * bioco_environment().
 */
function bioco_environment_is_declared_staging(): bool {
    return wp_get_environment_type() === 'staging';
}
