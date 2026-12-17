<?php
/**
 * Plugin Name:       __FF_NAME__
 * Description:       __FF_DESCRIPTION__
 * Version:           __FF_VERSION__
 * Requires at least: 5.8
 * Requires PHP:      7.4
 * Author:            __FF_AUTHOR__
 * License:           GPL-2.0-or-later
 * Text Domain:       __FF_SLUG__
 */

/*
 * Made by Forge (App settings → Embeds) for one data feed of one app. The site
 * address below is the one the app answered at when this was made. No API key
 * is in this file: the person pastes it into Settings → __FF_MENU__, it stays in
 * this site's database, and only this site's server sends it to the app.
 */

if (!defined('ABSPATH')) {
    exit;
}

define('__FF_CONST___VERSION', '__FF_VERSION__');
define('__FF_CONST___OPTION', '__FF_PREFIX___settings');

/** What Forge knew about the app and its feed when it made this plugin. */
function __FF_PREFIX___config() {
    return __FF_CONFIG__;
}

/* -------------------------------------------------------------------------
 * Settings
 * ---------------------------------------------------------------------- */

function __FF_PREFIX___settings() {
    $c = __FF_PREFIX___config();
    $defaults = array(
        'api_key' => '', 'site' => $c['site'], 'per_page' => 10, 'cache_minutes' => 10, 'button_text' => $c['button'],
        'title' => $c['layout']['title'], 'subtitle' => $c['layout']['subtitle'], 'facts' => $c['layout']['facts'],
        'description' => $c['layout']['description'], 'tags' => $c['layout']['tags'], 'link' => $c['layout']['link'],
        'footer' => $c['layout']['footer'], 'menus' => implode(', ', $c['menus']),
    );
    $saved = get_option(__FF_CONST___OPTION, array());
    return wp_parse_args(is_array($saved) ? $saved : array(), $defaults);
}

function __FF_PREFIX___feed_url() {
    $s = __FF_PREFIX___settings();
    $c = __FF_PREFIX___config();
    return apply_filters('__FF_PREFIX___feed_url', untrailingslashit($s['site']) . $c['path']);
}

/** The feed's filters this plugin may pass on: its own parameters, less paging. */
function __FF_PREFIX___filters() {
    $c = __FF_PREFIX___config();
    return array_values(array_diff($c['params'], array('q', 'page', 'limit', 'id')));
}

add_action('admin_menu', function () {
    add_options_page(__('__FF_MENU__', '__FF_SLUG__'), __('__FF_MENU__', '__FF_SLUG__'), 'manage_options', '__FF_SLUG__', '__FF_PREFIX___settings_page');
});

add_action('admin_init', function () {
    register_setting('__FF_PREFIX__', __FF_CONST___OPTION, array('sanitize_callback' => '__FF_PREFIX___sanitize'));
});

function __FF_PREFIX___sanitize($in) {
    $out = __FF_PREFIX___settings();
    $key = isset($in['api_key']) ? trim((string) $in['api_key']) : '';
    // An empty key field keeps the saved key: the page never prints it back.
    if ($key !== '') {
        $out['api_key'] = preg_replace('/[^A-Za-z0-9_\-]/', '', $key);
    }
    if (!empty($in['clear_key'])) {
        $out['api_key'] = '';
    }
    $site = esc_url_raw(trim((string) ($in['site'] ?? '')), array('https', 'http'));
    $out['site'] = $site !== '' ? untrailingslashit($site) : __FF_PREFIX___config()['site'];
    $out['per_page'] = max(1, min(100, (int) ($in['per_page'] ?? 10)));
    $out['cache_minutes'] = max(0, min(1440, (int) ($in['cache_minutes'] ?? 10)));
    $out['button_text'] = sanitize_text_field($in['button_text'] ?? '');
    foreach (array('title', 'subtitle', 'description', 'tags', 'link', 'menus') as $f) {
        $out[$f] = sanitize_text_field($in[$f] ?? '');
    }
    foreach (array('facts', 'footer') as $f) {
        $out[$f] = sanitize_textarea_field($in[$f] ?? '');
    }
    __FF_PREFIX___flush_cache();
    return $out;
}

function __FF_PREFIX___side_note() {
    $c = __FF_PREFIX___config();
    return $c['side'] === 'test'
        ? __('This plugin was made for the app\'s Test version: use a key made for Test (it starts fk_test_).', '__FF_SLUG__')
        : __('This plugin was made for the live app (Production): use a key made for Production (it starts fk_live_).', '__FF_SLUG__');
}

