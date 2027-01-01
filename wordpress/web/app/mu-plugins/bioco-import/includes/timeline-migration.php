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
 * Saved states of a timeline that `wp bioco timeline-layout` may convert, and nothing else.
 *
 * section and presets: fingerprints of the saved section and of what it inherits,
 * result and result-presets: the same after the conversion. The dry run prints all four
 * for an unknown state. Add an entry only after comparing its --dump with a known state.
 */
function bioco_import_timeline_fingerprints(): array {
    return [
        // Import of content-seed/wir.json before #213 with the exported BIOCO presets.
        // Test fixture: tests/fixtures/timeline-saved-2026-10.json.
        'seed-wir-2026-10' => [
            'section' => 'c9019b2d80394a26cc4c124c494073df98cbb0f32cf4c36a8e73e545afd112e8',
            'presets' => '82748908931fd38866f764be5f1f6dfd9acddb2007b68b90686d692687741f58',
            'result' => '33fe3eb177dd181e92b260941dd33320582e767452c3cb4f5ec55fd503789288',
            'result-presets' => '82748908931fd38866f764be5f1f6dfd9acddb2007b68b90686d692687741f58',
        ],
    ];
}

/** Ignore key order and empty leftovers, nothing else. */
function bioco_import_timeline_normalized(array $value): array {
    foreach ($value as $key => $child) {
        if (!is_array($child)) continue;
        $value[$key] = bioco_import_timeline_normalized($child);
        if (!$value[$key]) unset($value[$key]);
    }
    ksort($value);
    return $value;
}

/** Everything a saved block consists of, including texts and all nested blocks. */
function bioco_import_timeline_canonical(array $block): array {
    return [
        'name' => $block['blockName'] ?? null,
        'attrs' => bioco_import_timeline_normalized($block['attrs'] ?? []),
        // Null marks the place of a nested block; whitespace between blocks is formatting.
        'content' => array_values(array_filter(
            array_map(static fn($piece) => $piece === null ? null : trim($piece, " \t\n\r\f"), $block['innerContent'] ?? []),
            static fn($piece) => $piece !== ''
        )),
        'blocks' => array_map('bioco_import_timeline_canonical', $block['innerBlocks'] ?? []),
    ];
}

function bioco_import_timeline_json(array $value): string {
    return json_encode($value, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR);
}

function bioco_import_timeline_fingerprint(array $value): string {
    return hash('sha256', bioco_import_timeline_json($value));
}

/** The layout every timeline container gets. Must match Bioco_Import_Divi_Composer::timelineSection(). */
function bioco_import_timeline_layout(): array {
    $v = static fn(array $value): array => ['value' => $value];
    $rail = ['width' => '2px', 'style' => 'solid', 'color' => 'var(--wp--preset--color--bioco-border, #E1E4E8)'];
    $left = static fn(array $border): array => $v(['styles' => ['left' => $border]]);
    $none = ['top' => '0px', 'right' => '0px', 'bottom' => '0px', 'left' => '0px'];
    $size = ['desktop' => $v(['width' => '80%', 'maxWidth' => '1080px', 'alignment' => 'center'])];
    $column = ['desktop' => $v(['width' => '100%', 'minWidth' => '0px'])];
    $stacked = $v(['gridTemplateColumns' => 'minmax(0, 1fr)', 'rowGap' => '12px']);
    $start = $v(['alignItems' => 'flex-start']);
    return [
        'bioco-timeline-section' => ['spacing' => [
            'desktop' => $v(['padding' => ['top' => '54px', 'bottom' => '54px', 'left' => '0px', 'right' => '0px']]),
            'phone' => $v(['padding' => ['top' => '32px', 'bottom' => '32px', 'left' => '6vw', 'right' => '6vw']]),
        ]],
        'bioco-timeline-header' => ['sizing' => $size, 'spacing' => ['desktop' => $v(['padding' => $none, 'margin' => ['bottom' => '28px']])]],
        'bioco-timeline-item-row' => ['sizing' => $size, 'spacing' => [
            'desktop' => $v(['padding' => $none, 'margin' => ['bottom' => '0px']]),
            'tablet' => $v(['padding' => ['left' => '20px']]),
        ], 'border' => ['tablet' => $left($rail)], 'layout' => [
            'desktop' => $v(['display' => 'grid', 'gridColumnWidths' => 'manual', 'gridTemplateColumns' => '120px minmax(0, 1fr)', 'columnGap' => '24px', 'rowGap' => '28px', 'alignItems' => 'stretch']),
            'tablet' => $stacked, 'phone' => $stacked,
        ]],
        'bioco-timeline-badge-col' => ['layout' => [
            'desktop' => $v(['display' => 'flex', 'flexDirection' => 'column', 'alignItems' => 'flex-start']),
            'tablet' => $start, 'phone' => $start,
        ], 'sizing' => $column, 'spacing' => [
            'desktop' => $v(['padding' => ['bottom' => '28px']]),
            'tablet' => $v(['padding' => ['bottom' => '0px']]),
        ]],
        'bioco-timeline-item-content' => ['layout' => [
            'desktop' => $v(['display' => 'flex', 'flexDirection' => 'column', 'rowGap' => '10px']),
        ], 'sizing' => $column, 'spacing' => [
            'desktop' => $v(['padding' => ['bottom' => '28px', 'left' => '20px']]),
            'tablet' => $v(['padding' => ['left' => '0px']]),
        ], 'border' => ['desktop' => $left($rail), 'tablet' => $left(['width' => '0px'] + $rail)]],
    ];
}

