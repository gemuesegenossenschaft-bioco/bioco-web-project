<?php
/** Keep Modern Image Formats on WordPress's aspect-ratio-aware candidates. */
if (!defined('ABSPATH')) exit;

function bioco_image_delivery_use_core_responsive_sizes(): void {
    if (is_admin() || !function_exists('webp_uploads_get_image_output_format')) {
        return;
    }

    // Divi creates breakpoint images on demand. Regenerating them through a
    // format plugin can leave source mappings for an earlier crop. Core's
    // responsive candidates use the registered attachment sizes instead.
    remove_filter('wp_calculate_image_srcset', 'et_filter_wp_calculate_image_srcset', 10);
    remove_filter('wp_calculate_image_sizes', 'et_filter_wp_calculate_image_sizes', 10);
}
add_action('wp_loaded', 'bioco_image_delivery_use_core_responsive_sizes', 100);

/**
 * Converter for Media rewrites every upload URL of the finished page in its
 * "Pass Thru" mode, including the ones that only machines read. Give those the
 * canonical upload URL back (#300). Visible images stay with the plugin.
 */
function bioco_image_delivery_restore_metadata_urls(string $html): string {
    if (!str_contains($html, '/webpc-passthru.php?src=')) {
        return $html;
    }

    $restored = preg_replace_callback(
        '~<meta\b[^>]*>|<script\b[^>]*\bapplication/ld\+json\b[^>]*>.*?</script>|<image:loc>[^<]*</image:loc>~is',
        // The prefix repeats when the page went through the plugin twice.
        static fn (array $match): string => preg_replace(
            '~(?:https?://[^\s"\'<>?]+/webpc-passthru\.php\?src=)+(https?://[^\s"\'<>?&]+)(?:&(?:amp;|#0*38;)?nocache=1)*~i',
            '$1',
            $match[0]
        ) ?? $match[0],
        $html
    );

    return $restored ?? $html;
}

function bioco_image_delivery_buffer_metadata_urls(): void {
    $settings = get_option('webpc_settings');
    if (is_admin() || !is_array($settings) || ($settings['loader_type'] ?? '') !== 'passthru'
        || !class_exists('WebpConverter\Loader\PassthruLoader')) {
        return;
    }

    ob_start('bioco_image_delivery_restore_metadata_urls');
}
// The plugin opens its buffer on init 10. An earlier buffer encloses it and
// therefore receives the rewritten page.
add_action('init', 'bioco_image_delivery_buffer_metadata_urls', 5);