function __FF_PREFIX___settings_page() {
    if (!current_user_can('manage_options')) {
        return;
    }
    $c = __FF_PREFIX___config();
    $s = __FF_PREFIX___settings();
    $o = __FF_CONST___OPTION;
    $test = null;
    if (isset($_GET['__FF_PREFIX___test']) && check_admin_referer('__FF_PREFIX___test')) {
        $test = __FF_PREFIX___fetch(array('limit' => 1), false);
    }
    $field = function ($name, $label, $value, $help = '', $type = 'text', $placeholder = '') use ($o) {
        $id = '__FF_SLUG__-' . $name;
        echo '<tr><th scope="row"><label for="' . esc_attr($id) . '">' . esc_html($label) . '</label></th><td>';
        if ($type === 'textarea') {
            echo '<textarea id="' . esc_attr($id) . '" class="large-text code" rows="3" name="' . esc_attr($o . '[' . $name . ']') . '">' . esc_textarea($value) . '</textarea>';
        } else {
            echo '<input id="' . esc_attr($id) . '" type="' . esc_attr($type) . '" class="regular-text" name="' . esc_attr($o . '[' . $name . ']') . '" value="' . esc_attr($value) . '" placeholder="' . esc_attr($placeholder) . '">';
        }
        if ($help !== '') {
            echo '<p class="description">' . esc_html($help) . '</p>';
        }
        echo '</td></tr>';
    };
    ?>
    <div class="wrap">
        <h1><?php esc_html_e('__FF_MENU__', '__FF_SLUG__'); ?></h1>
        <p><?php echo esc_html(sprintf(__('Shows %1$s from %2$s on this site. Make an API key in Forge: open the app, App settings → API keys, for the same version (Test or Production) as the site address below.', '__FF_SLUG__'), $c['items'], $c['app'])); ?></p>
        <form method="post" action="options.php">
            <?php settings_fields('__FF_PREFIX__'); ?>
            <table class="form-table" role="presentation">
                <tr>
                    <th scope="row"><label for="__FF_SLUG__-key"><?php esc_html_e('API key', '__FF_SLUG__'); ?></label></th>
                    <td>
                        <input id="__FF_SLUG__-key" type="password" class="regular-text" autocomplete="new-password"
                               name="<?php echo esc_attr($o); ?>[api_key]" value=""
                               placeholder="<?php echo $s['api_key'] ? esc_attr(sprintf(__('Saved — ends in %s. Paste a new key to replace it.', '__FF_SLUG__'), substr($s['api_key'], -4))) : esc_attr($c['side'] === 'test' ? 'fk_test_…' : 'fk_live_…'); ?>">
                        <?php if ($s['api_key']) : ?>
                            <label><input type="checkbox" name="<?php echo esc_attr($o); ?>[clear_key]" value="1"> <?php esc_html_e('Remove the saved key', '__FF_SLUG__'); ?></label>
                        <?php endif; ?>
                        <p class="description"><?php esc_html_e('Kept on this server only; it is never sent to visitors\' browsers.', '__FF_SLUG__'); ?> <?php echo esc_html(__FF_PREFIX___side_note()); ?></p>
                    </td>
                </tr>
                <?php
                $field('site', __('App address', '__FF_SLUG__'), $s['site'], sprintf(__('Where %1$s answers. Made for: %2$s.', '__FF_SLUG__'), $c['app'], $c['site']), 'url');
                $field('per_page', sprintf(__('%s per page', '__FF_SLUG__'), ucfirst($c['items'])), $s['per_page'], '', 'number');
                $field('cache_minutes', __('Keep answers for (minutes)', '__FF_SLUG__'), $s['cache_minutes'], __('How long this site reuses an answer before asking the app again. 0 asks on every page view.', '__FF_SLUG__'), 'number');
                $field('button_text', __('Button text', '__FF_SLUG__'), $s['button_text'], '', 'text', __('Open', '__FF_SLUG__'));
                ?>
            </table>

            <h2><?php esc_html_e('What each card shows', '__FF_SLUG__'); ?></h2>
            <p><?php esc_html_e('Write a field\'s name in braces, like {title} or {employer.name}; "Test connection" below lists the fields the feed sends. A line whose fields are all empty is left out.', '__FF_SLUG__'); ?></p>
            <table class="form-table" role="presentation">
                <?php
                $field('title', __('Title', '__FF_SLUG__'), $s['title'], '', 'text', '{title}');
                $field('subtitle', __('Line under the title', '__FF_SLUG__'), $s['subtitle'], '', 'text', '{organisation.name}');
                $field('facts', __('Facts (one per line)', '__FF_SLUG__'), $s['facts'], __('Each line is a small label on the card.', '__FF_SLUG__'), 'textarea');
                $field('description', __('Description field', '__FF_SLUG__'), $s['description'], __('A field name, without braces. Formatting is removed and it is cut to a few lines.', '__FF_SLUG__'), 'text', 'description');
                $field('tags', __('Tags field', '__FF_SLUG__'), $s['tags'], __('A field holding a list, without braces.', '__FF_SLUG__'), 'text', 'skills');
                $field('footer', __('Footer (one part per line)', '__FF_SLUG__'), $s['footer'], '', 'textarea');
                $field('link', __('Link field', '__FF_SLUG__'), $s['link'], __('The field holding the address the card and its button open, without braces.', '__FF_SLUG__'), 'text', 'url');
                if (__FF_PREFIX___filters()) {
                    $field('menus', __('Filter menus', '__FF_SLUG__'), $s['menus'], sprintf(__('Which filters get a drop-down on the board, separated by commas. The feed takes: %s.', '__FF_SLUG__'), implode(', ', __FF_PREFIX___filters())));
                }
                ?>
            </table>
            <?php submit_button(); ?>
        </form>

        <h2><?php esc_html_e('Check the connection', '__FF_SLUG__'); ?></h2>
        <p><a class="button" href="<?php echo esc_url(wp_nonce_url(admin_url('options-general.php?page=__FF_SLUG__&__FF_PREFIX___test=1'), '__FF_PREFIX___test')); ?>"><?php esc_html_e('Test connection', '__FF_SLUG__'); ?></a></p>
        <?php if ($test !== null) : ?>
            <?php if (is_wp_error($test)) : ?>
                <div class="notice notice-error inline"><p><?php echo esc_html($test->get_error_message()); ?></p></div>
            <?php else : ?>
                <?php $rows = __FF_PREFIX___rows($test); ?>
                <div class="notice notice-success inline"><p><?php
                    echo esc_html(isset($test['total'])
                        ? sprintf(__('Connected. The feed has %1$d %2$s.', '__FF_SLUG__'), (int) $test['total'], $c['items'])
                        : __('Connected.', '__FF_SLUG__'));
                ?></p></div>
                <?php if ($rows) : ?>
                    <p><?php esc_html_e('Fields the feed sends, with the first one\'s values:', '__FF_SLUG__'); ?></p>
                    <table class="widefat striped" style="max-width:900px"><tbody>
                    <?php foreach (__FF_PREFIX___paths($rows[0]) as $path => $sample) : ?>
                        <tr><td><code>{<?php echo esc_html($path); ?>}</code></td><td><?php echo esc_html($sample); ?></td></tr>
                    <?php endforeach; ?>
                    </tbody></table>
                <?php endif; ?>
            <?php endif; ?>
        <?php endif; ?>

        <h2><?php esc_html_e('Put it on a page', '__FF_SLUG__'); ?></h2>
        <p><?php esc_html_e('Add a Shortcode block (or paste into any page):', '__FF_SLUG__'); ?></p>
        <p><code>[__FF_SHORTCODE__]</code> — <?php esc_html_e('the full board.', '__FF_SLUG__'); ?></p>
        <p><code>[__FF_SHORTCODE__ limit="5" search="no" paging="no"]</code> — <?php esc_html_e('the five newest only.', '__FF_SLUG__'); ?></p>
        <?php if (__FF_PREFIX___filters()) : ?>
            <p><code>[__FF_SHORTCODE__ <?php echo esc_html(strtolower(__FF_PREFIX___filters()[0])); ?>="…"]</code> — <?php echo esc_html(sprintf(__('a fixed selection. Any of: %s.', '__FF_SLUG__'), strtolower(implode(', ', __FF_PREFIX___filters())))); ?></p>
        <?php endif; ?>
        <p><?php echo esc_html(sprintf(__('For a sidebar, add the "%s" widget under Appearance → Widgets.', '__FF_SLUG__'), __FF_PREFIX___widget_name())); ?></p>
    </div>
    <?php
}

