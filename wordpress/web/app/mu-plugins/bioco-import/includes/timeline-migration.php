<?php
/** Move imported timeline geometry into native controls without rereading seeds. */
if (!defined('ABSPATH')) exit;

function bioco_import_timeline_container(array $block, string $name, array $classes): void {
    if (($block['blockName'] ?? '') !== $name) throw new RuntimeException('Unrecognized saved timeline container.');
    bioco_import_editorial_split_safe($block);
    $saved = preg_split('/\s+/', bioco_import_editorial_class($block), -1, PREG_SPLIT_NO_EMPTY);
    if (array_diff($saved, $classes)) throw new RuntimeException('Timeline container has custom CSS classes; convert it in Divi.');
}

/** Retain saved values, responsive typography, links, anchors and module settings. */
function bioco_import_timeline_module(array $saved, array $native): array {
    $native['attrs'] = array_replace_recursive($native['attrs'], $saved['attrs']);
    $native['innerBlocks'] = $saved['innerBlocks'];
    $native['innerContent'] = $saved['innerContent'];
    $native['innerHTML'] = $saved['innerHTML'];
    $classes = preg_split('/\s+/', bioco_import_editorial_class($saved), -1, PREG_SPLIT_NO_EMPTY);
    $classes = array_map(static fn(string $class): string => str_replace('bioco-divi-timeline-', 'bioco-timeline-', $class), $classes);
    bioco_import_editorial_set_class($native, implode(' ', $classes));
    return $native;
}

function bioco_import_timeline_merge_container(array $saved, array $native): array {
    // Validation has excluded authored geometry. Replace only the imported
    // layout defaults; keep IDs and Divi's normalized attribute storage.
    $class = bioco_import_editorial_class($native);
    $attrs = array_replace_recursive($saved['attrs'], $native['attrs']);
    $attrs['module']['decoration'] = array_replace_recursive(
        $saved['attrs']['module']['decoration'] ?? [], $native['attrs']['module']['decoration'] ?? []
    );
    $native['attrs'] = $attrs;
    bioco_import_editorial_set_class($native, $class);
    $id = bioco_import_editorial_attribute($saved, 'id');
    if ($id !== '') $native['attrs']['module']['advanced']['htmlAttributes']['desktop']['value']['id'] = $id;
    return $native;
}

