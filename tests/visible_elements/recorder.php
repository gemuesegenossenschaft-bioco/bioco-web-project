<?php
/**
 * Recording adapter for tests/visible_elements. Started by `visible_elements`,
 * which supplies the process limits; it refuses to run without them.
 *
 * Loads the real mu-plugin loader, plugins and theme bootstrap in one request
 * state, then runs every registered callback, including those registered along
 * the way, until nothing new appears. Prints one JSON object per registration.
 * It knows nothing about owners.
 *
 * Usage: php recorder.php <wordpress directory> <installed mu-plugins copy> <state> <functions to define>
 * The last two arguments are JSON.
 */

namespace ET\Builder\Packages\ModuleLibrary {
    final class ModuleRegistration {
        public static function register_module(string $metadata_folder, array $args = []): void {
            \Visible_Element_Recorder::from_metadata('divi-module', $metadata_folder . '/module.json', $args['render_callback'] ?? null);
        }
    }
}

namespace ET\Builder\VisualBuilder\Assets {
    final class PackageBuildManager {
        public static function register_package_build(array $build): void {}
    }
}

namespace {
    error_reporting(0);
    require __DIR__ . '/tokens.php';

    /** The request is over: redirect or wp_die(). */
    final class Request_Ended extends Exception {}

    final class Visible_Element_Recorder {
        public static string $app = '';
        public static string $loader = '';
        public static object $state;
        /** Stays set if owned code ends the process. */
        public static string $running = 'bootstrap';
        private static array $elements = [];
        private static array $callbacks = [];

        private const TEXT = 'Sichtprobe';
        private const HTML = '<p>Sichtprobe</p>';
        // Filters whose first argument reaches the visitor. A callback that is
        // not visible hands it back unchanged. The rest is what WordPress passes.
        private const DISPLAY = [
            'the_title' => [[self::TEXT, 1]],
            'single_post_title' => [[self::TEXT, 'post']],
            'get_the_archive_title' => [[self::TEXT, self::TEXT, '']],
            'get_the_archive_description' => [[self::HTML]],
            'document_title' => [[self::TEXT]],
            'document_title_parts' => [[['title' => self::TEXT, 'site' => self::TEXT]]],
            'widget_title' => [[self::TEXT, ['title' => self::TEXT], 'text']],
            'nav_menu_item_title' => [[self::TEXT, 'item', 'menu', 0]],
            'the_author' => [[self::TEXT]],
            'get_the_date' => [[self::TEXT, 'd.m.Y', 'post']],
            'get_the_time' => [[self::TEXT, 'H:i', 'post']],
            'bloginfo' => [[self::TEXT, 'name'], [self::TEXT, 'description']],
            'gettext' => [[self::TEXT, self::TEXT, 'bioco']],
            'comment_text' => [[self::HTML, null, []]],
            'the_content' => [[self::HTML]],
            'the_excerpt' => [[self::HTML]],
            'get_the_excerpt' => [[self::TEXT, 'post']],
            'the_content_more_link' => [[self::HTML, self::TEXT]],
            'the_password_form' => [[self::HTML, 'post']],
            'widget_text' => [[self::HTML, ['text' => self::HTML], null]],
            'widget_text_content' => [[self::HTML, ['text' => self::HTML], null]],
            'widget_block_content' => [[self::HTML, ['content' => self::HTML], null]],
            'wp_nav_menu_items' => [[self::HTML, 'menu']],
            'wp_nav_menu' => [[self::HTML, 'menu']],
            'wp_nav_menu_objects' => [[['item'], 'menu']],
            'walker_nav_menu_start_el' => [[self::HTML, 'item', 0, 'menu']],
            'wp_page_menu' => [[self::HTML, [], []]],
            'the_posts' => [[['post'], null]],
            'post_thumbnail_html' => [[self::HTML, 1, 1, 'full', []]],
            'wp_get_attachment_image' => [[self::HTML, 1, 'full', false, []]],
            'get_custom_logo' => [[self::HTML, 1]],
            'get_search_form' => [[self::HTML, []]],
            'the_category' => [[self::HTML, '', '']],
            'the_tags' => [[self::HTML, '', '', '', 1]],
            'do_shortcode_tag' => [[self::HTML, 'gallery', [], []]],
            'embed_oembed_html' => [[self::HTML, 'https://example.test/', [], 1]],
            'render_block' => [
                [self::HTML, ['blockName' => 'divi/text', 'attrs' => []], 'block'],
                [self::HTML, ['blockName' => 'core/paragraph', 'attrs' => []], 'block'],
                [self::HTML, ['blockName' => 'divi/section', 'attrs' => ['module' => ['advanced' => ['htmlAttributes' =>
                    ['desktop' => ['value' => ['class' => 'bioco-doi-state-success']]]]]]], 'block'],
            ],
        ];
        // Other hooks whose callbacks inspect their input. The rest get values by type.
        private const ARGUMENTS = [
            'body_class' => [[['page', 'et_fixed_nav']]],
            'et_theme_builder_template_layouts' => [[['et_template' => 1, 'et_body_layout' => ['id' => 1, 'enabled' => true, 'override' => true]]]],
            'rank_math/frontend/robots' => [[['index' => 'index']]],
            'divi_module_dynamic_content_resolved_value' => [
                ['', ['name' => 'bioco_event_description', 'post_id' => 1]],
                ['', ['name' => 'bioco_group_description', 'post_id' => 1]],
            ],
        ];
        private const LIFECYCLE = ['muplugins_loaded', 'plugins_loaded', 'after_setup_theme', 'acf/init', 'init',
            'widgets_init', 'wp_loaded', 'rest_api_init', 'admin_menu', 'admin_init', 'wp', 'template_redirect',
            'wp_enqueue_scripts', 'wp_head', 'wp_body_open', 'wp_footer'];