add_filter('plugin_action_links_' . plugin_basename(__FILE__), function ($links) {
    array_unshift($links, '<a href="' . esc_url(admin_url('options-general.php?page=__FF_SLUG__')) . '">' . esc_html__('Settings', '__FF_SLUG__') . '</a>');
    return $links;
});

/* -------------------------------------------------------------------------
 * The feed
 * ---------------------------------------------------------------------- */

/**
 * Ask the app's feed. $args are the feed's own parameters (q, page, limit and
 * its filters). Returns the decoded answer or a WP_Error.
 */
function __FF_PREFIX___fetch($args, $use_cache = true) {
    $s = __FF_PREFIX___settings();
    $c = __FF_PREFIX___config();
    if ($s['api_key'] === '') {
        return new WP_Error('__FF_PREFIX___no_key', __('No API key is saved yet (Settings → __FF_MENU__).', '__FF_SLUG__'));
    }
    $query = array();
    foreach ($c['params'] as $k) {
        if (isset($args[$k]) && $args[$k] !== '' && $args[$k] !== null) {
            $query[$k] = (string) $args[$k];
        }
    }
    $url = add_query_arg(array_map('rawurlencode', $query), __FF_PREFIX___feed_url());
    $cache_key = '__FF_PREFIX___' . md5($url . '|' . substr($s['api_key'], -8) . '|' . get_option('__FF_PREFIX___cache_gen', 1));
    $ttl = (int) $s['cache_minutes'] * MINUTE_IN_SECONDS;
    if ($use_cache && $ttl > 0) {
        $hit = get_transient($cache_key);
        if (is_array($hit)) {
            return $hit;
        }
    }
    $res = wp_remote_get($url, array(
        'timeout' => 15,
        'headers' => array('Authorization' => 'Bearer ' . $s['api_key'], 'Accept' => 'application/json'),
        'user-agent' => '__FF_SLUG__-WordPress/' . __FF_CONST___VERSION,
    ));
    if (is_wp_error($res)) {
        return new WP_Error('__FF_PREFIX___unreachable', sprintf(__('Could not reach %1$s: %2$s', '__FF_SLUG__'), $c['app'], $res->get_error_message()));
    }
    $code = (int) wp_remote_retrieve_response_code($res);
    $body = json_decode(wp_remote_retrieve_body($res), true);
    if ($code === 401) {
        return new WP_Error('__FF_PREFIX___key', sprintf(__('%1$s refused the API key. Check it was made for the version at the app address in Settings → __FF_MENU__ and has not been revoked. %2$s', '__FF_SLUG__'), $c['app'], __FF_PREFIX___side_note()));
    }
    if ($code === 403) {
        return new WP_Error('__FF_PREFIX___role', sprintf(__('%s answered that the key\'s role may not read this feed. Make a key that acts as a role which may.', '__FF_SLUG__'), $c['app']));
    }
    if ($code !== 200 || !is_array($body)) {
        return new WP_Error('__FF_PREFIX___bad_answer', sprintf(__('%1$s answered %2$d.', '__FF_SLUG__'), $c['app'], $code));
    }
    if ($use_cache && $ttl > 0) {
        set_transient($cache_key, $body, $ttl);
    }
    return $body;
}

