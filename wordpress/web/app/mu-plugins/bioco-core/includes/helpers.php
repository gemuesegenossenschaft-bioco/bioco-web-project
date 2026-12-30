<?php
/**
 * Shared block render helpers. Kept in one place so every block's render.php
 * sanitizes and detects headings identically, moved out of the bioco theme's
 * functions.php (#101) so they work under any active theme.
 *
 * Each function here is required before block registration; PHP function
 * definitions are global regardless of which mu-plugin defines them, so a
 * not-yet-migrated theme block (e.g. bioco/schnuppertage) calling
 * bioco_query_events() keeps working unchanged even though the theme no
 * longer defines it — mu-plugins load before the active theme.
 */

if (!defined('ABSPATH')) exit;

// Mirrors the Next.js SectionRenderer hasHeadingHtml() check: suppress the
// separate block title when the WYSIWYG text already contains its own h1-h6.
function bioco_text_has_heading_html($html) {
    return (bool) preg_match('/<h[1-6]\b[^>]*>/i', (string) $html);
}

// wp_kses_post allowlist trimmed to the tags actually used across bioco's
// rich text fields (matches the sanitization already applied on the current site).
function bioco_kses_rich_text($html) {
    $allowed = [
        'a' => ['href' => true, 'target' => true, 'rel' => true, 'class' => true],
        'strong' => [],
        'em' => [],
        'ul' => [],
        'ol' => [],
        'li' => [],
        'h2' => [],
        'h3' => [],
        'h4' => [],
        'details' => [],
        'summary' => [],
        'br' => [],
        'p' => ['class' => true, 'style' => true],
    ];
    return wp_kses((string) $html, $allowed);
}

/**
 * Structured button/CTA links: whether a link leaves the site is derived from
 * the href alone, never from the block that happens to render it. An editor
 * pasting an absolute URL (intranet.bioco.ch, a cms.bioco.ch PDF) gets a safe
 * new-tab link automatically; internal paths, mailto:, tel: and in-page
 * anchors are left exactly as they were.
 */
function bioco_link_is_external($href) {
    $href = trim((string) $href);
    if ($href === '' || !preg_match('#^https?://#i', $href)) return false;
    $host = strtolower((string) parse_url($href, PHP_URL_HOST));
    if ($host === '') return false;
    $home = strtolower((string) parse_url(home_url('/'), PHP_URL_HOST));
    return $home === '' || $host !== $home;
}

// Returns a ready-to-echo attribute fragment (already safe, no user data).
function bioco_link_target_attributes($href) {
    return bioco_link_is_external($href) ? ' target="_blank" rel="noopener noreferrer"' : '';
}

function bioco_kses_oembed_html($html) {
    $allowed = [
        'iframe' => [
            'src' => true,
            'width' => true,
            'height' => true,
            'title' => true,
            'frameborder' => true,
            'allow' => true,
            'allowfullscreen' => true,
            'loading' => true,
            'referrerpolicy' => true,
            'style' => true,
            'class' => true,
        ],
        'blockquote' => [
            'cite' => true,
            'class' => true,
            'style' => true,
            'data-instgrm-captioned' => true,
            'data-instgrm-permalink' => true,
            'data-instgrm-version' => true,
            'data-video-id' => true,
        ],
        'p' => ['class' => true, 'style' => true, 'lang' => true, 'dir' => true],
        'a' => ['href' => true, 'title' => true, 'target' => true, 'rel' => true, 'class' => true],
        'div' => ['class' => true, 'style' => true, 'lang' => true, 'dir' => true],
        'span' => ['class' => true, 'style' => true, 'lang' => true, 'dir' => true],
    ];
    return wp_kses((string) $html, $allowed);
}

function bioco_render_person_icons($count) {
    $count = max(0, (int) $count);
    if (!$count) return;
    $icons_per_row = $count === 4 ? 2 : $count;
    $rows = $count === 4 ? 2 : 1;
    echo '<div class="person-icons">';
    for ($row = 0; $row < $rows; $row++) {
        echo '<div class="person-icons-row">';
        for ($col = 0; $col < $icons_per_row; $col++) {
            $icon_number = $row * $icons_per_row + $col;
            if ($icon_number >= $count) continue;
            ?>
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" xmlns="http://www.w3.org/2000/svg" class="person-icon">
                <circle cx="12" cy="8" r="4" fill="var(--wp--preset--color--bioco-green)" stroke="var(--wp--preset--color--bioco-green-dark)" stroke-width="1"/>
                <path d="M6 20C6 16 8 14 12 14C16 14 18 16 18 20" stroke="var(--wp--preset--color--bioco-green)" stroke-width="2" stroke-linecap="round" fill="none"/>
            </svg>
            <?php
        }
        echo '</div>';
    }
    echo '</div>';
}