/** Replace the layout of the timeline containers. Fingerprints decide whether the result may be saved. */
function bioco_import_timeline_converted(array $block): array {
    $class = $block['attrs']['module']['advanced']['htmlAttributes']['desktop']['value']['class'] ?? '';
    $layout = is_string($class) ? bioco_import_timeline_layout()[$class] ?? [] : [];
    if ($layout) $block['attrs']['module']['decoration'] = $layout + ($block['attrs']['module']['decoration'] ?? []);
    foreach ($block['innerBlocks'] as $index => $child) $block['innerBlocks'][$index] = bioco_import_timeline_converted($child);
    return $block;
}

/** One stored value or key as a browser reads it: without HTML entities, CSS escapes, comments and spacing. */
function bioco_import_timeline_plain(string $value): string {
    $value = html_entity_decode($value, ENT_QUOTES | ENT_HTML5, 'UTF-8');
    $value = preg_replace_callback('/\\\\(?:([0-9a-f]{1,6})\s?|([^\r\n]))/i', static fn(array $match): string => isset($match[2])
        ? $match[2] : html_entity_decode('&#x' . $match[1] . ';', ENT_QUOTES | ENT_HTML5, 'UTF-8'), $value);
    return strtolower(preg_replace(['~/\*.*?\*/~s', '/\s+/'], '', (string) $value));
}

/** Any imported timeline class or its column grid, wherever it is stored in the blocks. */
function bioco_import_timeline_marked(array $values): bool {
    foreach ($values as $key => $value) {
        if (is_array($value)) {
            if (bioco_import_timeline_marked($value)) return true;
            $value = '';
        }
        foreach ([(string) $key, (string) $value] as $text) {
            $text = bioco_import_timeline_plain($text);
            foreach (['bioco-timeline', 'bioco-divi-timeline', '120pxminmax(0,1fr)'] as $mark) {
                if (str_contains($text, $mark)) return true;
            }
        }
    }
    return false;
}

/** Byte ranges [start, length] of the outer Divi sections, found with WordPress' own delimiter syntax. */
function bioco_import_timeline_ranges(string $content): array {
    $pattern = '~<!--\s+(?P<closer>/)?wp:divi/section\s+(?:{(?:(?:[^}]+|}+(?=})|(?!}\s+/?-->).)*+)?}\s+)?(?P<void>/)?-->~s';
    if (preg_match_all($pattern, $content, $matches, PREG_SET_ORDER | PREG_OFFSET_CAPTURE) === false) throw new RuntimeException('Cannot read the page blocks.');
    $ranges = []; $depth = $start = 0;
    foreach ($matches as $match) {
        [$text, $offset] = $match[0];
        // Like WordPress, a self-closing delimiter never closes another block.
        $void = ($match['void'][0] ?? '') === '/';
        $closer = !$void && ($match['closer'][0] ?? '') === '/';
        if (!$closer && $depth === 0) $start = $offset;
        if (!$void) $depth += $closer ? -1 : 1;
        if ($depth < 0) break;
        if ($depth === 0) $ranges[] = [$start, $offset + strlen($text) - $start];
    }
    if ($depth !== 0) throw new RuntimeException('Die Abschnitte der Seite sind nicht sauber verschachtelt. Von Hand in Divi umstellen.');
    return $ranges;
}

/**
 * All blocks that may inherit Divi presets, without their nested blocks. Only WordPress' own
 * blocks, loose HTML and Divi's wrappers are known not to; modules may have any namespace.
 */