function __FF_PREFIX___flush_cache() {
    // Bumping the generation makes every cached answer unreachable; they expire on their own.
    update_option('__FF_PREFIX___cache_gen', (int) get_option('__FF_PREFIX___cache_gen', 1) + 1, false);
}

/** The answer's rows: the answer itself when it is a list, else its first list. */
function __FF_PREFIX___rows($answer) {
    if (!is_array($answer)) {
        return array();
    }
    if (array_keys($answer) === range(0, count($answer) - 1)) {
        return $answer;
    }
    foreach ($answer as $value) {
        if (is_array($value) && ($value === array() || array_keys($value) === range(0, count($value) - 1))) {
            return $value;
        }
    }
    return array();
}

/** Every field of a row as a {path}, with a short sample of its value. */
function __FF_PREFIX___paths($row, $prefix = '') {
    $out = array();
    foreach ((array) $row as $k => $v) {
        $path = $prefix === '' ? (string) $k : $prefix . '.' . $k;
        if (is_array($v) && $v && array_keys($v) !== range(0, count($v) - 1)) {
            $out += __FF_PREFIX___paths($v, $path);
        } else {
            $out[$path] = wp_html_excerpt(__FF_PREFIX___value($v, false), 80, '…');
        }
    }
    return $out;
}

/* -------------------------------------------------------------------------
 * Showing rows
 * ---------------------------------------------------------------------- */

add_action('wp_enqueue_scripts', function () {
    wp_register_style('__FF_SLUG__', plugins_url('assets/__FF_SLUG__.css', __FILE__), array(), __FF_CONST___VERSION);
});

function __FF_PREFIX___get($row, $path) {
    $v = $row;
    foreach (explode('.', trim((string) $path)) as $part) {
        if ($part === '') {
            return null;
        }
        if (!is_array($v) || !array_key_exists($part, $v)) {
            return null;
        }
        $v = $v[$part];
    }
    return $v;
}