/**
 * Event CPT helpers. Shared by bioco/events-feed and bioco/schnuppertage so
 * both blocks split/sort Veranstaltung posts the same way instead of
 * duplicating WP_Query args.
 */

// $status: 'upcoming' | 'past'. $event_type: null (any) | 'general' | 'schnuppertag'.
// Sorts by event_date: soonest-first for upcoming, most-recent-first for past
// (mirrors api-events.php's event_status split; ordering is a WP-native choice
// since the ProcessWire reference sorts once by event_start ascending only).
//
// There is deliberately NO way to trust the stored event_status alone (#148):
// the field defaults to 'upcoming' and nothing flips it when the date passes,
// so a status-only filter pinned past-dated events into upcoming feeds.
// Upcoming/past is always decided by the date; an explicit event_status=past
// (the Rückblick flow) still retires a future-dated event early.
function bioco_event_query_args($status, $limit, $event_type = null): array {
    // event_date is a naive local datetime, so compare it against the site's
    // wall-clock now, not against a UTC instant.
    $now = current_time('Y-m-d H:i:s');
    $meta_query = ['relation' => 'AND'];

    if ($status === 'past') {
        // Elapsed by date, OR explicitly flagged past by an editor (the
        // "Rückblick" flow can retire a still-future event early).
        $meta_query[] = [
            'relation' => 'OR',
            ['key' => 'event_date', 'value' => $now, 'compare' => '<', 'type' => 'DATETIME'],
            ['key' => 'event_status', 'value' => 'past', 'compare' => '='],
        ];
    } else {
        // Upcoming is decided by the date, not by a stale stored status —
        // but an explicit manual event_status=past still wins.
        $meta_query[] = ['key' => 'event_date', 'value' => $now, 'compare' => '>=', 'type' => 'DATETIME'];
        $meta_query[] = [
            'relation' => 'OR',
            ['key' => 'event_status', 'value' => 'past', 'compare' => '!='],
            ['key' => 'event_status', 'compare' => 'NOT EXISTS'],
        ];
    }

    if ($event_type === 'general') {
        // Events imported before event_type existed have no value; they are
        // general events, not Schnuppertage.
        $meta_query[] = [
            'relation' => 'OR',
            ['key' => 'event_type', 'value' => 'general', 'compare' => '='],
            ['key' => 'event_type', 'compare' => 'NOT EXISTS'],
        ];
    } elseif ($event_type) {
        $meta_query[] = ['key' => 'event_type', 'value' => $event_type, 'compare' => '='];
    }

    $args = [
        'post_type' => 'event',
        'post_status' => 'publish',
        'posts_per_page' => (int) $limit,
        'meta_key' => 'event_date',
        'orderby' => 'meta_value',
        'order' => $status === 'past' ? 'DESC' : 'ASC',
        'meta_query' => $meta_query,
    ];
    // WP_Query rewrites a zero page size to its default. A saved zero is an
    // explicit empty list, as in native event loops, rather than an omission.
    // Use zero: WP_Query applies absint to IDs, turning -1 into valid ID 1.
    if ((int) $limit === 0) {
        $args['posts_per_page'] = 1;
        $args['post__in'] = [0];
    }
    return $args;
}

function bioco_query_events($status, $limit, $event_type = null) {
    return new WP_Query(bioco_event_query_args($status, $limit, $event_type));
}

// Returns [url, alt] using the event's card_image field, falling back to the
// featured image, or null if neither is set. card_image may be an ACF image
// array or a bare attachment ID (the importer resolves seed images to ints).
function bioco_event_card_image($post_id) {
    $card_image = get_field('card_image', $post_id);
    if (is_array($card_image) && !empty($card_image['url'])) {
        return ['url' => $card_image['url'], 'alt' => $card_image['alt'] ?: get_the_title($post_id)];
    }
    if (is_numeric($card_image) && (int) $card_image > 0) {
        $url = wp_get_attachment_image_url((int) $card_image, 'medium_large');
        if ($url) {
            $alt = get_post_meta((int) $card_image, '_wp_attachment_image_alt', true);
            return ['url' => $url, 'alt' => $alt ?: get_the_title($post_id)];
        }
    }
    $thumb_id = get_post_thumbnail_id($post_id);
    if ($thumb_id) {
        $url = wp_get_attachment_image_url($thumb_id, 'medium_large');
        if ($url) {
            $alt = get_post_meta($thumb_id, '_wp_attachment_image_alt', true);
            return ['url' => $url, 'alt' => $alt ?: get_the_title($post_id)];
        }
    }
    return null;
}

