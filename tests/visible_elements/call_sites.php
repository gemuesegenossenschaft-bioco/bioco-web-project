<?php
/**
 * Lists every registration call in the owned PHP, including calls that no
 * request state reaches. `visible_elements` compares the list with what
 * recorder.php observed. This is a cross-check, never a source of owners.
 *
 * - `static`: literal name, self-contained callback. It registers the same
 *   element whoever runs it, so one observation accounts for it.
 * - `dynamic`: anything else, such as a call inside a helper or loop. One
 *   observation says nothing about the next.
 * - `opaque`: code that can call a function whose name cannot be read here.
 *
 * Usage: php call_sites.php <wordpress directory>
 */
require __DIR__ . '/tokens.php';
$wordpress = realpath($argv[1]);

// Recorded by recorder.php.
const HOOKS = ['add_filter', 'add_action', 'add_shortcode'];
// The first two parameters of each, as WordPress, ACF and Divi name them.
const PARAMETERS = [
    'add_filter' => ['hook_name', 'callback'],
    'add_action' => ['hook_name', 'callback'],
    'add_shortcode' => ['tag', 'callback'],
    'register_block_type' => ['block_type', 'args'],
    'register_block_type_from_metadata' => ['file_or_folder', 'args'],
    'acf_register_block_type' => ['block'],
    'acf_register_block' => ['block'],
    'register_module' => ['metadata_folder', 'args'],
];
const RECORDED = ['add_filter', 'add_action', 'add_shortcode', 'register_block_type', 'register_block_type_from_metadata',
    'acf_register_block_type', 'acf_register_block', 'register_module'];
// Same naming pattern, but no element on a public page. Anything else that
// matches the pattern is reported until recorder.php observes it.
const INERT = ['add_query_arg', 'add_option', 'add_post_meta', 'add_settings_error', 'add_theme_support', 'add_menu_page',
    'add_submenu_page', 'wp_add_dashboard_widget', 'add_management_page', 'register_setting', 'register_post_type', 'register_post_meta', 'register_rest_route',
    'wp_register_script', 'wp_register_style', 'wp_add_inline_script', 'wp_add_inline_style'];
// WordPress stores registrations here.
const REGISTRIES = ['wp_filter', 'shortcode_tags'];
const REGISTRY_CLASSES = ['wp_block_type_registry', 'wp_hook'];
const ASSETS = ['css', 'js', 'json', 'svg', 'png', 'webp', 'jpg', 'jpeg', 'gif', 'ico', 'woff', 'woff2', 'md'];

/** Index of the last token of the expression or statement that starts at $start. */
function ending(array $tokens, int $start, array $separators): int {
    for ($i = $start; isset($tokens[$i]); $i++) {
        if (in_array($tokens[$i][1], $separators, true)) return $i - 1;
        if (in_array($tokens[$i][1], ['(', '[', '{', '${', '#['], true)) $i = closing($tokens, $i);
        elseif (in_array($tokens[$i][1], [')', ']', '}'], true)) return $i - 1;
    }
    return count($tokens) - 1;
}

/** The arguments of the call whose opening bracket is at $open. */
function call_arguments(array $tokens, int $open): array {
    $arguments = [];
    for ($i = $open + 1, $close = closing($tokens, $open); $i < $close; $i = $end + 2) {
        $end = ending($tokens, $i, [',']);
        $arguments[] = array_slice($tokens, $i, $end - $i + 1);
    }
    return $arguments ?: [[]];
}

/** The arguments of a registration call in the order of $names, however they were passed. */
function ordered_arguments(array $arguments, array $names): array {
    $ordered = [];
    foreach ($arguments as $position => $argument) {
        // Even a keyword can name an argument, so the colon decides.
        if (($argument[1][1] ?? '') === ':') {
            $position = array_search($argument[0][1], $names, true);
            // `priority` and the like. As an array key, false would mean 0.
            if ($position === false) continue;
            $argument = array_slice($argument, 2);
        }
        $ordered[$position] = $argument;
    }
    return [$ordered[0] ?? [], $ordered[1] ?? []];
}