/** A value as words: dates in the site's format, numbers grouped, lists joined. */
function __FF_PREFIX___value($v, $pretty = true) {
    if ($v === null || $v === '' || $v === false) {
        return '';
    }
    if ($v === true) {
        return __('Yes', '__FF_SLUG__');
    }
    if (is_array($v)) {
        $parts = array();
        foreach ($v as $item) {
            $parts[] = is_array($item) ? (string) ($item['name'] ?? $item['label'] ?? $item['title'] ?? '') : __FF_PREFIX___value($item, $pretty);
        }
        return implode(', ', array_filter($parts, 'strlen'));
    }
    if ($pretty && is_string($v) && preg_match('/^\d{4}-\d{2}-\d{2}(?:[T ][\d:.]+(?:Z|[+-]\d{2}:?\d{2})?)?$/', $v)) {
        $t = strtotime($v);
        return $t ? date_i18n(get_option('date_format'), $t) : $v;
    }
    if ($pretty && (is_int($v) || is_float($v))) {
        return number_format_i18n($v, floor($v) == $v ? 0 : 2);
    }
    return (string) $v;
}

/** "{city}, {country}" for one row; empty when every field in it is empty. */
function __FF_PREFIX___fill($template, $row) {
    $any = false;
    $text = preg_replace_callback('/\{([A-Za-z0-9_.]+)\}/', function ($m) use ($row, &$any) {
        $value = __FF_PREFIX___value(__FF_PREFIX___get($row, $m[1]));
        if ($value !== '') {
            $any = true;
        }
        return $value;
    }, (string) $template);
    if (!$any && preg_match('/\{[A-Za-z0-9_.]+\}/', (string) $template)) {
        return '';
    }
    // Separators left at either end by an empty field go too: "Riyadh, " → "Riyadh".
    $text = preg_replace('/\s+/', ' ', $text);
    return trim(preg_replace('/^[\s,;:·|\/–—-]+|[\s,;:·|\/–—-]+$/u', '', $text));
}

function __FF_PREFIX___lines($template, $row) {
    $out = array();
    foreach (preg_split('/\r\n|\r|\n/', (string) $template) as $line) {
        $filled = __FF_PREFIX___fill($line, $row);
        if ($filled !== '') {
            $out[] = $filled;
        }
    }
    return $out;
}

/** A description as plain words: apps often write them in Markdown. */
function __FF_PREFIX___plain($text, $words = 28) {
    $t = wp_strip_all_tags((string) $text);
    $t = preg_replace('/^\s{0,3}#{1,6}\s*[^\n]*\n?/m', '', $t);          // headings ("## About the role")
    $t = preg_replace('/!?\[([^\]]*)\]\([^)]*\)/', '$1', $t);            // links and images
    $t = preg_replace('/^\s*(?:[-*+]|\d+[.)])\s+/m', '', $t);            // list markers
    $t = preg_replace('/(\*\*|__|\*|_|`|~~|^>\s?)/m', '', $t);           // emphasis, code, quotes
    return wp_trim_words(trim(preg_replace('/\s+/', ' ', $t)), $words);
}

