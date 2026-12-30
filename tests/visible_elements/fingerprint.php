<?php
/** Twelve hex digits that change with the code, not with its layout or comments. */
function code_fingerprint(string $code): string {
    $parts = [];
    foreach (token_get_all('<?php ' . $code) as $token) {
        // Whitespace inside a string literal belongs to that token and counts.
        if (!is_array($token)) $parts[] = $token;
        elseif (!in_array($token[0], [T_OPEN_TAG, T_WHITESPACE, T_COMMENT, T_DOC_COMMENT], true)) $parts[] = $token[1];
    }
    return substr(hash('sha256', implode("\0", $parts)), 0, 12);
}