function bioco_import_timeline_section(array $section, int &$count): array {
    if (!bioco_import_editorial_has_class($section, 'bioco-divi-timeline')) return $section;
    $classes = bioco_import_editorial_class($section);
    preg_match('/\bbioco-divi-width-(md|lg|xl)\b/', $classes, $width);
    preg_match('/\bbioco-divi-align-(left|center)\b/', $classes, $align);
    bioco_import_timeline_container($section, 'divi/section', [
        'bioco-divi-section', 'bioco-divi-timeline', 'bioco-divi-width-md', 'bioco-divi-width-lg',
        'bioco-divi-width-xl', 'bioco-divi-align-left', 'bioco-divi-align-center',
    ]);
    $items = []; $header = null; $rows = []; $converted = []; $textWidth = 'normal'; $headerAlign = $align[1] ?? 'left';
    foreach ($section['innerBlocks'] as $row) {
        if (bioco_import_editorial_has_class($row, 'bioco-divi-timeline-header')) {
            if ($header !== null || $items) throw new RuntimeException('Timeline header is duplicated or reordered; convert it in Divi.');
            bioco_import_timeline_container($row, 'divi/row', ['bioco-divi-row', 'bioco-divi-timeline-header']);
            if (count($row['innerBlocks']) !== 1) throw new RuntimeException('Timeline header has extra columns.');
            $column = $row['innerBlocks'][0];
            bioco_import_timeline_container($column, 'divi/column', ['bioco-divi-content',
                'bioco-divi-text-narrow', 'bioco-divi-text-normal', 'bioco-divi-text-wide',
                'bioco-divi-align-left', 'bioco-divi-align-center']);
            preg_match('/\bbioco-divi-text-(narrow|normal|wide)\b/', bioco_import_editorial_class($column), $textMatch);
            preg_match('/\bbioco-divi-align-(left|center)\b/', bioco_import_editorial_class($column), $alignMatch);
            $textWidth = $textMatch[1] ?? 'normal';
            $headerAlign = $alignMatch[1] ?? $headerAlign;
            foreach ($column['innerBlocks'] as $module) {
                if (!in_array($module['blockName'] ?? '', ['divi/text', 'divi/heading'], true)) throw new RuntimeException('Unsupported timeline header module.');
            }
            $header = $row;
            continue;
        }
        bioco_import_timeline_container($row, 'divi/row', ['bioco-divi-row', 'bioco-divi-timeline-item-row', 'bioco-divi-timeline-item--normal', 'bioco-divi-timeline-item--highlight']);
        if (!bioco_import_editorial_has_class($row, 'bioco-divi-timeline-item-row') || count($row['innerBlocks']) !== 2) throw new RuntimeException('Unrecognized timeline row.');
        [$badge, $body] = $row['innerBlocks'];
        bioco_import_timeline_container($badge, 'divi/column', ['bioco-divi-timeline-badge-col']);
        bioco_import_timeline_container($body, 'divi/column', ['bioco-divi-timeline-item-content']);
        if (count($badge['innerBlocks']) !== 1 || ($badge['innerBlocks'][0]['blockName'] ?? '') !== 'divi/text'
            || !bioco_import_editorial_has_class($badge['innerBlocks'][0], 'bioco-divi-timeline-badge')) throw new RuntimeException('Unrecognized timeline badge.');
        foreach ($body['innerBlocks'] as $module) {
            if (!in_array($module['blockName'] ?? '', ['divi/text', 'divi/heading'], true)) throw new RuntimeException('Unsupported timeline body module.');
        }
        $items[] = ['year_eyebrow' => '_', 'title' => '_', 'text' => '_',
            'emphasis' => bioco_import_editorial_has_class($row, 'bioco-divi-timeline-item--highlight') ? 'highlight' : 'normal'];
        $rows[] = $row;
    }
    if (!$rows) throw new RuntimeException('Imported timeline has no event rows.');
    $values = ['container_width' => $width[1] ?? 'lg', 'align' => $align[1] ?? 'left', 'text_width' => $textWidth, 'items' => $items];
    if ($header !== null) $values['title'] = '_';
    $native = Bioco_Import_Divi_Composer::section(['block' => 'timeline', 'values' => $values]);
    $nativeRows = $native['innerBlocks'];
    if ($header !== null) {
        $newHeader = array_shift($nativeRows);
        $newColumn = $newHeader['innerBlocks'][0];
        $newColumn['attrs']['module']['decoration']['sizing']['desktop']['value']['alignment'] = $headerAlign;
        // Header modules already belong to Divi. Preserve their exact saved data.
        $newColumn['innerBlocks'] = $header['innerBlocks'][0]['innerBlocks'];
        $newColumn['innerContent'] = array_fill(0, count($newColumn['innerBlocks']), null);
        $newHeader['innerBlocks'] = [bioco_import_timeline_merge_container($header['innerBlocks'][0], $newColumn)];
        $converted[] = bioco_import_timeline_merge_container($header, $newHeader);
    }
    foreach ($rows as $index => $row) {
        $newRow = $nativeRows[$index];
        foreach ($row['innerBlocks'] as $columnIndex => $column) {
            $newColumn = $newRow['innerBlocks'][$columnIndex];
            $newModules = [];
            foreach ($column['innerBlocks'] as $module) {
                $prototype = $columnIndex === 0 ? $newColumn['innerBlocks'][0]
                    : $newColumn['innerBlocks'][($module['blockName'] ?? '') === 'divi/heading' ? 0 : 1];
                $newModules[] = bioco_import_timeline_module($module, $prototype);
            }
            $newColumn['innerBlocks'] = $newModules;
            $newColumn['innerContent'] = array_fill(0, count($newModules), null);
            $newRow['innerBlocks'][$columnIndex] = bioco_import_timeline_merge_container($column, $newColumn);
        }
        $converted[] = bioco_import_timeline_merge_container($row, $newRow);
    }
    $native['innerBlocks'] = $converted;
    $native['innerContent'] = array_fill(0, count($converted), null);
    $native = bioco_import_timeline_merge_container($section, $native);
    $count++;
    return $native;
}

/**
 * Complete import layout of every timeline container, before and after #213.
 * The current values must match Bioco_Import_Divi_Composer::timelineSection().
 */