function __FF_PREFIX___card($row, $compact = false) {
    $s = __FF_PREFIX___settings();
    $button = $s['button_text'] !== '' ? $s['button_text'] : __('Open', '__FF_SLUG__');
    $title = __FF_PREFIX___fill($s['title'], $row);
    $subtitle = __FF_PREFIX___fill($s['subtitle'], $row);
    $facts = __FF_PREFIX___lines($s['facts'], $row);
    $url = $s['link'] !== '' ? (string) __FF_PREFIX___get($row, $s['link']) : '';
    $url = preg_match('#^https?://#i', $url) ? $url : '';
    $description = $s['description'] !== '' ? __FF_PREFIX___get($row, $s['description']) : null;
    $tags = $s['tags'] !== '' ? __FF_PREFIX___get($row, $s['tags']) : null;
    $footer = __FF_PREFIX___lines($s['footer'], $row);
    ob_start();
    ?>
    <article class="ff-item">
        <h3 class="ff-title"><?php if ($url) : ?><a href="<?php echo esc_url($url); ?>" target="_blank" rel="noopener"><?php echo esc_html($title); ?></a><?php else : ?><?php echo esc_html($title); ?><?php endif; ?></h3>
        <?php if ($subtitle !== '') : ?><p class="ff-subtitle"><?php echo esc_html($subtitle); ?></p><?php endif; ?>
        <?php if ($facts) : ?>
            <ul class="ff-facts"><?php foreach (($compact ? array_slice($facts, 0, 3) : $facts) as $fact) : ?><li><?php echo esc_html($fact); ?></li><?php endforeach; ?></ul>
        <?php endif; ?>
        <?php if (!$compact) : ?>
            <?php if (is_string($description) && $description !== '') : ?>
                <p class="ff-desc"><?php echo esc_html(__FF_PREFIX___plain($description)); ?></p>
            <?php endif; ?>
            <?php if (is_array($tags) && $tags) : ?>
                <ul class="ff-tags"><?php foreach (array_slice($tags, 0, 6) as $tag) : $word = __FF_PREFIX___value(is_array($tag) ? array($tag) : $tag); if ($word === '') { continue; } ?><li><?php echo esc_html($word); ?></li><?php endforeach; ?></ul>
            <?php endif; ?>
            <?php if ($footer || $url) : ?>
                <div class="ff-foot">
                    <span class="ff-meta"><?php echo esc_html(implode(' · ', $footer)); ?></span>
                    <?php if ($url) : ?><a class="ff-button" href="<?php echo esc_url($url); ?>" target="_blank" rel="noopener"><?php echo esc_html($button); ?></a><?php endif; ?>
                </div>
            <?php endif; ?>
        <?php endif; ?>
    </article>
    <?php
    return ob_get_clean();
}

function __FF_PREFIX___notice($error) {
    // Visitors see a calm line; administrators see why.
    $msg = current_user_can('manage_options') ? $error->get_error_message() : __('This list is not available right now. Please try again later.', '__FF_SLUG__');
    return '<p class="ff-notice">' . esc_html($msg) . '</p>';
}

function __FF_PREFIX___menus() {
    $s = __FF_PREFIX___settings();
    $wanted = array_filter(array_map('trim', explode(',', (string) $s['menus'])), 'strlen');
    return array_values(array_intersect(__FF_PREFIX___filters(), $wanted));
}

/**
 * [__FF_SHORTCODE__ limit="10" search="yes" paging="yes" title="" q="" <filter>=""]
 */
