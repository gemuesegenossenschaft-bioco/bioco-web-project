#!/usr/bin/env bash
# Internal WordPress-release step; never use as a separate deployment entry point.
set -euo pipefail
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ssh_bin="${BIOCO_RELEASE_SSH_BIN:-ssh}"
curl_bin="${BIOCO_RELEASE_CURL_BIN:-curl}"
wp_root="${BIOCO_WP_CONTENT%/wp-content}"
site_url="${BIOCO_RELEASE_URL:-https://staging.bioco.ch}"
if [[ ! "${BIOCO_WP_HOST}" =~ ^[A-Za-z0-9._-]+$ || ! "${BIOCO_WP_USER}" =~ ^[A-Za-z0-9._-]+$ \
  || ! "${wp_root}" =~ ^/[A-Za-z0-9._/-]+$ || ! "${BIOCO_WP_SSH_PORT:-22}" =~ ^[0-9]{1,5}$ \
  || ! "${site_url}" =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?/?$ ]]; then
  echo 'ERROR: unsafe web OPcache target.' >&2; exit 2
fi
ssh_args=(-p "${BIOCO_WP_SSH_PORT:-22}" -o BatchMode=yes -o ConnectTimeout=10 "${BIOCO_WP_USER}@${BIOCO_WP_HOST}")
# Remote errors would name the probe; ssh still reports its own connection errors.
remote() { "${ssh_bin}" "${ssh_args[@]}" "set -eu; exec 2>/dev/null; $1"; }
cleanup() {
  remote "rm -f -- '${probe_path}'; test ! -e '${probe_path}'" && return
  echo 'ERROR: could not confirm that the web OPcache probe was removed.' >&2
  return 1
}
# Names the kind of answer, never its content: it can contain private data.
# Only the title and the headers chosen below are quoted, see describe_origin.
classify='$body = stream_get_contents(STDIN); $v = json_decode($body, true);
if (trim($body) === "") echo "empty";
elseif (json_last_error() !== JSON_ERROR_NONE) echo str_starts_with(ltrim($body), "<") ? "html" : "not-json";
elseif (!is_array($v) || ($v["ok"] ?? false) !== true) echo "ok-missing";
elseif (!is_int($v["invalidated"] ?? null)) echo "invalidated-missing";
else echo "web-opcache invalidated=", $v["invalidated"], " security-hook=", (int) ($v["security_hook"] ?? false);'

# Says who sent an unusable answer (#372). The release log is public and the answer is not
# trusted. Long hex strings cover the token and the probe name; GitHub commands are
# disarmed last, so that no earlier replacement can form one.
describe_origin='function clean($s) {
  if (!preg_match("//u", $s)) $s = preg_replace("/[\x80-\xff]+/", "?", $s);
  $s = trim(preg_replace(["/[\s\p{Z}]+/u", "/\p{C}+/u"], [" ", ""], $s));
  $s = preg_replace(["/\S*bioco-opcache-\S*/i", "/[0-9a-f]{16,}/i"], "***", $s);
  $s = preg_replace(["/::+/", "/#+\[/", "/\"/"], [":", "[", "\x27"], $s);
  return preg_match("/^.{100}(?=.)/u", $s, $m) ? $m[0] . "..." : $s;
}
$found = [];
foreach (preg_split("/[\r\n]+/", file_get_contents($argv[2])) as $line) {
  // An interim answer comes first; only the last one counts.
  if (str_starts_with($line, "HTTP/")) $found = [];
  elseif (preg_match("/^(server|content-type|x-litespeed-[a-z-]{1,30}):(.*)/i", $line, $m)) $found[strtolower($m[1])] ??= clean($m[2]);
}
if ($argv[1] === "html") {
  $title = preg_match("/<title(?:\s[^>]*)?>(.*?)<\/title/is", stream_get_contents(STDIN), $m)
    ? clean(html_entity_decode($m[1], ENT_QUOTES | ENT_HTML5, "UTF-8")) : "";
  echo " title=", $title === "" ? "none" : "\"$title\"";
}
$main = array_intersect_key(array_replace(["server" => null, "content-type" => null], $found), $found);
foreach (array_slice($main, 0, 8) as $name => $value) echo " $name=\"$value\"";'