function bioco_import_timeline_layouts(string $formerWidth): array {
    $v = static fn(array $value): array => ['value' => $value];
    $rail = ['width' => '2px', 'style' => 'solid', 'color' => 'var(--wp--preset--color--bioco-border, #E1E4E8)'];
    $left = static fn(array $border): array => $v(['styles' => ['left' => $border]]);
    $none = ['top' => '0px', 'right' => '0px', 'bottom' => '0px', 'left' => '0px'];
    $column = ['desktop' => $v(['width' => '100%', 'minWidth' => '0px'])];
    $grid = static fn(string $align): array => [
        'desktop' => $v(['display' => 'grid', 'gridColumnWidths' => 'manual', 'gridTemplateColumns' => '120px minmax(0, 1fr)', 'columnGap' => '24px', 'rowGap' => '28px', 'alignItems' => $align]),
        'tablet' => $v(['gridTemplateColumns' => 'minmax(0, 1fr)', 'rowGap' => '12px']),
        'phone' => $v(['gridTemplateColumns' => 'minmax(0, 1fr)', 'rowGap' => '12px']),
    ];
    $badge = static fn(string $align): array => [
        'desktop' => $v(['display' => 'flex', 'flexDirection' => 'column', 'alignItems' => $align]),
        'tablet' => $v(['alignItems' => 'flex-start']),
        'phone' => $v(['alignItems' => 'flex-start']),
    ];
    $content = ['desktop' => $v(['display' => 'flex', 'flexDirection' => 'column', 'rowGap' => '10px'])];
    $formerSize = ['desktop' => $v(['width' => '100%', 'maxWidth' => $formerWidth, 'alignment' => 'center'])];
    $size = ['desktop' => $v(['width' => '80%', 'maxWidth' => $formerWidth === '1040px' ? '1080px' : $formerWidth, 'alignment' => 'center'])];
    $rowSpacing = ['desktop' => $v(['padding' => $none, 'margin' => ['bottom' => '28px']])];
    return [
        'former' => [
            'section' => ['spacing' => [
                'desktop' => $v(['padding' => ['left' => '6vw', 'right' => '6vw']]),
                'tablet' => $v(['padding' => ['left' => '20px', 'right' => '20px']]),
                'phone' => $v(['padding' => ['top' => '32px', 'bottom' => '32px', 'left' => '20px', 'right' => '20px']]),
            ]],
            'header' => ['sizing' => $formerSize, 'spacing' => $rowSpacing],
            'item' => ['sizing' => $formerSize, 'spacing' => $rowSpacing, 'layout' => $grid('start')],
            'badge' => ['layout' => $badge('flex-end'), 'sizing' => $column],
            'content' => ['layout' => $content, 'sizing' => $column, 'spacing' => ['desktop' => $v(['padding' => ['left' => '20px']])], 'border' => ['desktop' => $left($rail)]],
        ],
        'current' => [
            'section' => ['spacing' => [
                'desktop' => $v(['padding' => ['top' => '54px', 'bottom' => '54px', 'left' => '0px', 'right' => '0px']]),
                'phone' => $v(['padding' => ['top' => '32px', 'bottom' => '32px', 'left' => '6vw', 'right' => '6vw']]),
            ]],
            'header' => ['sizing' => $size, 'spacing' => $rowSpacing],
            'item' => ['sizing' => $size, 'spacing' => [
                'desktop' => $v(['padding' => $none, 'margin' => ['bottom' => '0px']]),
                'tablet' => $v(['padding' => ['left' => '20px']]),
            ], 'layout' => $grid('stretch'), 'border' => ['tablet' => $left($rail)]],
            'badge' => ['layout' => $badge('flex-start'), 'sizing' => $column, 'spacing' => [
                'desktop' => $v(['padding' => ['bottom' => '28px']]),
                'tablet' => $v(['padding' => ['bottom' => '0px']]),
            ]],
            'content' => ['layout' => $content, 'sizing' => $column, 'spacing' => [
                'desktop' => $v(['padding' => ['bottom' => '28px', 'left' => '20px']]),
                'tablet' => $v(['padding' => ['left' => '0px']]),
            ], 'border' => ['desktop' => $left($rail), 'tablet' => $left(['width' => '0px'] + $rail)]],
        ],
    ];
}