/** ['name' => 'x', ...] with one literal name and no way to replace it. */
function names_one_block(array $tokens): bool {
    if (($tokens[0][1] ?? '') !== '[' || closing($tokens, 0) !== count($tokens) - 1) return false;
    $names = [];
    foreach (call_arguments($tokens, 0) as $entry) {
        if (($entry[0][0] ?? null) !== T_CONSTANT_ENCAPSED_STRING || ($entry[1][0] ?? null) !== T_DOUBLE_ARROW) return false;
        if (trim($entry[0][1], '\'"') === 'name') $names[] = array_slice($entry, 2);
    }
    return count($names) === 1 && is_literal($names[0]);
}

/** Every function in the file: where it starts and ends, its name and its parameters. */
function functions_in(array $tokens): array {
    $functions = [];
    foreach ($tokens as $i => [$type]) {
        if (($type !== T_FUNCTION && $type !== T_FN) || ($tokens[$i - 1][0] ?? null) === T_USE) continue;
        $open = $i + 1;
        while (isset($tokens[$open]) && $tokens[$open][1] !== '(') $open++;
        if (!isset($tokens[$open])) continue;
        $close = closing($tokens, $open);
        $end = $close;
        if ($type === T_FN) {
            while ($tokens[$end][0] !== T_DOUBLE_ARROW) $end++;
            $end = ending($tokens, $end + 1, [',', ';']);
        } else {
            while (!in_array($tokens[$end][1], ['{', ';'], true)) $end = $tokens[$end][1] === '(' ? closing($tokens, $end) + 1 : $end + 1;
            if ($tokens[$end][1] === '{') $end = closing($tokens, $end);
        }
        $named = $type === T_FUNCTION && ($tokens[$i + 1][0] === T_STRING || $tokens[$i + 2][0] === T_STRING) && $tokens[$i + 1][1] !== '(';
        $functions[] = ['start' => $i, 'end' => $end, 'named' => $named, 'parameters_end' => $close,
            'parameters' => variables(array_slice($tokens, $open, $close - $open))];
    }
    return $functions;
}

function variables(array $tokens): array {
    return array_column(array_filter($tokens, static fn($token) => $token[0] === T_VARIABLE), 1);
}

/** Literals and __DIR__, joined by dots. */
function is_literal(array $tokens): bool {
    foreach ($tokens as $token) if (!in_array($token[0], [T_CONSTANT_ENCAPSED_STRING, T_DIR, T_LNUMBER], true) && $token[1] !== '.') return false;
    return $tokens !== [];
}

/** Does the callback depend on nothing but its own parameters? */
function is_self_contained(array $tokens): bool {
    if (is_literal($tokens)) return true;
    if (($tokens[0][0] ?? null) === T_STATIC) array_shift($tokens);
    if (in_array('$this', variables($tokens), true)) return false;
    $inner = functions_in($tokens);
    if ($inner && $inner[0]['start'] === 0 && $inner[0]['end'] === count($tokens) - 1) {
        if ($tokens[0][0] === T_FN) {
            // Every variable must be a parameter of a function around it.
            foreach ($tokens as $i => [$type, $text]) {
                $known = array_merge(...array_column(array_filter($inner, static fn($function) => $function['start'] <= $i && $i <= $function['end']), 'parameters'));
                if ($type === T_VARIABLE && !in_array($text, $known, true)) return false;
            }
            return true;
        }
        $body = array_search('{', array_column($tokens, 1), true);
        return $body !== false && !in_array(T_USE, array_column(array_slice($tokens, 0, $body), 0), true);
    }
    // ['Name', 'method'] or [Name::class, 'method']. static::class depends on the caller.
    if (($tokens[0][1] ?? '') !== '[' || closing($tokens, 0) !== count($tokens) - 1) return false;
    $pair = call_arguments($tokens, 0);
    $class = array_column($pair[0], 0);
    return count($pair) === 2 && is_literal($pair[1])
        && (is_literal($pair[0]) || (count($class) === 3 && in_array($class[0], [T_STRING, T_NAME_QUALIFIED, T_NAME_FULLY_QUALIFIED], true)
            && array_slice($class, 1) === [T_DOUBLE_COLON, T_CLASS]));
}