        public static function add(string $kind, string $name, string $source, $callback = null, ?string $hook = null, int $priority = 10, int $accepted = 1): void {
            [$file, $line, $function] = $kind === 'template' ? [$source, 1, 'template'] : self::caller();
            $element = ['id' => $kind . ':' . $name, 'kind' => $kind, 'source' => self::relative($source),
                'line' => $source === $file ? $line : 1, 'site' => [self::relative($file), $line, $function],
                'visible' => false, 'completed' => []];
            if ($callback instanceof Closure && $kind === 'hook') {
                $closure = new ReflectionFunction($callback);
                static $files = [];
                $files[$closure->getFileName()] ??= file($closure->getFileName());
                $lines = array_slice($files[$closure->getFileName()], $closure->getStartLine() - 1,
                    $closure->getEndLine() - $closure->getStartLine() + 1);
                $element['fingerprint'] = code_fingerprint(implode('', $lines));
            }
            // Running a callback again must not look like a second registration.
            $key = json_encode([$element['id'], $element['source'], $element['site'], $element['fingerprint'] ?? '']);
            if (isset(self::$elements[$key])) return;
            self::$elements[$key] = $element;
            if ($callback) self::$callbacks[$key] = [$callback, $kind, $hook, $priority, $accepted];
        }

        public static function from_metadata(string $kind, string $path, $callback = null): void {
            $metadata = json_decode((string) file_get_contents($path), true, 512, JSON_THROW_ON_ERROR);
            self::add($kind, $metadata['name'], $path, $callback);
        }

        public static function hook(string $hook, $callback, int $priority, int $accepted): void {
            $file = self::caller()[0];
            if (is_string($callback)) $name = $callback;
            elseif (is_array($callback)) $name = (is_object($callback[0]) ? get_class($callback[0]) : $callback[0]) . '::' . $callback[1];
            elseif ($callback instanceof Closure) $name = 'closure(' . self::relative($file) . ')';
            else $name = get_class($callback);
            self::add('hook', $hook . ':' . $name, $file, $callback, $hook, $priority, $accepted);
        }