/** Compare saved controls regardless of key order and empty leftovers. */
function bioco_import_timeline_normalized(array $value): array {
    foreach ($value as $key => $child) {
        if (!is_array($child)) continue;
        $value[$key] = bioco_import_timeline_normalized($child);
        if (!$value[$key]) unset($value[$key]);
    }
    ksort($value);
    return $value;
}

/**
 * Saved structure of a timeline container: block type, classes, column shape and no
 * settings outside the import. Anchors stay free. Null means it is unchanged.
 */
function bioco_import_timeline_structure_difference(array $block, string $part): ?string {
    [$name, $class, $shape] = [
        'section' => ['divi/section', 'bioco-timeline-section', []],
        'header' => ['divi/row', 'bioco-timeline-header', ['columnStructure' => '4_4']],
        'header column' => ['divi/column', 'bioco-timeline-header-content', ['type' => '4_4']],
        'item' => ['divi/row', 'bioco-timeline-item-row', ['columnStructure' => '1_4,3_4']],
        'badge' => ['divi/column', 'bioco-timeline-badge-col', ['type' => '1_4']],
        'content' => ['divi/column', 'bioco-timeline-item-content', ['type' => '3_4']],
    ][$part];
    if (($block['blockName'] ?? '') !== $name) return $part . ' structure';
    // Theme rules may target any further class, so only the import class is known to be safe.
    if (trim(bioco_import_editorial_class($block)) !== $class) return $part . ' classes';
    $attrs = bioco_import_timeline_normalized($block['attrs'] ?? []);
    $module = $attrs['module'] ?? [];
    $advanced = $module['advanced'] ?? [];
    $html = $advanced['htmlAttributes'] ?? [];
    $attributes = $module['decoration']['attributes'] ?? [];
    unset($advanced['htmlAttributes']);
    foreach ($shape as $key => $value) $shape[$key] = ['desktop' => ['value' => $value]];
    if ($advanced !== $shape) return $part . ' columns';
    if (array_diff(array_keys($attrs), ['module', 'modulePreset', 'groupPreset', 'css', 'builderVersion'])
        || array_diff(array_keys($module), ['advanced', 'decoration', 'meta'])) return $part . ' settings';
    if (array_diff(array_keys($html), ['desktop']) || array_diff(array_keys($html['desktop'] ?? []), ['value'])
        || array_diff(array_keys($html['desktop']['value'] ?? []), ['class', 'id'])
        || array_diff(array_keys($attributes), ['desktop']) || array_diff(array_keys($attributes['desktop'] ?? []), ['value'])) return $part . ' attributes';
    foreach ($attributes['desktop']['value']['attributes'] ?? [] as $attribute) {
        if (!in_array($attribute['name'] ?? '', ['class', 'id'], true)) return $part . ' attributes';
    }
    return null;
}

/** Name the first control that differs from an import layout; null means an exact match. */
function bioco_import_timeline_layout_difference(array $block, string $part, array $layout): ?string {
    $attrs = bioco_import_timeline_normalized($block['attrs'] ?? []);
    // Advanced CSS and other presets can move a container without a visible control.
    if (!empty($attrs['css'])) return $part . ' CSS';
    $preset = ['section' => 'BIOCO Standard Section', 'header' => 'BIOCO Content Row', 'item' => 'BIOCO Content Row'][$part] ?? null;
    $expected = $preset === null ? [] : ['bioco-' . substr(hash('sha256', 'module' . $preset), 0, 16)];
    if (array_values((array) ($attrs['modulePreset'] ?? [])) !== $expected || !empty($attrs['groupPreset'])) return $part . ' preset';
    $saved = array_diff_key($attrs['module']['decoration'] ?? [], ['attributes' => true, 'background' => true]);
    // Divi writes this default for block containers when a page is saved.
    if (in_array($part, ['section', 'header', 'header column'], true) && ($saved['layout'] ?? null) === ['desktop' => ['value' => ['display' => 'block']]]) unset($saved['layout']);
    $layout = bioco_import_timeline_normalized($layout);
    foreach (array_keys($saved + $layout) as $control) {
        if (($saved[$control] ?? null) !== ($layout[$control] ?? null)) return $part . ' ' . $control;
    }
    return null;
}