# A killed run cannot clean up. After a lost lease this command can still run late on the
# server, so it spares every probe whose token (5 minutes) can still be valid.
hex32="$(printf '[0-9a-f]%.0s' {1..32})"
remote "find '${wp_root}/wp-content/' -maxdepth 1 -type f -name 'bioco-opcache-${hex32}.php' -mmin +5 -delete" \
  || { echo 'ERROR: could not remove abandoned web OPcache probes.' >&2; exit 1; }

newline=$'\n'
max_attempts=2
headers=''
for ((attempt = 1; ; attempt++)); do
  nonce="$(php -r 'echo bin2hex(random_bytes(16));')"
  token="$(php -r 'echo bin2hex(random_bytes(32));')"
  expires="$(php -r 'echo time()+300;')"
  probe_path="${wp_root}/wp-content/bioco-opcache-${nonce}.php"
  # Install the trap before upload, including interrupted/partially written files.
  trap 'trap "" HUP INT TERM; rm -f -- "${headers}" || :; cleanup' EXIT
  trap 'exit 1' HUP INT TERM
  headers="$(mktemp)"
  {
    printf '<?php $biocoOpcacheToken = '\''%s'\''; $biocoOpcacheExpires = %s;\n' "${token}" "${expires}"
    sed '1d' "${script_dir}/web-opcache-probe.php"
  } | remote "umask 077; cat > '${probe_path}'" \
    || { echo 'ERROR: web OPcache probe upload failed.' >&2; exit 1; }
  curl_exit=0
  # The token goes through stdin: arguments are visible in the process list.
  # Bash itself would report a null byte in the answer, hence the outer redirection.
  { response="$("${curl_bin}" -s --max-time 30 --request POST -w '\n%{http_code}' -D "${headers}" --config - \
    "${site_url%/}/wp-content/bioco-opcache-${nonce}.php" \
    <<< "header = \"X-Bioco-Opcache-Token: ${token}\"")"; } 2>/dev/null \
    || curl_exit="$?"
  http_status="${response##*"${newline}"}"
  [[ "${http_status}" =~ ^[1-5][0-9]{2}$ ]] || http_status=none
  case "${curl_exit}" in
    0) kind="$(printf '%s' "${response%"${newline}"*}" | php -r "${classify}")" ;;
    28) kind=timeout ;;
    *) kind="transport-error curl-exit=${curl_exit}" ;;
  esac
  # The title is near the top; a bounded part keeps a huge answer from slowing the release.
  origin=''
  if [[ "${kind}" != 'web-opcache '* || "${http_status}" != 200 ]]; then
    origin="$(php -r "${describe_origin}" -- "${kind}" "${headers}" 2>/dev/null <<< "${response:0:65536}")" || origin=''
  fi
  rm -f -- "${headers}"
  if [[ "${kind}" == 'web-opcache '* ]]; then
    if [[ "${http_status}" == 200 ]]; then
      echo "${kind}"
      cleanup
      break
    fi
    kind=probe-json
  fi
  failure="web OPcache probe failed attempt=${attempt}/${max_attempts} http-status=${http_status} response=${kind}${origin}"
  # Only faults that can pass on their own are retried: connection loss, timeout,
  # server errors and an unusable 200. A refusal, redirect or TLS error is final.
  retry=0
  if [[ "${http_status}" =~ ^(none|1..|200|5..)$ ]]; then
    case "${curl_exit}" in 0 | 6 | 7 | 18 | 28 | 52 | 55 | 56 | 92) retry=1 ;; esac
  fi
  if ((retry == 0 || attempt == max_attempts)); then
    echo "ERROR: ${failure}" >&2
    exit 1
  fi
  echo "WARNING: ${failure}; retrying with a new probe." >&2
  # A probe that cannot be removed ends the step; no second one is installed.
  cleanup
  sleep 10
done
trap - EXIT
status="$("${curl_bin}" -sS --max-time 30 -o /dev/null -w '%{http_code}' "${site_url%/}/wp-json/wp/v2/users")"
if [[ "${status}" != 401 ]]; then
  echo "ERROR: anonymous users endpoint returned ${status}, expected 401." >&2
  exit 1
fi
echo 'web-security anonymous-users=401'
