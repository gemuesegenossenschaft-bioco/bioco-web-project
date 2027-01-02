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
 * In its "Pass Thru" mode, Converter for Media rewrites every upload URL of the
 * finished page and offers no way to exempt a part of it. Machines need the
 * canonical upload URL (#300), so the plugin never gets to see the head tags of
 * Rank Math: it sees a marker, which an enclosing buffer exchanges for them.
 */
final class Bioco_Converter_Metadata {
    /** Head tags by marker, null while no enclosing buffer is open. */
    private static ?array $held = null;
    private static bool $sitemap = false;

    /** The plugin opens its buffer on init 10, this one has to be open by then. */
    public static function enclose_converter(): void {
        $settings = get_option('webpc_settings');
        if (is_admin() || !is_array($settings) || ($settings['loader_type'] ?? '') !== 'passthru'
            || !class_exists('WebpConverter\Loader\PassthruLoader')) {
            return;
        }

        self::$held = [];
        ob_start(static function (string $page, int $phase): string {
            $page = strtr($page, self::$held ?? []);
            if ($phase & PHP_OUTPUT_HANDLER_FINAL) {
                self::$held = null;
            }

            return $page;
        });
    }

    /** Only in a rendered page: Rank Math also serves its head tags as JSON by REST. */
    private static function holds(): bool {
        return self::$held !== null && did_action('template_redirect');
    }

    public static function hold(): void {
        if (self::holds()) {
            ob_start();
        }
    }

    public static function mark(): void {
        if (self::holds()) {
            $marker = '<!-- bioco-metadata ' . wp_generate_uuid4() . ' -->';
            self::$held[$marker] = (string) ob_get_clean();
            echo $marker;
        }
    }

    /** Rank Math asks for these headers right before it prints a sitemap, not for a 404 page. */
    public static function notice_sitemap($headers) {
        self::$sitemap = self::$held !== null;

        return $headers;
    }

    /** Only machines read a sitemap. Without a directory the plugin leaves it unchanged. */
    public static function exempt_sitemap($directory) {
        return self::$sitemap ? '' : $directory;
    }
}
add_action('init', 'Bioco_Converter_Metadata::enclose_converter', 5);
add_action('rank_math/head', 'Bioco_Converter_Metadata::hold', PHP_INT_MIN);
add_action('rank_math/head', 'Bioco_Converter_Metadata::mark', PHP_INT_MAX);
add_filter('rank_math/sitemap/http_headers', 'Bioco_Converter_Metadata::notice_sitemap');
add_filter('webpc_dir_name', 'Bioco_Converter_Metadata::exempt_sitemap', PHP_INT_MAX);