/** The header column is the same before and after; it only varies by the import's text width and alignment. */
function bioco_import_timeline_header_column_difference(array $column): ?string {
    $difference = bioco_import_timeline_structure_difference($column, 'header column');
    if ($difference !== null) return $difference;
    foreach (['42rem', '58rem', '74rem'] as $width) {
        foreach (['left', 'center'] as $align) {
            $sizing = ['desktop' => ['value' => ['width' => '100%', 'maxWidth' => $width, 'alignment' => $align]]];
            $difference = bioco_import_timeline_layout_difference($column, 'header column', ['sizing' => $sizing]);
            if ($difference === null) return null;
        }
    }
    return $difference;
}

/** Modules keep their own design, but no further layout or timeline part may hide between them. */
function bioco_import_timeline_modules_check(array $blocks, array $classes): void {
    foreach ($blocks as $block) {
        $tokens = preg_split('/\s+/', implode(' ', bioco_import_timeline_saved_classes($block['attrs']['module'] ?? [])), -1, PREG_SPLIT_NO_EMPTY);
        if (preg_match('~^divi/(?:section|row|column)~', $block['blockName'] ?? '')
            || preg_grep('/^bioco-(?:divi-)?timeline/', array_diff($tokens, $classes))) {
            throw new RuntimeException('Timeline layout was edited, adjust it in Divi: nested layout');
        }
        bioco_import_timeline_modules_check($block['innerBlocks'] ?? [], $classes);
    }
}

/** References to every container whose layout belongs to the timeline geometry. */
function bioco_import_timeline_layout_parts(array &$section): array {
    $parts = [['section', &$section]];
    foreach ($section['innerBlocks'] as &$row) {
        if (bioco_import_editorial_has_class($row, 'bioco-timeline-header')) {
            // Between entries, a header would interrupt the rail.
            if (count($parts) > 1) throw new RuntimeException('Timeline layout was edited, adjust it in Divi: header position');
            $parts[] = ['header', &$row];
            $columns = $row['innerBlocks'];
            $difference = count($columns) === 1 ? bioco_import_timeline_header_column_difference($columns[0]) : 'header columns';
            if ($difference !== null) throw new RuntimeException('Timeline layout was edited, adjust it in Divi: ' . $difference);
            bioco_import_timeline_modules_check($columns[0]['innerBlocks'], []);
            continue;
        }
        if (!bioco_import_editorial_has_class($row, 'bioco-timeline-item-row') || count($row['innerBlocks']) !== 2
            || !bioco_import_editorial_has_class($row['innerBlocks'][0], 'bioco-timeline-badge-col')
            || !bioco_import_editorial_has_class($row['innerBlocks'][1], 'bioco-timeline-item-content')) {
            throw new RuntimeException('Unrecognized timeline row.');
        }
        bioco_import_timeline_modules_check($row['innerBlocks'][0]['innerBlocks'], ['bioco-timeline-badge']);
        bioco_import_timeline_modules_check($row['innerBlocks'][1]['innerBlocks'], ['bioco-timeline-item-title', 'bioco-timeline-item-text']);
        $parts[] = ['item', &$row];
        $parts[] = ['badge', &$row['innerBlocks'][0]];
        $parts[] = ['content', &$row['innerBlocks'][1]];
    }
    return $parts;
}

/**
 * All or nothing: every container carries the former import layout (converted)
 * or the current one (unchanged). Anything else was edited and is refused.
 */
