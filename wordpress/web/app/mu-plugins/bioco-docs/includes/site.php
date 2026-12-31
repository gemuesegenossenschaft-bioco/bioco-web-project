<?php
/** Reading view under /dokumentation/. Independent of the theme and of rewrite rules. */

if (!defined('ABSPATH')) exit;

/** The one place that builds addresses. On the own host only this base differs, see host.php. */
function bioco_docs_url(string $slug = '', array $query = []): string {
    $url = trailingslashit((string) apply_filters('bioco_docs_base_url', home_url('/dokumentation/')));
    if ($slug !== '') $url .= user_trailingslashit($slug);
    return $query ? $url . '?' . http_build_query($query) : $url;
}

/** Drafts have no address of their own yet and are reached by number. */
function bioco_docs_page_url(WP_Post $page): string {
    return $page->post_status === 'private' && $page->post_name !== ''
        ? bioco_docs_url($page->post_name) : bioco_docs_url('', ['seite' => $page->ID]);
}

add_filter('post_type_link', 'bioco_docs_link', 10, 2);
function bioco_docs_link($link, $post = null) {
    return $post instanceof WP_Post && $post->post_type === BIOCO_DOCS_TYPE ? bioco_docs_page_url($post) : $link;
}

/** Requested part below the base ('' for the overview), or null for any other request. */
function bioco_docs_route(): ?string {
    $path = parse_url('http://host' . '/' . ltrim((string) ($_SERVER['REQUEST_URI'] ?? ''), '/'), PHP_URL_PATH);
    $base = untrailingslashit((string) parse_url(bioco_docs_url(), PHP_URL_PATH));
    if (!is_string($path) || ($path !== $base && !str_starts_with($path, $base . '/'))) return null;
    return trim(rawurldecode(substr($path, strlen($base))), '/');
}

function bioco_docs_argument(string $name): string {
    $value = $_GET[$name] ?? '';
    return is_string($value) ? mb_substr(sanitize_text_field(wp_unslash($value)), 0, 200) : '';
}

/**
 * Answers before WordPress builds its main query. Theme, feeds, canonical and
 * slug-guess redirects, SEO plugins and their page titles therefore never see it.
 */
add_filter('do_parse_request', 'bioco_docs_answer', PHP_INT_MIN);
function bioco_docs_answer($parse) {
    if (is_admin() || ($slug = bioco_docs_route()) === null) return $parse;
    bioco_docs_headers();
    $query = array_filter(['suche' => bioco_docs_argument('suche'), 'seite' => absint(bioco_docs_argument('seite'))]);
    bioco_docs_route_hosts($slug, $query);
    if (!bioco_docs_can_read()) {
        // Built from the request alone, so the answer does not tell whether the page exists.
        wp_redirect(wp_login_url(bioco_docs_url(implode('/', array_map('rawurlencode', explode('/', $slug))), $query)));
        exit;
    }
    if (preg_match('#^datei/(\d{1,18})(?:/([a-z]+))?$#D', $slug, $file)) bioco_docs_send_file((int) $file[1], $file[2] ?? 'full');
    $page = null;
    if ($slug !== '') {
        $page = bioco_docs_find($slug);
        if (!$page && ($address = bioco_docs_former_address($slug))) {
            wp_redirect($address);
            exit;
        }
    } elseif (isset($query['seite'])) {
        $page = get_post($query['seite']);
        if ($page && ($page->post_type !== BIOCO_DOCS_TYPE || !in_array($page->post_status, ['private', 'draft', 'pending'], true))) $page = null;
        if ($page && $page->post_status === 'private' && $page->post_name !== '') {
            wp_redirect(bioco_docs_page_url($page));
            exit;
        }
    }
    $missing = !$page && ($slug !== '' || isset($query['seite']));
    status_header($missing ? 404 : 200);
    bioco_docs_render($page, $query['suche'] ?? '', $missing);
    exit;
}

function bioco_docs_find(string $slug): ?WP_Post {
    // WordPress would read /seo/plan as the slug seoplan.
    if (str_contains($slug, '/')) return null;
    return get_posts(['post_type' => BIOCO_DOCS_TYPE, 'post_status' => 'private', 'name' => $slug, 'numberposts' => 1])[0] ?? null;
}

/** Page behind an address of the former docs.bioco.ch, with or without slash or index.html. */
function bioco_docs_former_address(string $slug): ?string {
    $plain = trim((string) preg_replace(['#(^|/)index\.html$#i', '#/+#'], ['', '/'], $slug), '/');
    if ($plain === '') return bioco_docs_url();
    // One row for each former address, written by the import (#357).
    $pages = get_posts(['post_type' => BIOCO_DOCS_TYPE, 'post_status' => 'private', 'numberposts' => -1, 'orderby' => 'ID', 'order' => 'ASC',
        'meta_key' => '_bioco_doc_old_path', 'meta_value' => '/' . $plain . '/']);
    usort($pages, static fn($a, $b) => (bioco_docs_archived($a) !== '') <=> (bioco_docs_archived($b) !== ''));
    $page = $pages[0] ?? ($plain !== $slug ? bioco_docs_find($plain) : null);
    return $page ? bioco_docs_page_url($page) : null;
}

function bioco_docs_headers(): void {
    // Front controller of the own host: from here on the documentation answers.
    if (function_exists('bioco_docs_open')) bioco_docs_open();
    // Page cache plugins read this constant, LiteSpeed reads its own header.
    if (!defined('DONOTCACHEPAGE')) define('DONOTCACHEPAGE', true);
    nocache_headers();
    header('Cache-Control: private, no-store, no-cache, must-revalidate, max-age=0');
    header('X-LiteSpeed-Cache-Control: no-cache');
    header('Vary: Cookie');
    header('X-Robots-Tag: noindex, nofollow, noarchive');
    header('X-Content-Type-Options: nosniff');
    header('X-Frame-Options: SAMEORIGIN');
    // External links in a page must not reveal its address.
    header('Referrer-Policy: same-origin');
    header('Content-Type: text/html; charset=UTF-8');
}

