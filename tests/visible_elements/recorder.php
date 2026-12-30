<?php
/**
 * Recording adapter for tests/visible_elements.
 *
 * Runs the real mu-plugin loader, plugins and theme bootstrap against recording
 * stand-ins for the WordPress, ACF and Divi registration calls. Prints one JSON
 * object per registration. It knows nothing about owners.
 *
 * Usage: php recorder.php <wordpress directory>
 *
 * A WordPress function without a stand-in stops the run. That is intended: a new
 * registration API must be added here before its output can go unnoticed.
 */

namespace ET\Builder\Packages\ModuleLibrary {
    final class ModuleRegistration {
        public static function register_module(string $folder, array $args = []): void {
            \Visible_Element_Recorder::from_metadata('divi-module', $folder . '/module.json');
        }
    }
}

namespace {
    error_reporting(E_ALL);
    ini_set('display_errors', 'stderr');

    final class Visible_Element_Recorder {
        public static string $app = '';
        public static array $elements = [];
        public static array $hooks = [];
        private static array $seen = [];

        public static function add(string $kind, string $name, string $file, int $line): void {
            $id = $kind . ':' . $name;
            // A second registration of the same name is a second emitter.
            $number = self::$seen[$id] = (self::$seen[$id] ?? 0) + 1;
            if ($number > 1) $id .= '#' . $number;
            self::$elements[] = ['id' => $id, 'kind' => $kind, 'source' => self::relative($file), 'line' => $line];
        }

        public static function from_metadata(string $kind, string $path): void {
            $metadata = json_decode((string) file_get_contents($path), true, 512, JSON_THROW_ON_ERROR);
            self::add($kind, $metadata['name'], $path, 1);
        }

        public static function called(string $kind, string $name): void {
            [$file, $line] = self::caller();
            self::add($kind, $name, $file, $line);
        }

        public static function hook(string $hook, $callback, int $priority): void {
            [$file, $line] = self::caller();
            if (is_string($callback)) $name = $callback;
            elseif (is_array($callback)) $name = (is_object($callback[0]) ? get_class($callback[0]) : $callback[0]) . '::' . $callback[1];
            elseif ($callback instanceof Closure) $name = 'closure(' . self::relative($file) . ')';
            else $name = get_class($callback);
            self::add('hook', $hook . ':' . $name, $file, $line);
            self::$hooks[$hook][$priority][] = $callback;
        }

        public static function fire(string $hook, array $args = []): void {
            while (!empty(self::$hooks[$hook])) {
                // Callbacks may register more work on the hook that is running.
                ksort(self::$hooks[$hook]);
                $priority = array_key_first(self::$hooks[$hook]);
                $callback = array_shift(self::$hooks[$hook][$priority]);
                if (!self::$hooks[$hook][$priority]) unset(self::$hooks[$hook][$priority]);
                $callback(...$args);
            }
        }

        private static function relative(string $file): string {
            $file = realpath($file) ?: $file;
            return str_starts_with($file, self::$app . '/') ? substr($file, strlen(self::$app) + 1) : $file;
        }

        private static function caller(): array {
            foreach (debug_backtrace(DEBUG_BACKTRACE_IGNORE_ARGS) as $frame) {
                if (($frame['file'] ?? __FILE__) !== __FILE__) return [$frame['file'], $frame['line']];
            }
            throw new LogicException('Registration without a caller.');
        }
    }

    // Registration calls: observed.
    function add_filter($hook, $callback, $priority = 10, $args = 1) { Visible_Element_Recorder::hook($hook, $callback, $priority); return true; }
    function add_action($hook, $callback, $priority = 10, $args = 1) { return add_filter($hook, $callback, $priority, $args); }
    function add_shortcode($tag, $callback) { Visible_Element_Recorder::called('shortcode', $tag); }
    function register_block_type($type, $args = []) {
        if (is_dir($type)) $type .= '/block.json';
        if (is_file($type)) Visible_Element_Recorder::from_metadata('block', $type);
        else Visible_Element_Recorder::called('block', $type);
    }
    function register_block_type_from_metadata($type, $args = []) { register_block_type($type, $args); }
    function acf_register_block_type($block) { Visible_Element_Recorder::called('block', 'acf/' . $block['name']); }
    function acf_register_block($block) { acf_register_block_type($block); }