        public static function templates(): void {
            // WordPress finds templates by file, not by registration.
            $theme = self::$app . '/themes/bioco-divi';
            foreach (new RecursiveIteratorIterator(new RecursiveDirectoryIterator($theme, FilesystemIterator::SKIP_DOTS)) as $file) {
                $path = $file->getPathname();
                if (!in_array($file->getExtension(), ['php', 'html'], true) || $path === $theme . '/functions.php') continue;
                if ($file->getExtension() === 'php' && only_declares(file_get_contents($path))) continue;
                self::add('template', substr($path, strlen(self::$app . '/themes/')), $path);
            }
        }

        public static function run_all(): void {
            foreach (self::LIFECYCLE as $hook) {
                while ($pending = array_filter(self::$callbacks, static fn($entry) => $entry[2] === $hook)) {
                    uasort($pending, static fn($a, $b) => $a[3] <=> $b[3]);
                    self::run(array_key_first($pending));
                }
            }
            while (self::$callbacks) self::run(array_key_first(self::$callbacks));
        }

        private static function run(string $key): void {
            [$callback, $kind, $hook, , $accepted] = self::$callbacks[$key];
            unset(self::$callbacks[$key]);
            self::$running = self::$elements[$key]['id'];
            if (is_string($callback) && str_contains($callback, '::')) $callback = explode('::', $callback, 2);
            if (is_string($callback) && !function_exists($callback)) stand_in($callback);
            $display = self::DISPLAY[str_starts_with((string) $hook, 'render_block_') && $hook !== 'render_block_data' ? 'render_block' : $hook] ?? null;
            $sets = $display ?? self::ARGUMENTS[$hook] ?? null;
            foreach ($sets ? array_map(static fn($set) => array_slice($set, 0, $accepted), $sets) : [self::arguments($callback, $kind)] as $number => $arguments) {
                [$completed, $visible] = self::call($callback, array_map([self::class, 'realistic'], $arguments), $display !== null);
                self::$elements[$key]['completed'][$number] = $completed;
                self::$elements[$key]['visible'] = self::$elements[$key]['visible'] || $visible;
            }
        }

        /** Objects that a constant cannot hold. */
        private static function realistic($argument) {
            return match (is_array($argument) ? $argument[0] ?? null : $argument) {
                'post' => is_array($argument) ? [example_post()] : example_post(),
                'item' => is_array($argument) ? [example_menu_item()] : example_menu_item(),
                'menu' => (object) ['theme_location' => 'primary', 'menu' => 1, 'menu_class' => 'menu', 'depth' => 0],
                'block' => new WP_Block(),
                default => $argument,
            };
        }

        private static function arguments($callback, string $kind): array {
            if ($kind === 'shortcode') return [[], '', ''];
            if ($kind === 'divi-module' || $kind === 'block') return [[], '', new WP_Block(), null];
            // call() reports a missing method like any other failure.
            if (is_array($callback) && !method_exists(...$callback)) return [];
            $function = is_array($callback) ? new ReflectionMethod(...$callback) : new ReflectionFunction($callback);
            return array_map(static function (ReflectionParameter $parameter) {
                $type = $parameter->getType() instanceof ReflectionNamedType ? $parameter->getType()->getName() : '';
                if (in_array($parameter->getName(), ['request', 'response', 'server'], true)) return new WP_REST_Request();
                // Untyped values are true: Divi passes "is this layout enabled?" this way.
                return ['array' => [], 'string' => 'Text', 'bool' => true, 'WP_Block' => new WP_Block()][$type] ?? 1;
            }, $function->getParameters());
        }