add_shortcode('__FF_SHORTCODE__', function ($atts) {
    $c = __FF_PREFIX___config();
    $s = __FF_PREFIX___settings();
    $q_ = '__FF_QUERY__';
    $defaults = array('limit' => $s['per_page'], 'search' => 'yes', 'paging' => 'yes', 'q' => '', 'title' => '');
    foreach (__FF_PREFIX___filters() as $f) {
        $defaults[strtolower($f)] = '';
    }
    $a = shortcode_atts($defaults, array_change_key_case((array) $atts, CASE_LOWER), '__FF_SHORTCODE__');
    wp_enqueue_style('__FF_SLUG__');

    $can_search = in_array('q', $c['params'], true);
    $can_page = in_array('page', $c['params'], true);
    $search_on = $a['search'] !== 'no';
    $paging_on = $can_page && $a['paging'] !== 'no';
    $q = ($can_search && $search_on && isset($_GET[$q_ . 'q'])) ? sanitize_text_field(wp_unslash($_GET[$q_ . 'q'])) : $a['q'];
    $page = $paging_on && isset($_GET[$q_ . 'page']) ? max(1, (int) $_GET[$q_ . 'page']) : 1;
    $limit = max(1, min(100, (int) $a['limit']));

    $fixed = array();
    $chosen = array();
    foreach (__FF_PREFIX___filters() as $f) {
        $fixed[$f] = (string) $a[strtolower($f)];
        $chosen[$f] = $fixed[$f];
    }
    $menus = $search_on ? array_values(array_filter(__FF_PREFIX___menus(), function ($f) use ($fixed) { return $fixed[$f] === ''; })) : array();
    foreach ($menus as $f) {
        if (!empty($_GET[$q_ . $f])) {
            $chosen[$f] = sanitize_text_field(wp_unslash($_GET[$q_ . $f]));
        }
    }

    $args = array_merge($chosen, array('q' => $q, 'page' => $page, 'limit' => $limit));
    $data = __FF_PREFIX___fetch($args);
    $rows = is_wp_error($data) ? array() : __FF_PREFIX___rows($data);

    ob_start();
    echo '<div class="ff-board">';
    if ($a['title'] !== '') {
        echo '<h2 class="ff-board-title">' . esc_html($a['title']) . '</h2>';
    }
    if ($search_on && ($can_search || $menus)) {
        // A menu's choices come from the feed's own rows.
        $options = array();
        if ($menus) {
            $all = __FF_PREFIX___fetch(array_merge($fixed, array('limit' => 100)));
            foreach (is_wp_error($all) ? array() : __FF_PREFIX___rows($all) as $r) {
                foreach ($menus as $f) {
                    $v = __FF_PREFIX___get($r, $f);
                    // A yes/no field is sent back as the feed writes it: true or false, not PHP's "1" and "".
                    $v = is_bool($v) ? ($v ? 'true' : 'false') : $v;
                    if (is_scalar($v) && (string) $v !== '') {
                        $options[$f][(string) $v] = true;
                    }
                }
            }
        }
        $own = array($q_ . 'q', $q_ . 'page');
        foreach ($menus as $f) {
            $own[] = $q_ . $f;
        }
        $action = remove_query_arg($own);
        ?>
        <form class="ff-search" method="get" action="<?php echo esc_url($action); ?>" role="search">
            <?php foreach ($_GET as $k => $v) : if (in_array($k, $own, true) || is_array($v)) { continue; } ?>
                <input type="hidden" name="<?php echo esc_attr($k); ?>" value="<?php echo esc_attr(wp_unslash($v)); ?>">
            <?php endforeach; ?>
            <?php if ($can_search) : ?>
                <label class="ff-sr" for="<?php echo esc_attr($q_); ?>q"><?php esc_html_e('Search', '__FF_SLUG__'); ?></label>
                <input id="<?php echo esc_attr($q_); ?>q" type="search" name="<?php echo esc_attr($q_); ?>q" value="<?php echo esc_attr($q); ?>" placeholder="<?php echo esc_attr(sprintf(__('Search %s', '__FF_SLUG__'), $c['items'])); ?>">
            <?php endif; ?>
            <?php foreach ($menus as $f) : if (empty($options[$f])) { continue; } ksort($options[$f]); ?>
                <label class="ff-sr" for="<?php echo esc_attr($q_ . $f); ?>"><?php echo esc_html($f); ?></label>
                <select id="<?php echo esc_attr($q_ . $f); ?>" name="<?php echo esc_attr($q_ . $f); ?>">
                    <option value=""><?php echo esc_html(sprintf(__('Any %s', '__FF_SLUG__'), strtolower(trim(preg_replace('/([a-z])([A-Z])/', '$1 $2', $f))))); ?></option>
                    <?php foreach (array_keys($options[$f]) as $v) : ?>
                        <option value="<?php echo esc_attr($v); ?>" <?php selected($chosen[$f], $v); ?>><?php echo esc_html($v === 'true' ? __('Yes', '__FF_SLUG__') : ($v === 'false' ? __('No', '__FF_SLUG__') : $v)); ?></option>
                    <?php endforeach; ?>
                </select>
            <?php endforeach; ?>
            <button type="submit"><?php esc_html_e('Search', '__FF_SLUG__'); ?></button>
        </form>
        <?php
    }

    $searching = $q !== '' || array_filter(array_intersect_key($chosen, array_flip($menus)), 'strlen');
    if (is_wp_error($data)) {
        echo __FF_PREFIX___notice($data); // phpcs:ignore WordPress.Security.EscapeOutput -- escaped inside.
    } elseif (!$rows) {
        echo '<p class="ff-empty">' . esc_html($searching ? sprintf(__('No %s match your search.', '__FF_SLUG__'), $c['items']) : sprintf(__('There are no %s right now. Please check back soon.', '__FF_SLUG__'), $c['items'])) . '</p>';
    } else {
        $total = isset($data['total']) ? (int) $data['total'] : count($rows);
        echo '<p class="ff-count">' . esc_html(sprintf('%d %s', $total, $total === 1 ? $c['item'] : $c['items'])) . '</p>';
        echo '<div class="ff-list">';
        foreach ($rows as $row) {
            echo __FF_PREFIX___card((array) $row); // phpcs:ignore WordPress.Security.EscapeOutput -- escaped inside.
        }
        echo '</div>';
        $pages = isset($data['total']) ? (int) ceil($total / $limit) : 1;
        if ($paging_on && $pages > 1) {
            echo '<nav class="ff-pages" aria-label="' . esc_attr__('Pages', '__FF_SLUG__') . '">';
            if ($page > 1) {
                echo '<a href="' . esc_url(add_query_arg($q_ . 'page', $page - 1)) . '">' . esc_html__('← Previous', '__FF_SLUG__') . '</a>';
            }
            echo '<span>' . esc_html(sprintf(__('Page %1$d of %2$d', '__FF_SLUG__'), $page, $pages)) . '</span>';
            if ($page < $pages) {
                echo '<a href="' . esc_url(add_query_arg($q_ . 'page', $page + 1)) . '">' . esc_html__('Next →', '__FF_SLUG__') . '</a>';
            }
            echo '</nav>';
        }
    }
    echo '</div>';
    return ob_get_clean();
});