function bioco_import_timeline_layout_section(array $section): array {
    $parts = bioco_import_timeline_layout_parts($section);
    foreach ($parts as [$part, $block]) {
        $difference = bioco_import_timeline_structure_difference($block, $part);
        if ($difference !== null) throw new RuntimeException('Timeline layout was edited, adjust it in Divi: ' . $difference);
    }
    $reason = 'no rows';
    if (count($parts) > 1) {
        // The import used one width for all rows, so the first row decides.
        $width = $parts[1][1]['attrs']['module']['decoration']['sizing']['desktop']['value']['maxWidth'] ?? '';
        $formerWidth = $width === '1080px' ? '1040px' : $width;
        if (!in_array($formerWidth, ['820px', '1040px', '1280px'], true)) {
            throw new RuntimeException('Timeline layout was edited, adjust it in Divi: ' . $parts[1][0] . ' sizing');
        }
        $layouts = bioco_import_timeline_layouts($formerWidth);
        $differences = [];
        foreach ($layouts as $state => $layout) {
            foreach ($parts as [$part, $block]) {
                $differences[$state] = bioco_import_timeline_layout_difference($block, $part, $layout[$part]);
                if ($differences[$state] !== null) break;
            }
        }
        if ($differences['current'] === null) return $section;
        if ($differences['former'] === null) {
            foreach ($parts as $index => [$part]) {
                $decoration = $parts[$index][1]['attrs']['module']['decoration'];
                $parts[$index][1]['attrs']['module']['decoration'] = $layouts['current'][$part] + $decoration;
            }
            unset($parts);
            return $section;
        }
        // Compare with the state the section itself is in, for a useful message.
        $isCurrent = bioco_import_timeline_layout_difference($section, 'section', $layouts['current']['section']) === null;
        $reason = $differences[$isCurrent ? 'current' : 'former'];
    }
    throw new RuntimeException('Timeline layout was edited, adjust it in Divi: ' . $reason);
}

/** Classes from both saved formats on every device and state, without judging conflicts between them. */
function bioco_import_timeline_saved_classes(array $module): array {
    $classes = [];
    foreach ($module['advanced']['htmlAttributes'] ?? [] as $states) {
        foreach (is_array($states) ? $states : [] as $value) $classes[] = $value['class'] ?? '';
    }
    foreach ($module['decoration']['attributes'] ?? [] as $states) {
        foreach (is_array($states) ? $states : [] as $value) {
            foreach ($value['attributes'] ?? [] as $attribute) {
                if (($attribute['name'] ?? '') === 'class') $classes[] = $attribute['value'] ?? '';
            }
        }
    }
    return array_filter($classes, 'is_string');
}

/**
 * Any trace of an imported timeline on this block itself: a class of any part, old or
 * current, the import's label for the header, or its complete column grid on all devices.
 * Renaming one must not hide it. A lone grid template or the plain word "Zeitleiste"
 * is not enough: editors may use both elsewhere.
 */
function bioco_import_timeline_layout_trace(array $block): bool {
    $module = $block['attrs']['module'] ?? [];
    if (preg_grep('/(?:^|\s)bioco-(?:divi-)?timeline(?:[-\s]|$)/', bioco_import_timeline_saved_classes($module))) return true;
    if (($module['meta']['adminLabel']['desktop']['value'] ?? '') === 'Zeitleiste Kopf') return true;
    if (($block['blockName'] ?? '') !== 'divi/row' || !is_array($module['decoration']['layout'] ?? null)) return false;
    $grid = bioco_import_timeline_normalized($module['decoration']['layout']);
    foreach (bioco_import_timeline_layouts('1040px') as $layout) {
        if ($grid === bioco_import_timeline_normalized($layout['item']['layout'])) return true;
    }
    return false;
}

function bioco_import_timeline_layout_found(array $block): bool {
    if (bioco_import_timeline_layout_trace($block)) return true;
    foreach ($block['innerBlocks'] ?? [] as $child) {
        if (bioco_import_timeline_layout_found($child)) return true;
    }
    return false;
}

function bioco_import_timeline_layout_tree(array $blocks, int &$found, int &$count): array {
    foreach ($blocks as &$block) {
        if (($block['blockName'] ?? '') === 'divi/section' && bioco_import_timeline_layout_found($block)) {
            $found++;
            $converted = bioco_import_timeline_layout_section($block);
            if ($converted !== $block) $count++;
            $block = $converted;
        } elseif (bioco_import_timeline_layout_trace($block)) {
            throw new RuntimeException('Timeline parts outside a timeline section, adjust them in Divi.');
        } elseif (!empty($block['innerBlocks'])) {
            $block['innerBlocks'] = bioco_import_timeline_layout_tree($block['innerBlocks'], $found, $count);
        }
    }
    return $blocks;
}

/** @return array{0: string, 1: int, 2: int} content, converted timelines, timelines found */
function bioco_import_timeline_layout_content(string $content): array {
    $found = $count = 0;
    $blocks = bioco_import_timeline_layout_tree(parse_blocks($content), $found, $count);
    return [$count ? serialize_blocks($blocks) : $content, $count, $found];
}
