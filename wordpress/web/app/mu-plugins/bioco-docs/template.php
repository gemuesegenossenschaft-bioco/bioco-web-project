<?php
/**
 * Reading view, complete HTML document. Included by bioco_docs_render() with
 * $page, $pages, $results, $title, $search, $missing, $content and $headings.
 */

if (!defined('ABSPATH')) exit;

$sections = bioco_docs_by_section($pages);
?>
<!DOCTYPE html>
<html lang="de-CH">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow, noarchive">
<title><?php echo esc_html($title === 'Dokumentation' ? 'Dokumentation bioco' : $title . ' – Dokumentation bioco'); ?></title>
<style><?php readfile(__DIR__ . '/assets/docs.css'); ?></style>
</head>
<body>
<a class="skip" href="#seitenanfang">Zum Inhalt</a>
<header>
    <a class="home" href="<?php echo esc_url(bioco_docs_url()); ?>">bioco Dokumentation</a>
    <a class="to-nav" href="#seiten">Alle Seiten</a>
    <form action="<?php echo esc_url(bioco_docs_url()); ?>" role="search">
        <label for="suche">Suche</label>
        <input id="suche" type="search" name="suche" value="<?php echo esc_attr($search); ?>">
        <button>Suchen</button>
    </form>
    <a href="<?php echo esc_url(admin_url('post-new.php?post_type=' . BIOCO_DOCS_TYPE)); ?>">Neue Seite</a>
    <a href="<?php echo esc_url(wp_logout_url(bioco_docs_url())); ?>">Abmelden</a>
</header>
<div class="layout">
<main id="seitenanfang">
    <h1><?php echo esc_html($title); ?></h1>
<?php if ($page) : ?>
    <?php $archived = bioco_docs_archived($page); $version = bioco_docs_latest_version($page->ID); ?>
    <p class="meta">
        <?php echo esc_html(bioco_docs_section($page)); ?>
        <?php if ($version) : ?> · Geändert am <?php echo esc_html(get_the_modified_date('d.m.Y, H:i', $page)); ?> von <?php echo esc_html(bioco_docs_version_author($version)); ?><?php endif; ?>
    </p>
    <p class="actions">
        <a class="edit" href="<?php echo esc_url(get_edit_post_link($page->ID, 'raw')); ?>">Bearbeiten</a>
        <?php if ($version) : ?><a href="<?php echo esc_url(admin_url('revision.php?revision=' . $version->ID)); ?>">Versionen</a><?php endif; ?>
    </p>
    <?php if ($page->post_status !== 'private') : ?><p class="notice">Entwurf. Diese Seite steht noch nicht in der Navigation.</p><?php endif; ?>
    <?php if ($archived !== '') : ?><p class="notice">Archiviert am <?php echo esc_html(bioco_docs_format_date($archived)); ?>. Der Inhalt kann veraltet sein.<?php if ($successor = bioco_docs_successor($page)) : ?> <?php echo bioco_docs_archived($successor) === '' ? 'Aktuell ist' : 'Die Nachfolgeseite ist ebenfalls archiviert'; ?>: <a href="<?php echo esc_url(bioco_docs_page_url($successor)); ?>"><?php echo esc_html(bioco_docs_title($successor)); ?></a>.<?php endif; ?></p><?php endif; ?>
    <?php if (count($headings) > 1) : ?>
    <nav class="toc" aria-label="Auf dieser Seite"><strong>Auf dieser Seite</strong><ul>
        <?php foreach ($headings as $anchor => $heading) : ?><li><a href="#<?php echo esc_attr($anchor); ?>"><?php echo esc_html($heading); ?></a></li><?php endforeach; ?>
    </ul></nav>
    <?php endif; ?>
    <article><?php echo $content; // Sanitised on save for accounts without unfiltered_html. ?></article>
<?php elseif ($missing) : ?>
    <p>Diese Seite gibt es nicht oder sie liegt im <a href="<?php echo esc_url(admin_url('edit.php?post_status=trash&post_type=' . BIOCO_DOCS_TYPE)); ?>">Papierkorb</a>.</p>
<?php elseif ($search !== '') : ?>
    <p><?php echo esc_html(sprintf($results ? 'Treffer für «%s»: %d' : 'Keine Treffer für «%s».', $search, count($results))); ?></p>
    <ul class="results">
        <?php foreach ($results as $result) : ?>
        <li><a href="<?php echo esc_url(bioco_docs_page_url($result)); ?>"><?php echo esc_html(bioco_docs_title($result)); ?></a> <small><?php echo esc_html(bioco_docs_section($result)); ?></small></li>
        <?php endforeach; ?>
    </ul>
<?php elseif (!$pages) : ?>
    <p>Noch keine Seiten vorhanden.</p>
<?php else : ?>
    <?php foreach ($sections as $name => $entries) : ?>
    <h2><?php echo esc_html($name); ?></h2>
    <ul>
        <?php foreach ($entries as $entry) : ?><li><a href="<?php echo esc_url(bioco_docs_page_url($entry)); ?>"><?php echo esc_html(bioco_docs_title($entry)); ?></a></li><?php endforeach; ?>
    </ul>
    <?php endforeach; ?>
<?php endif; ?>
</main>
<nav id="seiten" aria-label="Dokumentation">
    <?php foreach ($sections as $name => $entries) : ?>
    <?php $current = $page && bioco_docs_section($page) === (string) $name; ?>
    <details<?php echo $name !== 'Archiv' || $current ? ' open' : ''; ?>>
        <summary><?php echo esc_html($name); ?></summary>
        <ul>
            <?php foreach ($entries as $entry) : ?>
            <li><a href="<?php echo esc_url(bioco_docs_page_url($entry)); ?>"<?php echo $page && $page->ID === $entry->ID ? ' aria-current="page"' : ''; ?>><?php echo esc_html(bioco_docs_title($entry)); ?></a></li>
            <?php endforeach; ?>
        </ul>
    </details>
    <?php endforeach; ?>
</nav>
</div>
</body>
</html>