/* -------------------------------------------------------------------------
 * Sidebar widget
 * ---------------------------------------------------------------------- */

function __FF_PREFIX___widget_name() {
    $c = __FF_PREFIX___config();
    return sprintf(__('%1$s: latest %2$s', '__FF_SLUG__'), $c['app'], $c['items']);
}

class __FF_CLASS__ extends WP_Widget {
    public function __construct() {
        $c = __FF_PREFIX___config();
        parent::__construct('__FF_PREFIX___widget', __FF_PREFIX___widget_name(), array('description' => sprintf(__('The newest %1$s from %2$s.', '__FF_SLUG__'), $c['items'], $c['app'])));
    }

    public function widget($args, $instance) {
        $c = __FF_PREFIX___config();
        wp_enqueue_style('__FF_SLUG__');
        $title = apply_filters('widget_title', $instance['title'] ?? sprintf(__('Latest %s', '__FF_SLUG__'), $c['items']));
        $count = max(1, min(20, (int) ($instance['count'] ?? 5)));
        $all_url = $instance['all_url'] ?? '';
        $filters = array();
        parse_str((string) ($instance['filters'] ?? ''), $filters);
        $filters = array_intersect_key(array_map('strval', array_filter($filters, 'is_scalar')), array_flip(__FF_PREFIX___filters()));
        echo $args['before_widget']; // phpcs:ignore
        if ($title) {
            echo $args['before_title'] . esc_html($title) . $args['after_title']; // phpcs:ignore
        }
        $data = __FF_PREFIX___fetch(array_merge($filters, array('limit' => $count, 'page' => 1)));
        $rows = is_wp_error($data) ? array() : array_slice(__FF_PREFIX___rows($data), 0, $count);
        echo '<div class="ff-widget">';
        if (is_wp_error($data)) {
            echo __FF_PREFIX___notice($data); // phpcs:ignore
        } elseif (!$rows) {
            echo '<p class="ff-empty">' . esc_html(sprintf(__('No %s right now.', '__FF_SLUG__'), $c['items'])) . '</p>';
        } else {
            foreach ($rows as $row) {
                echo __FF_PREFIX___card((array) $row, true); // phpcs:ignore
            }
            if ($all_url) {
                $total = isset($data['total']) ? (int) $data['total'] : count($rows);
                echo '<p class="ff-all"><a href="' . esc_url($all_url) . '">' . esc_html(sprintf(__('See all %1$d %2$s →', '__FF_SLUG__'), $total, $c['items'])) . '</a></p>';
            }
        }
        echo '</div>';
        echo $args['after_widget']; // phpcs:ignore
    }

    public function form($instance) {
        $c = __FF_PREFIX___config();
        $f = array(
            'title' => array(__('Title', '__FF_SLUG__'), $instance['title'] ?? sprintf(__('Latest %s', '__FF_SLUG__'), $c['items']), 'text'),
            'count' => array(__('How many', '__FF_SLUG__'), $instance['count'] ?? 5, 'number'),
            'filters' => array(sprintf(__('Only these (optional, e.g. %s=…)', '__FF_SLUG__'), __FF_PREFIX___filters() ? __FF_PREFIX___filters()[0] : 'q'), $instance['filters'] ?? '', 'text'),
            'all_url' => array(__('Link to your full page (optional)', '__FF_SLUG__'), $instance['all_url'] ?? '', 'url'),
        );
        foreach ($f as $key => list($label, $value, $type)) {
            printf('<p><label for="%1$s">%2$s</label><input class="widefat" id="%1$s" name="%3$s" type="%4$s" value="%5$s"></p>',
                esc_attr($this->get_field_id($key)), esc_html($label), esc_attr($this->get_field_name($key)), esc_attr($type), esc_attr($value));
        }
    }

    public function update($new, $old) {
        return array(
            'title' => sanitize_text_field($new['title'] ?? ''),
            'count' => max(1, min(20, (int) ($new['count'] ?? 5))),
            'filters' => sanitize_text_field($new['filters'] ?? ''),
            'all_url' => esc_url_raw($new['all_url'] ?? ''),
        );
    }
}

add_action('widgets_init', function () {
    register_widget('__FF_CLASS__');
});
