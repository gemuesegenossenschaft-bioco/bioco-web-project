<?php
/**
 * Plugin Name: bioco Dokumentation
 * Description: Interne Dokumentation unter /dokumentation/. Jedes angemeldete Konto liest und bearbeitet sie, ohne Anmeldung ist nichts sichtbar.
 * Author: bioco
 *
 * Decisions and limits: wordpress/adr/0011-internal-documentation.md
 */

if (!defined('ABSPATH')) exit;

const BIOCO_DOCS_TYPE = 'bioco_doc';

require_once __DIR__ . '/includes/content.php';
require_once __DIR__ . '/includes/access.php';
require_once __DIR__ . '/includes/lock.php';
require_once __DIR__ . '/includes/history.php';
require_once __DIR__ . '/includes/editor.php';
require_once __DIR__ . '/includes/site.php';
require_once __DIR__ . '/includes/git-versions.php';
require_once __DIR__ . '/includes/import.php';
require_once __DIR__ . '/includes/import-screen.php';
require_once __DIR__ . '/includes/storage.php';
require_once __DIR__ . '/includes/limits.php';
require_once __DIR__ . '/includes/files.php';
require_once __DIR__ . '/includes/upload.php';