    // Everything else the bootstrap needs: an anonymous visitor on an ordinary page.
    function __($text, $domain = 'default') { return $text; }
    function __return_true() { return true; }
    function __return_false() { return false; }
    function __return_empty_array() { return []; }
    function remove_filter(...$args) { return true; }
    function apply_filters($hook, $value, ...$args) { return $value; }
    function plugin_dir_url($file) { return 'https://example.test/plugins/'; }
    function content_url($path = '') { return 'https://example.test/' . $path; }
    function home_url($path = '') { return 'https://example.test' . $path; }
    function get_template_directory() { return Visible_Element_Recorder::$app . '/themes/Divi'; }
    function get_template_directory_uri() { return 'https://example.test/themes/Divi'; }
    function get_stylesheet_directory() { return Visible_Element_Recorder::$app . '/themes/bioco-divi'; }
    function get_stylesheet_directory_uri() { return 'https://example.test/themes/bioco-divi'; }
    function get_option($name, $default = false) { return $default; }
    function wp_json_encode($value, $flags = 0) { return json_encode($value, $flags); }
    function wp_get_environment_type() { return 'local'; }
    function is_admin() { return false; }
    function is_404() { return false; }
    function get_post($post = null) { return null; }
    foreach (['wp_register_script', 'wp_register_style', 'wp_enqueue_script', 'wp_enqueue_style',
        'wp_add_inline_script', 'wp_add_inline_style', 'register_post_type', 'register_setting',
        'register_rest_route', 'add_menu_page', 'add_management_page', 'add_submenu_page'] as $inert) {
        eval('function ' . $inert . '(...$args) { return true; }');
    }

    $wordpress = realpath($argv[1] ?? '') ?: exit("Usage: php recorder.php <wordpress directory>\n");
    $app = Visible_Element_Recorder::$app = $wordpress . '/web/app';
    define('ABSPATH', $wordpress . '/');
    define('WPMU_PLUGIN_DIR', $app . '/mu-plugins');
    $_SERVER['REQUEST_URI'] = '/';

    // The deployed loader names the plugins and their order. It looks beside
    // itself, so give a copy the layout of an installed mu-plugins directory.
    $installed = sys_get_temp_dir() . '/bioco-visible-elements-' . bin2hex(random_bytes(8));
    mkdir($installed);
    copy($wordpress . '/deploy/bioco-mu-loader.php', $installed . '/bioco-mu-loader.php');
    foreach (glob($app . '/mu-plugins/*', GLOB_ONLYDIR) as $plugin) symlink($plugin, $installed . '/' . basename($plugin));
    register_shutdown_function(static function () use ($installed) {
        array_map('unlink', glob($installed . '/*'));
        rmdir($installed);
    });

    ob_start();
    require $installed . '/bioco-mu-loader.php';
    require $app . '/themes/bioco-divi/functions.php';
    if (ob_get_clean() !== '') throw new RuntimeException('Owned code prints while it is being loaded.');

    // Registrations made inside these callbacks count as well. Their output does not.
    ob_start();
    foreach (['muplugins_loaded', 'plugins_loaded', 'after_setup_theme', 'acf/init', 'init', 'widgets_init',
        'wp_loaded', 'rest_api_init', 'admin_menu', 'admin_init', 'wp', 'template_redirect',
        'wp_enqueue_scripts', 'wp_head', 'wp_body_open', 'wp_footer'] as $hook) {
        Visible_Element_Recorder::fire($hook);
    }
    ob_end_clean();

    // WordPress finds templates by file, not by registration.
    $theme = new RecursiveIteratorIterator(new RecursiveDirectoryIterator($app . '/themes/bioco-divi', FilesystemIterator::SKIP_DOTS));
    foreach ($theme as $file) {
        $path = $file->getPathname();
        if (!in_array($file->getExtension(), ['php', 'html'], true) || $path === $app . '/themes/bioco-divi/functions.php') continue;
        Visible_Element_Recorder::add('template', substr($path, strlen($app . '/themes/')), $path, 1);
    }

    echo json_encode(Visible_Element_Recorder::$elements, JSON_THROW_ON_ERROR | JSON_UNESCAPED_SLASHES);
}