// Formats the event_date meta (stored 'Y-m-d H:i:s') as "d.m.Y" / "H:i Uhr".
// The stored value is naive local time, so it must be interpreted IN
// wp_timezone() and rendered back in it — strtotime() would read it in PHP's
// default timezone (UTC on WP) and date_i18n() would then shift the clock.
function bioco_event_date_parts($post_id) {
    $raw = get_field('event_date', $post_id);
    if (!$raw) return ['dateLabel' => '', 'timeLabel' => ''];
    try {
        $dt = new DateTimeImmutable((string) $raw, wp_timezone());
    } catch (Exception $e) {
        return ['dateLabel' => '', 'timeLabel' => ''];
    }
    $ts = $dt->getTimestamp();
    return [
        'dateLabel' => wp_date('d.m.Y', $ts),
        'timeLabel' => wp_date('H:i', $ts) . ' Uhr',
    ];
}

// Renders a .events-list of .event-item cards for a WP_Query of 'event' posts.
// Shared by bioco/events-feed and bioco/schnuppertage render.php, which can
// both appear more than once per page, so this must not be a render.php-local
// function (that would fatal on the second include with "Cannot redeclare").
function bioco_render_events_list($query, $empty_message) {
    echo '<div class="events-list">';
    if ($query->have_posts()) {
        while ($query->have_posts()) {
            $query->the_post();
            $post_id = get_the_ID();
            $image = bioco_event_card_image($post_id);
            $date_parts = bioco_event_date_parts($post_id);
            $summary = get_field('event_summary', $post_id);
            $item_class = 'event-item' . ($image ? ' event-item-with-image' : '');
            ?>
            <a href="<?php echo esc_url(get_permalink($post_id)); ?>" class="<?php echo esc_attr($item_class); ?>">
                <?php if ($image) : ?>
                    <div class="event-card-image">
                        <img src="<?php echo esc_url($image['url']); ?>" alt="<?php echo esc_attr($image['alt']); ?>" loading="lazy" />
                    </div>
                <?php endif; ?>
                <div class="event-card-content">
                    <?php if ($date_parts['dateLabel']) : ?>
                        <h3><?php echo esc_html($date_parts['dateLabel']); ?></h3>
                    <?php endif; ?>
                    <p><strong><?php echo esc_html(get_the_title($post_id)); ?></strong></p>
                    <?php if ($summary) : ?>
                        <p><?php echo esc_html(wp_strip_all_tags($summary)); ?></p>
                    <?php endif; ?>
                    <p class="event-item-more">Mehr erfahren &rarr;</p>
                </div>
            </a>
            <?php
        }
        wp_reset_postdata();
    } elseif ($empty_message) {
        echo '<p style="color: var(--wp--preset--color--bioco-text-muted);">' . esc_html($empty_message) . '</p>';
    }
    echo '</div>';
}

/** Render website URLs in existing plain-text descriptions without accepting HTML. */
function bioco_map_description_html($description) {
    $parts = preg_split('~(https?://[^\s<>"\x27]+)~iu', (string) $description, -1, PREG_SPLIT_DELIM_CAPTURE);
    $html = '';
    foreach ($parts as $index => $part) {
        $url = rtrim($part, '.,;!?)');
        if ($index % 2 === 1 && filter_var($url, FILTER_VALIDATE_URL)) {
            $html .= '<a href="' . esc_url($url) . '" target="_blank" rel="noopener noreferrer">'
                . esc_html($url) . '</a>' . esc_html(substr($part, strlen($url)));
        } else {
            $html .= esc_html($part);
        }
    }
    return $html;
}

/**
 * Shared map-block renderer (W9 interactive blocks, issue #96). Used by both
 * bioco/depot-map and bioco/geisshof-map: a non-interactive Leaflet map
 * (progressive enhancement, see view.js) plus a static address list that
 * always renders so the block is fully usable without any map library.
 * $locations: array of ['name'=>, 'lat'=>, 'lng'=>, 'description'=>].
 */