// 'add_shortcode', 'Some\\Class::register_module' and code such as "add_shortcode('x', ...)".
$names_registration = '/(?:^|\\\\|::)(?:' . implode('|', RECORDED) . ')$|\b(?:' . implode('|', RECORDED) . ')\s*\(/i';
$files = [$wordpress . '/deploy/bioco-mu-loader.php'];
$found = [];
$owned = [];
foreach (['mu-plugins', 'themes/bioco-divi'] as $directory) {
    foreach (new RecursiveIteratorIterator(new RecursiveDirectoryIterator($wordpress . '/web/app/' . $directory, FilesystemIterator::SKIP_DOTS)) as $file) {
        if ($file->getExtension() === 'php') $files[] = $file->getPathname();
        // An included .inc file would escape this list.
        elseif (!in_array($file->getExtension(), ASSETS, true) && str_contains(file_get_contents($file->getPathname()), '<?php')) {
            $found[] = ['file' => $file->getPathname(), 'line' => 1, 'function' => 'PHP ausserhalb einer .php-Datei', 'type' => 'opaque'];
        }
    }
}

foreach ($files as $path) {
    $tokens = code_tokens(file_get_contents($path));
    // Most files need neither of the next two, so they are built on demand.
    $functions = null;
    $values = [];
    $around = static function (int $i) use (&$functions, $tokens): array {
        $functions ??= functions_in($tokens);
        return array_values(array_filter($functions, static fn($function) => $function['start'] < $i && $i <= $function['end']));
    };
    // Variables live in the outermost named function, or in the file.
    $scope = static function (int $i) use ($around): int {
        foreach ($around($i) as $function) if ($function['named']) return $function['start'];
        return -1;
    };
    // What a variable that is called can hold. Null means: anything.
    $assigned = static function (int $at, string $name) use (&$values, $scope, $around, $tokens): array {
        if (!isset($values[$name])) foreach ($tokens as $i => [$type, $text]) {
            if ($type !== T_VARIABLE || $text !== $name) continue;
            $known =& $values[$name][$scope($i)];
            $operator = $tokens[$i + 1][1] ?? '';
            $before = strtolower(ltrim($tokens[$i - 1][1] ?? '', '\\'));
            // The caller chooses a parameter, whatever its default. It matters only inside its function.
            $parameter = array_values(array_filter($around($i), static fn($function) => $i < $function['parameters_end']))[0] ?? null;
            $list = ending($tokens, $i, []) + 1;
            if (in_array($before, ['callable', 'closure'], true)) $known[] = [[T_CONSTANT_ENCAPSED_STRING, "'callable'", 0]];
            elseif ($parameter) $known[] = [$parameter['start'], $parameter['end']];
            elseif ($before === 'global') $known[] = null;
            elseif (in_array($operator, [',', ']', ')'], true) && ($tokens[$list + 1][1] ?? '') === '=') $known[] = null;
            elseif ($operator === '=' || $operator === '??=') $known[] = array_slice($tokens, $i + 2, ending($tokens, $i + 2, [';', ',']) - $i - 1);
            elseif (in_array($before, ['as', '=>', '&'], true) && in_array($operator, [')', ',', ']', '=>'], true)
                && in_array(T_AS, array_column(array_slice($tokens, max(0, $i - 4), 4), 0), true)) $known[] = null;
            elseif (in_array($operator, ['.=', '+='], true)) $known[] = null;
            unset($known);
        }
        $possible = [];
        foreach ($values[$name][$scope($at)] ?? [] as $value) {
            if (is_int($value[0] ?? null)) {
                if ($at < $value[0] || $value[1] < $at) continue;
                $value = null;
            }
            $possible[] = $value;
        }
        return $possible;
    };
    $is_known = static function (int $i, string $name, callable $accepts) use ($assigned): bool {
        $values = $assigned($i, $name);
        foreach ($values as $value) if ($value === null || !$accepts($value)) return false;
        return $values !== [];
    };
    // A callback variable must have one possible value: assigned once, as a
    // statement of the same function, and otherwise only handed to add_filter()
    // and its relatives. Any other mention could change it.
    $has_one_value = static function (int $i, string $name) use ($around, $tokens): bool {
        $function = array_slice($around($i), -1)[0] ?? null;
        if (!$function) return false;
        $body = array_slice($tokens, $function['start'], $function['end'] - $function['start'] + 1);
        foreach ($body as [$type, $text]) {
            if ($text === '$' || $text === '${' || in_array($type, [T_INCLUDE, T_INCLUDE_ONCE, T_REQUIRE, T_REQUIRE_ONCE], true)
                || ($type === T_STRING && in_array(strtolower($text), ['extract', 'parse_str'], true))) return false;
        }
        $values = [];
        $mentions = 0;
        foreach ($body as $at => [$type, $text]) {
            if ($type !== T_VARIABLE || $text !== $name) continue;
            $mentions++;
            if (($body[$at + 1][1] ?? '') === '=' && in_array($body[$at - 1][1], [';', '{', '}'], true)) $values[] = array_slice($body, $at + 2, ending($body, $at + 2, [';']) - $at - 1);
            elseif (preg_match('/^(?:add|remove|has)_(?:filter|action) \( \'[^\']*\' , $/', source(array_slice($body, $at - 4, 4)) . ' ')
                && in_array($body[$at + 1][1], [',', ')'], true)) $mentions--;
        }
        return count($values) === 1 && $mentions === 1 && is_self_contained($values[0]);
    };
    // The callee itself is code in this file, which is scanned like any other.
    $is_readable = static fn(array $value) => count($value) === 1 && ($value[0][0] === T_CONSTANT_ENCAPSED_STRING || strtolower($value[0][1]) === 'null')
        || in_array($value[$value[0][0] === T_STATIC ? 1 : 0][0], [T_FUNCTION, T_FN], true)
            && functions_in($value)[0]['end'] === count($value) - 1;

    // Only an unconditional global function replaces a WordPress function of the
    // same name. So skip everything in braces and between `if (...):` and `endif`.
    // PHP allows no declaration as the body of an `if` without either.
    if (!in_array(T_NAMESPACE, array_column($tokens, 0), true)) {
        for ($i = 0; isset($tokens[$i]); $i++) {
            if (in_array($tokens[$i][1], ['{', '${'], true)) $i = closing($tokens, $i);
            elseif ($tokens[$i][0] === T_FUNCTION && ($tokens[$i + 1][0] ?? null) === T_STRING) $owned[strtolower($tokens[$i + 1][1])] = true;
            else $i = alternative_end($tokens, $i) ?? $i;
        }
    }

    foreach ($tokens as $i => [$type, $text, $line]) {
        $called = ($tokens[$i + 1][1] ?? '') === '(';
        if (!$called && !in_array($type, [T_STRING, T_NAME_FULLY_QUALIFIED, T_VARIABLE, T_CONSTANT_ENCAPSED_STRING, T_ENCAPSED_AND_WHITESPACE, T_EVAL], true)) continue;
        $before = $tokens[$i - 1][0] ?? null;
        $site = ['file' => $path, 'line' => $line, 'function' => $text, 'type' => 'opaque'];
        if (in_array($type, [T_STRING, T_NAME_FULLY_QUALIFIED], true)) {
            $name = strtolower(ltrim($text, '\\'));
            if (in_array($name, REGISTRY_CLASSES, true)) $found[] = $site;
            // use function add_shortcode as something;
            if ($before === T_FUNCTION && $tokens[$i - 2][0] === T_USE && in_array($name, RECORDED, true)) $found[] = $site;
            if (!$called || in_array($before, [T_FUNCTION, T_OBJECT_OPERATOR, T_NULLSAFE_OBJECT_OPERATOR, T_NEW], true)
                || ($before === T_DOUBLE_COLON && $name !== 'register_module')) continue;
            if (in_array($name, RECORDED, true)) {
                [$target, $callback] = ordered_arguments(call_arguments($tokens, $i + 1), PARAMETERS[$name]);
                if (in_array($name, HOOKS, true)) {
                    $static = is_literal($target) && (is_self_contained($callback)
                        || (count($callback) === 1 && $callback[0][0] === T_VARIABLE && $has_one_value($i, $callback[0][1])));
                } else $static = str_starts_with($name, 'acf_') ? names_one_block($target) : is_literal($target);
                $enclosing = $around($i);
                $outermost = array_values(array_filter($enclosing, static fn($function) => $function['named']))[0] ?? null;
                if (!$outermost) {
                    // Outside a named function: the whole statement.
                    for ($start = 0; ($end = statement_end($tokens, $start)) < $i; ) $start = $end + 1;
                    $outermost = ['start' => $start, 'end' => $end];
                }
                $found[] = ['function' => $name, 'type' => $static ? 'static' : 'dynamic', 'target' => source($target),
                    'helper' => (bool) array_merge(...array_column($enclosing, 'parameters')),
                    'fingerprint' => code_fingerprint(source(array_slice($tokens, $outermost['start'], $outermost['end'] - $outermost['start'] + 1)))] + $site;
            } elseif (in_array($name, ['call_user_func', 'call_user_func_array', 'create_function'], true)) {
                if ($name === 'create_function' || !is_self_contained(call_arguments($tokens, $i + 1)[0])) $found[] = $site;
            } elseif (preg_match('/^(?:acf_|wp_)?(?:add|register)_/', $name) && !in_array($name, INERT, true)) {
                $found[] = ['function' => $name, 'type' => 'static'] + $site;
            }
        } elseif ($type === T_CONSTANT_ENCAPSED_STRING || $type === T_ENCAPSED_AND_WHITESPACE) {
            // call_user_func('add_shortcode', ...), eval("add_shortcode(...)"), 'add_' . 'shortcode'.
            if ($before === null && ($tokens[$i - 1][1] ?? '') === '.' && ($tokens[$i - 2][0] ?? null) === $type) continue;
            $value = '';
            for ($next = $i; ($tokens[$next][0] ?? null) === $type; $next += 2) {
                $value .= $type === T_CONSTANT_ENCAPSED_STRING ? substr($tokens[$next][1], 1, -1) : $tokens[$next][1];
                if (($tokens[$next + 1][1] ?? '') !== '.') break;
            }
            $asks = ($tokens[$i - 1][1] ?? '') === '(' && ltrim($tokens[$i - 2][1] ?? '', '\\') === 'function_exists';
            if (!$asks && (preg_match($names_registration, $value) || in_array($value, REGISTRIES, true)
                || in_array(strtolower(ltrim($value, '\\')), REGISTRY_CLASSES, true))) $found[] = ['function' => 'Zeichenkette ' . substr($text, 0, 60)] + $site;
        } elseif ($type === T_EVAL || ($type === T_VARIABLE && in_array(substr($text, 1), REGISTRIES, true))) {
            $found[] = $site;
        } elseif ($type === T_VARIABLE && $called && $before !== T_NEW) {
            $direct = !in_array($before, [T_OBJECT_OPERATOR, T_NULLSAFE_OBJECT_OPERATOR, T_DOUBLE_COLON], true) && ($tokens[$i - 1][1] ?? '') !== '$';
            if (!$direct || !$is_known($i, $text, $is_readable)) $found[] = ['function' => $text . '()'] + $site;
        } elseif ($type === null && in_array($text, [']', ')', '}'], true) && $called) {
            $found[] = ['function' => str_replace(' ', '', source(array_slice($tokens, max(0, $i - 3), 4))) . '()'] + $site;
        }
    }
}
$found = array_filter($found, static fn($site) => in_array($site['function'], RECORDED, true) || !isset($owned[$site['function']]));
echo json_encode(array_values(array_map(static fn($site) => ['file' => str_replace([$wordpress . '/web/app/', $wordpress . '/'], '', $site['file'])] + $site, $found)), JSON_THROW_ON_ERROR | JSON_UNESCAPED_SLASHES);
