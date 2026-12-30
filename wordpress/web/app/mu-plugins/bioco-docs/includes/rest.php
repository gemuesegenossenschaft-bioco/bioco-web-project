<?php
/**
 * REST answers without rendered text. WordPress would run the_content on it, and with
 * that every block, shortcode, embed and page builder. The editor uses the raw text.
 */

if (!defined('ABSPATH')) exit;

trait Bioco_Docs_Raw_Content {
    public function get_fields_for_response($request) {
        $fields = [];
        foreach (parent::get_fields_for_response($request) as $field) {
            if ($field === 'content') array_push($fields, 'content.raw', 'content.protected', 'content.block_version');
            elseif ($field !== 'content.rendered') $fields[] = $field;
        }
        return $fields;
    }
}

class Bioco_Docs_REST_Pages extends WP_REST_Posts_Controller {
    use Bioco_Docs_Raw_Content;
}

/** Also answers for autosaves. */
class Bioco_Docs_REST_Versions extends WP_REST_Revisions_Controller {
    use Bioco_Docs_Raw_Content;
}