        /**
         * Returns whether the callback finished and whether a visitor could see
         * a result: any output, a string that is not the input, or, on a
         * display filter, any other change to the input.
         */
        private static function call($callback, array $arguments, bool $display): array {
            $before = json_encode($arguments[0] ?? null);
            $visible = false;
            for (;;) {
                $level = ob_get_level();
                ob_start();
                $completed = true;
                $result = '';
                $missing = null;
                try {
                    $result = $callback(...$arguments);
                } catch (Request_Ended $ended) {
                } catch (Throwable $error) {
                    $completed = false;
                    if (getenv('BIOCO_RECORDER_DEBUG')) fwrite(STDERR, self::$running . ': ' . $error->getMessage() . "\n");
                    if (preg_match('/^Call to undefined function (\w+)\(\)$/', $error->getMessage(), $match)) $missing = $match[1];
                }
                $output = '';
                while (ob_get_level() > $level) $output = ob_get_clean() . $output;
                // Also counts when the call is repeated: it may print only once.
                $visible = $visible || trim($output) !== '';
                if ($missing !== null) {
                    // call_sites.php reports unknown registration functions by name.
                    stand_in($missing);
                    continue;
                }
                $input = $arguments[0] ?? null;
                if ($completed && $display) $visible = $visible || json_encode(is_string($result) ? trim($result) : $result) !== $before;
                else $visible = $visible || (is_string($result) && trim($result) !== '' && $result !== $input);
                return [$completed, $visible];
            }
        }

        private static function relative(string $file): string {
            static $known = [];
            if ($file === self::$loader) return 'deploy/bioco-mu-loader.php';
            if (!isset($known[$file])) {
                $real = realpath($file) ?: $file;
                $known[$file] = str_starts_with($real, self::$app . '/') ? substr($real, strlen(self::$app) + 1) : $real;
            }
            return $known[$file];
        }

        private static function caller(): array {
            foreach (debug_backtrace(DEBUG_BACKTRACE_IGNORE_ARGS) as $frame) {
                if (isset($frame['file']) && $frame['file'] !== __FILE__) return [$frame['file'], $frame['line'], strtolower($frame['function'])];
            }
            return [__FILE__, 0, ''];
        }

        public static function result(): string {
            return json_encode(array_values(self::$elements), JSON_THROW_ON_ERROR | JSON_UNESCAPED_SLASHES);
        }
    }

    /** Ends the check even if owned code would catch an exception. */
    function forbid(string $what): never {
        fwrite(STDERR, $what . ' is forbidden while owned code is being observed (' . Visible_Element_Recorder::$running . ").\n");
        Visible_Element_Recorder::$running = '';
        exit(3);
    }

    /** Neutral replacement for a WordPress or Divi function that registers nothing. */
    function stand_in(string $name): void {
        $body = 'return "";';
        if (preg_match('/^(esc_|sanitize_|wp_kses|wp_strip|wp_slash$|wp_unslash$|maybe_|absint$|trailingslashit$)/', $name)) $body = 'return array_values($args)[0] ?? "";';
        elseif (preg_match('/^(is|has|in|did|doing)_/', $name)) $body = 'return state("active") ? true : "";';
        elseif (preg_match('/^(get_posts|get_terms|parse_blocks|wp_parse_args|shortcode_atts)$/', $name)) $body = 'return [];';
        eval('function ' . $name . '(...$args) { ' . $body . ' }');
    }

    // Parameters are named as in WordPress, because owned code may pass them by name.

    // Registration calls: observed.
    function add_filter($hook_name, $callback, $priority = 10, $accepted_args = 1) { Visible_Element_Recorder::hook($hook_name, $callback, $priority, $accepted_args); return true; }
    function add_action($hook_name, $callback, $priority = 10, $accepted_args = 1) { Visible_Element_Recorder::hook($hook_name, $callback, $priority, $accepted_args); return true; }
    function add_shortcode($tag, $callback) { Visible_Element_Recorder::add('shortcode', $tag, called_from(), $callback); }
    function register_block_type($block_type, $args = []) {
        if (is_dir($block_type)) $block_type .= '/block.json';
        if (is_file($block_type)) Visible_Element_Recorder::from_metadata('block', $block_type, $args['render_callback'] ?? null);
        else Visible_Element_Recorder::add('block', $block_type, called_from(), $args['render_callback'] ?? null);
    }
    function register_block_type_from_metadata($file_or_folder, $args = []) { register_block_type($file_or_folder, $args); }
    function acf_register_block_type($block) { Visible_Element_Recorder::add('block', 'acf/' . $block['name'], called_from(), $block['render_callback'] ?? null); }
    function acf_register_block($block) { acf_register_block_type($block); }
    function called_from(): string {
        foreach (debug_backtrace(DEBUG_BACKTRACE_IGNORE_ARGS) as $frame) if (($frame['file'] ?? __FILE__) !== __FILE__) return $frame['file'];
        return __FILE__;
    }

