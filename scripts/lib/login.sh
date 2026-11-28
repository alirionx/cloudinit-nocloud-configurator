# Shared by the test scripts (POSIX sh): log in to the app (FR-017, DEP-012).
#
#   . scripts/lib/login.sh
#   cookie="$(api_login "$URL" admin "$PASSWORD")"   # "cnc_session=..." or empty on failure
#   curl -H "Cookie: $cookie" "$URL/api/configurations"
#
# The cookie is passed as a header instead of a cookie jar: curl does not send Secure
# cookies over plain HTTP to 127.0.0.1 (port-forward, local container).

# json_string <text>: <text> as a JSON string literal.
json_string() {
  printf '"%s"' "$(printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g')"
}

# api_login <base-url> <username> <password>: prints the session cookie.
api_login() {
  curl -sf -D - -o /dev/null -X POST "$1/api/auth/login" -H 'content-type: application/json' \
    -d "{\"username\":$(json_string "$2"),\"password\":$(json_string "$3")}" \
    | tr -d '\r' | sed -n 's/^[Ss]et-[Cc]ookie: *\(cnc_session=[^;]*\).*/\1/p'
}
