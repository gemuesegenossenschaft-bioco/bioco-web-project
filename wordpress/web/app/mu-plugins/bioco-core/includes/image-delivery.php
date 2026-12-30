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
function bioco_image_delivery_restore_metadata_urls(string $page, string $loader): string {
    if (!str_contains($page, $loader . '?src=')) {
        return $page;
    }
    // Only machines read a sitemap. Feeds, JSON and text stay as they are.
    $prolog = '~^(?:\s++|<\?[^>]*+>|<!--(?:[^-]++|-(?!->))*+-->)*+';
    if (preg_match($prolog . '<urlset[\s>]~', $page)) {
        return bioco_image_delivery_unwrap_urls($page, $loader);
    }
    if (!preg_match($prolog . '<(?:!doctype\s+html|html)\b~i', $page)) {
        return $page;
    }

    // One pass over all start tags. Attributes, comments and raw text elements
    // are stepped over as a whole, so markup inside them does not count.
    $raw = ['script', 'style', 'textarea', 'title', 'template'];
    $attributes = '((?:[^"\'>]++|"[^"]*+"|\'[^\']*+\')*+)>';
    $restored = '';
    $offset = 0;
    while (preg_match('~<!--|<([a-z][^\s/>]*+)' . $attributes . '~i',
        $page, $match, PREG_OFFSET_CAPTURE, $offset)) {
        [$tag, $start] = $match[0];
        $element = strtolower($match[1][0] ?? '');
        $end = $start + strlen($tag);
        if ($element === '' || in_array($element, $raw, true)) {
            $closing = $element === '' ? '~-->~' : '~</' . $element . '(?=[\s/>])~i';
            $end = preg_match($closing, $page, $close, PREG_OFFSET_CAPTURE, $end) ? $close[0][1] : strlen($page);
        }
        $token = substr($page, $start, $end - $start);
        if ($element === 'meta' || ($element === 'script' && bioco_image_delivery_is_json_ld($match[2][0]))) {
            $token = bioco_image_delivery_unwrap_urls($token, $loader);
        }
        $restored .= substr($page, $offset, $start - $offset) . $token;
        $offset = $end;
    }

    return $restored . substr($page, $offset);
}

function bioco_image_delivery_is_json_ld(string $attributes): bool {
    preg_match_all('~([^\s"\'>/=]+)(?:\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s"\'>]+)))?~', $attributes, $found, PREG_SET_ORDER);
    foreach ($found as $attribute) {
        if (strtolower($attribute[1]) === 'type') {
            return strtolower(trim(implode('', array_slice($attribute, 2)))) === 'application/ld+json';
        }
    }

    return false;
}

/**
 * Undo the plugin's replacement: own loader + longest run up to an image
 * extension + suffix. The filter webpc_passthru_url_nocache drops the suffix.
 */
function bioco_image_delivery_unwrap_urls(string $text, string $loader): string {
    return preg_replace(
        // The loader repeats when the text went through the plugin more than once.
        '~(?:' . preg_quote($loader, '~') . '\?src=)+'
        . '(https?://[^\s()"\']+/wp-content/[^\s()"\']+\.(?:jpe?g|png|gif|webp))(?:&(?:amp;|#0*38;)nocache=1)*~',
        '$1',
        $text
    ) ?? $text;
}

function bioco_image_delivery_buffer_metadata_urls(): void {
    $settings = get_option('webpc_settings');
    if (is_admin() || !is_array($settings) || ($settings['loader_type'] ?? '') !== 'passthru'
        || !class_exists('WebpConverter\Loader\PassthruLoader')
        // The plugin leaves pages alone while it reports a server error.
        || apply_filters('webpc_server_errors', [], true) !== []) {
        return;
    }

    $loader = \WebpConverter\Loader\PassthruLoader::get_loader_url();
    if ($loader) {
        ob_start(static fn (string $page): string => bioco_image_delivery_restore_metadata_urls($page, $loader));
    }
}
// The plugin opens its buffer on init 10. An earlier buffer encloses it and
// therefore receives the rewritten page.
add_action('init', 'bioco_image_delivery_buffer_metadata_urls', 5);