    // Request state: controlled by the matrix in __init__.py.
    function state(string $name) { return Visible_Element_Recorder::$state->$name ?? null; }
    function is_user_logged_in() { return (bool) state('user'); }
    function current_user_can(...$args) { return (bool) state('user'); }
    function get_current_user_id() { return state('user') ? 1 : 0; }
    function is_admin() { return (bool) state('admin'); }
    function wp_doing_ajax() { return (bool) state('ajax'); }
    function et_core_is_fb_enabled() { return (bool) state('builder'); }
    function et_fb_is_enabled() { return (bool) state('builder'); }
    function is_singular($post_types = '') { return state('singular') && ($post_types === '' || in_array(state('type'), (array) $post_types, true)); }
    function is_single(...$args) { return is_singular() && state('type') !== 'page'; }
    function is_page(...$args) { return is_singular('page'); }
    function is_archive() { return (bool) state('archive'); }
    function is_post_type_archive(...$args) { return is_archive(); }
    function is_search() { return (bool) state('search'); }
    function is_404() { return (bool) state('missing'); }
    function is_front_page() { return is_page(); }
    function is_home() { return false; }
    function get_post_type($post = null) { return state('type'); }
    function get_post_status($post = null) { return 'publish'; }
    function get_queried_object_id() { return state('singular') ? 1 : 0; }
    function get_the_ID() { return get_queried_object_id(); }
    function get_post($post = null, $output = 'OBJECT', $filter = 'raw') { return state('singular') ? example_post() : null; }
    function in_the_loop() { return (bool) state('singular'); }
    function is_main_query() { return true; }
    function example_post(): object {
        return (object) ['ID' => 1, 'post_type' => state('type') ?? 'page', 'post_status' => 'publish', 'post_parent' => 0,
            'post_name' => 'text', 'post_title' => 'Text', 'post_excerpt' => 'Text', 'post_content' => '<p>Text</p>'];
    }
    function example_menu_item(): object {
        return (object) ['ID' => 2, 'title' => 'Text', 'url' => 'https://example.test/', 'object' => 'page', 'object_id' => 1,
            'type' => 'post_type', 'menu_item_parent' => 0, 'classes' => [], 'current' => false];
    }

    final class WP_Block {
        public string $name = 'divi/text';
        public array $parsed_block = ['attrs' => [], 'id' => '1', 'orderIndex' => 0, 'storeInstance' => 1];
        public array $inner_blocks = [];
        public object $block_type;
        public function __construct() { $this->block_type = (object) ['name' => 'divi/text', 'category' => 'module']; }
    }
    /** The one REST request that owned code treats specially. */
    final class WP_REST_Request {
        public function get_route() { return '/divi/v1/loop/query-results'; }
        public function get_method() { return 'GET'; }
        public function get_params() { return ['query_type' => 'post_type', 'post_type' => 'bioco_vegetable', 'post_id' => 1]; }
        public function get_param($key) { return $this->get_params()[$key] ?? null; }
    }
    final class WP_Error { public function __construct(...$args) {} }

