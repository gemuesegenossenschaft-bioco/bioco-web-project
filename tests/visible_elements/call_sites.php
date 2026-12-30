<?php
/**
 * Lists every registration call in the owned PHP, including calls that no
 * request state reaches. `visible_elements` compares the list with what
 * recorder.php observed. This is a cross-check, never a source of owners.
 *
 * Usage: php call_sites.php <wordpress directory>
 */
$wordpress = realpath($argv[1]);
$files = [$wordpress . '/deploy/bioco-mu-loader.php'];
foreach (['mu-plugins', 'themes/bioco-divi'] as $directory) {
    foreach (new RecursiveIteratorIterator(new RecursiveDirectoryIterator($wordpress . '/web/app/' . $directory, FilesystemIterator::SKIP_DOTS)) as $file) {
        if ($file->getExtension() === 'php') $files[] = $file->getPathname();
    }
}

// Recorded by recorder.php.
$recorded = ['add_filter', 'add_action', 'add_shortcode', 'register_block_type', 'register_block_type_from_metadata',
    'acf_register_block_type', 'acf_register_block', 'register_module'];
// Same naming pattern, but no element on a public page. Anything else that
// matches the pattern is reported until recorder.php observes it.
$inert = ['add_query_arg', 'add_option', 'add_post_meta', 'add_settings_error', 'add_theme_support', 'add_menu_page',
    'add_submenu_page', 'add_management_page', 'register_setting', 'register_post_type', 'register_rest_route',
    'wp_register_script', 'wp_register_style', 'wp_add_inline_script', 'wp_add_inline_style'];

$owned = [];
$found = [];
foreach ($files as $path) {
    $code = file_get_contents($path);
    if (!preg_match('/(?:add|register)_|\$wp_filter/i', $code)) continue;
    $tokens = array_values(array_filter(token_get_all($code),
        static fn($token) => !in_array($token[0], [T_WHITESPACE, T_COMMENT, T_DOC_COMMENT], true)));
    foreach ($tokens as $i => $token) {
        if (!is_array($token)) continue;
        [$type, $text, $line] = $token;
        $before = $tokens[$i - 1][0] ?? null;
        $site = ['file' => str_replace([$wordpress . '/web/app/', $wordpress . '/'], '', $path), 'line' => $line];
        if (in_array($type, [T_STRING, T_NAME_FULLY_QUALIFIED], true) && ($tokens[$i + 1] ?? null) === '(') {
            $name = strtolower(ltrim($text, '\\'));
            if ($before === T_FUNCTION) { $owned[$name] = true; continue; }
            if (in_array($before, [T_OBJECT_OPERATOR, T_NULLSAFE_OBJECT_OPERATOR, T_NEW], true)) continue;
            if ($before === T_DOUBLE_COLON && $name !== 'register_module') continue;
            if (in_array($name, $recorded, true)
                || (preg_match('/^(?:acf_|wp_)?(?:add|register)_/', $name) && !in_array($name, $inert, true))) {
                $found[] = $site + ['function' => $name];
            }
        } elseif ($type === T_CONSTANT_ENCAPSED_STRING) {
            // call_user_func('add_shortcode', ...) and the like.
            $name = strtolower(ltrim(trim($text, '\'"'), '\\'));
            $asks = $before === '(' && ltrim($tokens[$i - 2][1] ?? '', '\\') === 'function_exists';
            if (in_array($name, $recorded, true) && !$asks) $found[] = $site + ['function' => "'" . $name . "'"];
        } elseif ($type === T_VARIABLE && $text === '$wp_filter') {
            $found[] = $site + ['function' => '$wp_filter'];
        }
    }
}
echo json_encode(array_values(array_filter($found, static fn($site) => !isset($owned[$site['function']]))), JSON_THROW_ON_ERROR);