/**
 * Renders the blocks without the_content, where the theme, Divi and other plugins add
 * their own output. Blocks outside the list stay empty, whoever saved them.
 *
 * @return array{string, array<string, string>} HTML and second-level headings by anchor.
 */
function bioco_docs_content(WP_Post $page): array {
    // Footnotes are stored beside the text and look for the current post.
    $GLOBALS['post'] = $page;
    $html = has_blocks($page)
        ? implode('', array_map('render_block', bioco_docs_only_allowed(parse_blocks($page->post_content))))
        : wpautop($page->post_content);
    $html = bioco_docs_current_file_urls($html);
    $headings = [];
    $html = preg_replace_callback('#<h2\b([^>]*)>(.*?)</h2>#is', static function ($match) use (&$headings) {
        $text = trim(html_entity_decode(wp_strip_all_tags($match[2]), ENT_QUOTES | ENT_HTML5, 'UTF-8'));
        if ($text === '') return $match[0];
        $known = preg_match('/\sid=(["\'])(.+?)\1/i', $match[1], $id);
        $anchor = $known ? html_entity_decode($id[2], ENT_QUOTES | ENT_HTML5, 'UTF-8') : (sanitize_title($text) ?: 'abschnitt');
        for ($base = $anchor, $n = 2; !$known && isset($headings[$anchor]); $n++) $anchor = $base . '-' . $n;
        $headings[$anchor] = $text;
        return $known ? $match[0] : '<h2 id="' . esc_attr($anchor) . '"' . $match[1] . '>' . $match[2] . '</h2>';
    }, $html) ?? $html;
    return [bioco_docs_host_links($html), $headings];
}

/** Empties other blocks in place, so the inner order of their parent stays intact. */
function bioco_docs_only_allowed(array $blocks): array {
    foreach ($blocks as &$block) {
        if ($block['blockName'] !== null && !in_array($block['blockName'], bioco_docs_blocks(), true)) {
            $block = ['blockName' => null, 'attrs' => [], 'innerBlocks' => [], 'innerHTML' => '', 'innerContent' => []];
        }
        $block['innerBlocks'] = bioco_docs_only_allowed($block['innerBlocks']);
    }
    return $blocks;
}

/**
 * The same limit for code that renders the current page some other way: excerpts in the
 * page list, previews, SEO plugins. Blocks outside the list, shortcodes and embeds give
 * nothing. The three filters share their meaning: any other value than the default stops.
 */
add_filter('pre_render_block', 'bioco_docs_stop_block', PHP_INT_MAX, 2);
function bioco_docs_stop_block($result, $block = []) {
    $name = $block['blockName'] ?? null;
    return $name !== null && !in_array($name, bioco_docs_blocks(), true) && bioco_docs_is_current() ? '' : $result;
}

add_filter('pre_do_shortcode_tag', 'bioco_docs_stop_code', PHP_INT_MAX);
add_filter('pre_oembed_result', 'bioco_docs_stop_code', PHP_INT_MAX);
function bioco_docs_stop_code($result) {
    return bioco_docs_is_current() ? '' : $result;
}

/**
 * Handlers for single addresses and cached embeds answer before pre_oembed_result. WordPress
 * looks for addresses that stand alone. Written with an entity, they read the same to people.
 */
add_filter('the_content', 'bioco_docs_without_embeds', PHP_INT_MIN);
function bioco_docs_without_embeds($content) {
    return bioco_docs_is_current() ? preg_replace('#(^|[\s>])(https?):(?=//)#i', '$1$2&#58;', (string) $content) : $content;
}

/** Filling the embed cache names the page only inside WP_Embed, not as the current post. */
add_filter('embed_cache_oembed_types', 'bioco_docs_without_embed_cache', PHP_INT_MAX);
function bioco_docs_without_embed_cache($types) {
    return array_diff((array) $types, [BIOCO_DOCS_TYPE]);
}

/** WordPress would run the_content for it, also when another post is the current one. */
add_filter('get_the_excerpt', 'bioco_docs_excerpt', 1, 2);
function bioco_docs_excerpt($excerpt, $post = null) {
    if (!$post instanceof WP_Post || !bioco_docs_page_id($post)) return $excerpt;
    // Not empty, because WordPress then builds its own.
    return wp_trim_words($post->post_content) ?: '…';
}

function bioco_docs_is_current(): bool {
    return ($GLOBALS['post'] ?? null) instanceof WP_Post && bioco_docs_page_id($GLOBALS['post']) > 0;
}

function bioco_docs_render(?WP_Post $page, string $search, bool $missing): void {
    $pages = bioco_docs_pages();
    $title = $page ? bioco_docs_title($page) : ($missing ? 'Seite nicht gefunden' : ($search !== '' ? 'Suche' : 'Dokumentation'));
    [$content, $headings] = $page ? bioco_docs_content($page) : ['', []];
    $results = $page || $missing ? [] : ($search !== '' ? bioco_docs_pages($search) : $pages);
    require dirname(__DIR__) . '/template.php';
}

function bioco_docs_title(WP_Post $page): string {
    return html_entity_decode(wp_strip_all_tags($page->post_title), ENT_QUOTES | ENT_HTML5, 'UTF-8') ?: 'Ohne Titel';
}

function bioco_docs_format_date(string $date): string {
    $time = strtotime($date . ' UTC');
    return $time ? wp_date('d.m.Y', $time, new DateTimeZone('UTC')) : $date;
}