    // Values owned code relies on.
    function wp_verify_nonce(...$args) { return false; }
    function __($text, $domain = 'default') { return $text; }
    function __return_true() { return true; }
    function __return_false() { return false; }
    function __return_empty_array() { return []; }
    function apply_filters($hook_name, $value, ...$args) { return $value; }
    function plugin_dir_url($file) { return 'https://example.test/plugins/'; }
    function plugins_url(...$args) { return 'https://example.test/plugins/'; }
    function content_url($path = '') { return 'https://example.test/' . $path; }
    function home_url($path = '', $scheme = null) { return 'https://example.test' . $path; }
    function get_template_directory_uri() { return 'https://example.test/themes/Divi'; }
    function get_stylesheet_directory() { return Visible_Element_Recorder::$app . '/themes/bioco-divi'; }
    function get_stylesheet_directory_uri() { return 'https://example.test/themes/bioco-divi'; }
    function get_option($option, $default_value = false) { return $default_value ?: (state('active') ? '1' : $default_value); }
    function get_transient($transient) { return false; }
    function wp_json_encode($value, $flags = 0, $depth = 512) { return json_encode($value, $flags, $depth); }
    function wp_get_environment_type() { return 'local'; }
    function wp_die($message = '', ...$args) { if (is_string($message)) echo $message; throw new Request_Ended(); }
    function wp_redirect(...$args) { throw new Request_Ended(); }
    function wp_safe_redirect(...$args) { throw new Request_Ended(); }

    // Side effects stop the check. PHP allows replacing functions that
    // disable_functions removed, so these names must be missing here.
    $forbidden = explode(',', ini_get('disable_functions'));
    if (!in_array('file_put_contents', $forbidden, true)) exit("Start this file through tests/visible_elements.\n");
    foreach ([...$forbidden, 'wp_mail', 'wp_remote_get', 'wp_remote_post', 'wp_remote_head', 'wp_remote_request',
        'wp_safe_remote_get', 'wp_safe_remote_post', 'wp_safe_remote_head', 'wp_safe_remote_request',
        'download_url', 'media_sideload_image', 'media_handle_sideload', 'WP_Filesystem'] as $name) {
        // php://output is an ordinary response body, not a file.
        $allowed = $name === 'fopen' ? 'if (str_starts_with((string) reset($args), "php://")) throw new Request_Ended(); ' : '';
        eval('function ' . $name . '(...$args) { ' . $allowed . 'forbid("' . $name . '()"); }');
    }

    [, $wordpress, $installed, $state, $foreign] = $argv;
    Visible_Element_Recorder::$state = json_decode($state, false, 512, JSON_THROW_ON_ERROR);
    $app = Visible_Element_Recorder::$app = $wordpress . '/web/app';
    Visible_Element_Recorder::$loader = $installed . '/bioco-mu-loader.php';
    define('ABSPATH', $wordpress . '/');
    define('WPMU_PLUGIN_DIR', $app . '/mu-plugins');
    define('MINUTE_IN_SECONDS', 60);
    if (state('rest')) define('REST_REQUEST', true);
    $_SERVER['REQUEST_URI'] = '/';

    // WordPress and Divi define these on the real site. Keywords such as `if (` are no names.
    foreach (json_decode($foreign, true, 512, JSON_THROW_ON_ERROR) as $name) {
        if (!function_exists($name) && token_get_all('<?php ' . $name)[1][0] === T_STRING) stand_in($name);
    }

    register_shutdown_function(static function () {
        if (Visible_Element_Recorder::$running === '') return;
        $error = error_get_last();
        fwrite(STDERR, 'Owned code ended the process in ' . Visible_Element_Recorder::$running . ': ' . ($error['message'] ?? 'exit') . "\n");
        exit(1);
    });
    ob_start();
    require Visible_Element_Recorder::$loader;
    require $app . '/themes/bioco-divi/functions.php';
    if (ob_get_clean() !== '') {
        fwrite(STDERR, "Owned code prints while it is being loaded.\n");
        exit(1);
    }
    Visible_Element_Recorder::run_all();
    Visible_Element_Recorder::templates();
    Visible_Element_Recorder::$running = '';
    echo Visible_Element_Recorder::result();
}