function bioco_import_timeline_modules(array $blocks): array {
    $modules = [];
    foreach ($blocks as $block) {
        $name = $block['blockName'] ?? 'core/freeform';
        if (!str_starts_with($name, 'core/') && !in_array($name, ['divi/placeholder', 'divi/layout'], true)) $modules[] = ['innerBlocks' => []] + $block;
        array_push($modules, ...bioco_import_timeline_modules($block['innerBlocks']));
    }
    return $modules;
}

/** The outer Divi sections as WordPress reads the page. */
function bioco_import_timeline_outer(array $blocks): array {
    $sections = [];
    foreach ($blocks as $block) {
        array_push($sections, ...($block['blockName'] === 'divi/section' ? [$block] : bioco_import_timeline_outer($block['innerBlocks'])));
    }
    return $sections;
}

/**
 * The only timeline section of a page as [start, length, block]. Anything else stops the page.
 * A block may also inherit the column grid, so its presets and variables are searched too.
 */
function bioco_import_timeline_find(string $content, callable $presets): array {
    $marked = static fn(array $blocks): bool => bioco_import_timeline_marked($blocks)
        || bioco_import_timeline_marked($presets(['innerBlocks' => $blocks]));
    $found = $sections = []; $outside = ''; $end = 0;
    foreach (bioco_import_timeline_ranges($content) as [$start, $length]) {
        $outside .= substr($content, $end, $start - $end);
        $end = $start + $length;
        $blocks = parse_blocks(substr($content, $start, $length));
        array_push($sections, ...$blocks);
        if ($marked($blocks)) $found[] = [$start, $length, $blocks[0]];
    }
    $canonical = static fn(array $blocks): array => array_map('bioco_import_timeline_canonical', $blocks);
    if ($canonical($sections) !== $canonical(bioco_import_timeline_outer(parse_blocks($content)))) {
        throw new RuntimeException('Die Blöcke der Seite sind beschädigt. Von Hand in Divi umstellen.');
    }
    $outside = parse_blocks($outside . substr($content, $end));
    if (bioco_import_timeline_marked($outside) || bioco_import_timeline_marked($presets(['innerBlocks' => bioco_import_timeline_modules($outside)]))) {
        throw new RuntimeException('Teile einer Timeline liegen ausserhalb eines Abschnitts. Von Hand in Divi umstellen.');
    }
    if (count($found) !== 1) {
        throw new RuntimeException(count($found) . ' Timeline-Abschnitte gefunden, erwartet ist genau einer. Von Hand in Divi umstellen.');
    }
    return $found[0];
}

/**
 * Compare the only timeline of a page with the known states.
 *
 * @param callable $presets Returns the inherited preset state of a section.
 * @return array{state: ?string, content: ?string, fingerprints: array<string, string>, dump: string}
 *         state: "former" (content holds the converted page), "current" or null when unknown
 */
function bioco_import_timeline_plan(string $content, callable $presets): array {
    [$start, $length, $section] = bioco_import_timeline_find($content, $presets);
    $converted = bioco_import_timeline_converted($section);
    $saved = bioco_import_timeline_canonical($section);
    $inherited = $presets($section);
    $prints = [
        'section' => bioco_import_timeline_fingerprint($saved),
        'presets' => bioco_import_timeline_fingerprint($inherited),
        'result' => bioco_import_timeline_fingerprint(bioco_import_timeline_canonical($converted)),
        'result-presets' => bioco_import_timeline_fingerprint($presets($converted)),
    ];
    $plan = ['state' => null, 'content' => null, 'fingerprints' => $prints,
        'dump' => bioco_import_timeline_json(['section' => $saved, 'presets' => $inherited])];
    $known = bioco_import_timeline_fingerprints();
    foreach ($known as $entry) {
        if ([$prints['section'], $prints['presets']] === [$entry['result'], $entry['result-presets']]) return ['state' => 'current'] + $plan;
    }
    if (in_array($prints, $known, true)) {
        // Only the bytes of this section change; the rest of the page is not serialized again.
        return ['state' => 'former', 'content' => substr_replace($content, serialize_block($converted), $start, $length)] + $plan;
    }
    return $plan;
}

/** What the command wrote from this former content, or null if its timeline is in no known former state. */
function bioco_import_timeline_written(string $former): ?string {
    // The presets may have changed since; the bytes of the page decide.
    [$start, $length, $section] = bioco_import_timeline_find($former, static fn(): array => []);
    $print = bioco_import_timeline_fingerprint(bioco_import_timeline_canonical($section));
    if (!in_array($print, array_column(bioco_import_timeline_fingerprints(), 'section'), true)) return null;
    return substr_replace($former, serialize_block(bioco_import_timeline_converted($section)), $start, $length);
}