function bioco_render_map_block($locations, $center_lat, $center_lng, $zoom, $locations_heading, $route_label, $empty_message, array $options = []) {
    $locations = is_array($locations) ? array_values(array_filter($locations, function ($l) {
        return trim((string) ($l['name'] ?? '')) !== '' && isset($l['lat']) && isset($l['lng']) && $l['lat'] !== '' && $l['lng'] !== '';
    })) : [];

    $map_points = array_map(function ($l) {
        return [
            'name' => $l['name'],
            'lat' => (float) $l['lat'],
            'lng' => (float) $l['lng'],
            'description' => $l['description'] ?? '',
            'website' => $l['website'] ?? '',
            'website_label' => $l['website_label'] ?? '',
        ];
    }, $locations);
    $view = in_array($options['map_view'] ?? '', ['fit', 'fixed'], true) ? $options['map_view'] : 'fixed';
    $interaction = in_array($options['interaction'] ?? '', ['static', 'drag', 'full'], true) ? $options['interaction'] : 'static';
    $height = max(200, min(800, (int) ($options['map_height'] ?? 300)));
    $arrangement = ($options['arrangement'] ?? '') === 'side_by_side' ? 'side_by_side' : 'stacked';
    $card_order = ($options['card_order'] ?? '') === 'address_first' ? 'address_first' : 'name_first';
    $show_addresses = ($options['show_address_list'] ?? true) !== false;
    ?>
    <div class="bioco-map-layout bioco-map-layout--<?php echo esc_attr($arrangement); ?>" style="--bioco-map-height:<?php echo esc_attr($height); ?>px">
    <div class="map-container">
        <div
            class="map-wrapper"
            data-center-lat="<?php echo esc_attr($center_lat); ?>"
            data-center-lng="<?php echo esc_attr($center_lng); ?>"
            data-zoom="<?php echo esc_attr($zoom); ?>"
            data-map-view="<?php echo esc_attr($view); ?>"
            data-map-interaction="<?php echo esc_attr($interaction); ?>"
            data-locations="<?php echo esc_attr(wp_json_encode($map_points)); ?>"
        ></div>
    </div>
    <?php if ($show_addresses) : ?>
    <div class="location-info-box">
        <div class="location-addresses">
<?php if ($locations_heading) : ?>            <h4><?php echo esc_html($locations_heading); ?></h4><?php endif; ?>
            <div class="address-list">
                <?php foreach ($locations as $location) : ?>
                    <div class="address-item">
                        <?php if ($card_order === 'name_first') : ?><strong><?php echo esc_html($location['name']); ?></strong><?php endif; ?>
                        <?php if (!empty($location['description'])) : ?>
                            <p><?php echo bioco_map_description_html($location['description']); ?></p>
                        <?php endif; ?>
                        <?php if ($card_order === 'address_first') : ?><strong><?php echo esc_html($location['name']); ?></strong><?php endif; ?>
                        <?php if (!empty($location['website'])) : ?>
                            <a href="<?php echo esc_url($location['website']); ?>" target="_blank" rel="noopener noreferrer"><?php echo esc_html(($location['website_label'] ?? '') ?: $location['website']); ?></a>
                        <?php endif; ?>
<?php if ($route_label) : ?>                        <a
                            href="<?php echo esc_url('https://www.google.com/maps/dir/?api=1&destination=' . rawurlencode($location['lat'] . ',' . $location['lng'])); ?>"
                            target="_blank"
                            rel="noopener noreferrer"
                            class="btn btn-secondary btn-organic"
                            style="margin-top: var(--wp--preset--spacing--20); display: inline-block;"
                        ><?php echo esc_html($route_label); ?></a><?php endif; ?>
                    </div>
                <?php endforeach; ?>
                <?php if (empty($locations) && $empty_message) : ?>
                    <p style="color: var(--wp--preset--color--bioco-text-muted);"><?php echo esc_html($empty_message); ?></p>
                <?php endif; ?>
            </div>
        </div>
    </div>
    <?php endif; ?>
    </div>
    <?php
}

// Builds a CSS filter string from optional brightness/contrast/saturate
// numbers, matching SectionRenderer's getImageFilterStyle(): only non-null
// values that differ from the 1 (no-op) default are included.
function bioco_image_filter_style($brightness, $contrast, $saturate) {
    $parts = [];
    if ($brightness !== null && $brightness !== '' && (float) $brightness !== 1.0) {
        $parts[] = 'brightness(' . (float) $brightness . ')';
    }
    if ($contrast !== null && $contrast !== '' && (float) $contrast !== 1.0) {
        $parts[] = 'contrast(' . (float) $contrast . ')';
    }
    if ($saturate !== null && $saturate !== '' && (float) $saturate !== 1.0) {
        $parts[] = 'saturate(' . (float) $saturate . ')';
    }
    return $parts ? 'filter: ' . implode(' ', $parts) . ';' : '';
}
