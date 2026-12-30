<?php
/** What recorder.php and call_sites.php read from PHP source without running it. */

/** Tokens as [type or null, text, line], without whitespace and comments. */
function code_tokens(string $code): array {
    $tokens = [];
    $line = 1;
    foreach (token_get_all($code) as $token) {
        if (is_array($token)) $line = $token[2];
        else $token = [null, $token, $line];
        if (!in_array($token[0], [T_WHITESPACE, T_COMMENT, T_DOC_COMMENT], true)) $tokens[] = $token;
    }
    return $tokens;
}

/** Index of the bracket that closes the one at $open. */
function closing(array $tokens, int $open): int {
    $depth = 0;
    for ($i = $open; isset($tokens[$i]); $i++) {
        if (in_array($tokens[$i][1], ['(', '[', '{', '${', '#['], true)) $depth++;
        elseif (in_array($tokens[$i][1], [')', ']', '}'], true) && --$depth === 0) return $i;
    }
    return count($tokens) - 1;
}

/** Index of the endif, endforeach etc. if `if (...):` or a relative starts at $start, otherwise null. */
function alternative_end(array $tokens, int $start): ?int {
    $ends = [T_IF => T_ENDIF, T_WHILE => T_ENDWHILE, T_FOR => T_ENDFOR, T_FOREACH => T_ENDFOREACH,
        T_SWITCH => T_ENDSWITCH, T_DECLARE => T_ENDDECLARE];
    $end = $ends[$tokens[$start][0] ?? 0] ?? null;
    if ($end === null || ($tokens[$start + 1][1] ?? '') !== '(') return null;
    $i = closing($tokens, $start + 1) + 1;
    if (($tokens[$i][1] ?? '') !== ':') return null;
    while (isset($tokens[$i]) && $tokens[$i][0] !== $end) $i = (alternative_end($tokens, $i) ?? $i) + 1;
    return $i;
}

/** Index of the semicolon or closing brace that ends the statement at $start. */
function statement_end(array $tokens, int $start): int {
    for ($i = $start; isset($tokens[$i]) && $tokens[$i][1] !== ';'; $i++) {
        if ($tokens[$i][1] === '{') return closing($tokens, $i);
        $i = alternative_end($tokens, $i) ?? $i;
        if (in_array($tokens[$i][1], ['(', '[', '#['], true)) $i = closing($tokens, $i);
    }
    return $i;
}

function source(array $tokens): string {
    return implode(' ', array_column($tokens, 1));
}

/** Twelve hex digits that change with the code, not with its layout or comments. */
function code_fingerprint(string $code): string {
    // Whitespace inside a string literal belongs to that token and counts.
    return substr(hash('sha256', implode("\0", array_column(array_slice(code_tokens('<?php ' . $code), 1), 1))), 0, 12);
}

/**
 * Does the file only declare functions, classes and constants? Then loading it
 * shows nothing. Everything that is not on this short list counts as code.
 */
function only_declares(string $code): bool {
    $tokens = code_tokens($code);
    for ($i = 0; isset($tokens[$i]); $i = $end + 1) {
        $end = $i;
        [$type, $text] = $tokens[$i];
        if (in_array($type, [T_OPEN_TAG, T_CLOSE_TAG, T_ABSTRACT, T_FINAL, T_READONLY], true) || $text === ';') continue;
        if ($type === T_INLINE_HTML && trim($text) === '') continue;
        if ($type === T_ATTRIBUTE) { $end = closing($tokens, $i); continue; }
        $end = statement_end($tokens, $i);
        $statement = array_slice($tokens, $i, $end - $i + 1);
        $types = array_column($statement, 0);
        $named = ($types[1] ?? null) === T_STRING || ($type === T_FUNCTION && ($types[2] ?? null) === T_STRING && $statement[1][1] === '&');
        if ($named && in_array($type, [T_FUNCTION, T_CLASS, T_INTERFACE, T_TRAIT, T_ENUM], true)) continue;
        // `new` runs a constructor, a closing tag ends the statement early.
        if (in_array($type, [T_NAMESPACE, T_USE, T_CONST, T_DECLARE], true) && end($statement)[1] === ';'
            && !array_intersect($types, [T_NEW, T_CLOSE_TAG])) continue;
        $literal = '(?:\'[^\']*\'|"[^"$]*"|[\d.]+|true|false)';
        $stop = '(?:exit|die|return)(?: \( \))? ;';
        if (preg_match("/^(?:define \( $literal , $literal \) ;|if \( ! defined \( 'ABSPATH' \) \) (?:$stop|\{ $stop \})|defined \( 'ABSPATH' \) (?:\|\||or) (?:exit|die)(?: \( \))? ;)$/i", source($statement))) continue;
        return false;
    }
    return true;
}
