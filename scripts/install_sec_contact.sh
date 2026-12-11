#!/usr/bin/env bash
set -euo pipefail
umask 077

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source_file="${1:-${BUFFETTVALUE_SEC_ENV_SOURCE:-$HOME/trading-factory-closure/paper-ledgers/config/buffettvalue-sec.env}}"
preview_root="${BUFFETTVALUE_PREVIEW_ROOT:-$HOME/buffettvalue-preview}"
config_dir="$HOME/.config/buffettvalue"
unit_dropin_dir="$HOME/.config/systemd/user/buffettvalue-preview-api.service.d"
target_env="$config_dir/sec.env"
target_dropin="$unit_dropin_dir/10-sec-contact.conf"
systemctl_bin="${SYSTEMCTL_BIN:-systemctl}"

fail() { printf 'SEC contact setup failed: %s\n' "$1" >&2; exit 1; }
[[ -f "$source_file" && -r "$source_file" ]] || fail "approved SEC environment source is absent or unreadable"

# Validate the exact founder-approved identity without printing or sourcing the file.
python3 - "$source_file" <<'PY' || exit 1
import sys
import re
path = sys.argv[1]
values = []
with open(path, encoding="utf-8") as source:
    for raw in source:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == "SEC_USER_AGENT":
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            values.append(value)
email_re = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
valid = len(values) == 1 and len(values[0]) >= 12 and len(email_re.findall(values[0])) == 1
if valid:
    value = values[0].lower()
    valid = not any(token in value for token in ("replace_with", "example.com", "example.org", "example.net", ".invalid", ".local"))
if not valid:
    print("SEC contact setup failed: source must contain one non-placeholder SEC User-Agent with a contact address", file=sys.stderr)
    raise SystemExit(1)
PY

mkdir -p "$preview_root/backups" "$config_dir" "$unit_dropin_dir"
backup="$(mktemp -d "$preview_root/backups/sec-contact.XXXXXXXX")"
chmod 700 "$backup"
had_env=0
had_dropin=0
changed=0
if [[ -e "$target_env" || -L "$target_env" ]]; then
    had_env=1
    cp -a "$target_env" "$backup/sec.env"
fi
if [[ -e "$target_dropin" || -L "$target_dropin" ]]; then
    had_dropin=1
    cp -a "$target_dropin" "$backup/10-sec-contact.conf"
fi
printf 'had_env=%s\nhad_dropin=%s\n' "$had_env" "$had_dropin" > "$backup/state"
chmod 600 "$backup/state"
(
    cd "$backup"
    for file in sec.env 10-sec-contact.conf; do
        [[ ! -f "$file" ]] || sha256sum "$file"
    done > SHA256SUMS
)
chmod 600 "$backup/SHA256SUMS"

rollback() {
    status=$?
    trap - EXIT
    if (( status != 0 && changed )); then
        if (( had_env )); then cp -a "$backup/sec.env" "$target_env"; else rm -f "$target_env"; fi
        if (( had_dropin )); then cp -a "$backup/10-sec-contact.conf" "$target_dropin"; else rm -f "$target_dropin"; fi
        "$systemctl_bin" --user daemon-reload >/dev/null 2>&1 || true
        "$systemctl_bin" --user restart buffettvalue-preview-api.service >/dev/null 2>&1 || true
    fi
    exit "$status"
}
trap rollback EXIT

if [[ -e "$target_env" || -L "$target_env" ]]; then
    cmp -s "$source_file" "$target_env" || fail "an existing SEC environment differs; it was preserved for review"
else
    install -m 0600 "$source_file" "$target_env"
    changed=1
fi

dropin_source="$script_dir/../deploy/systemd/buffettvalue-preview-api.service.d/10-sec-contact.conf"
[[ -f "$dropin_source" ]] || fail "SEC systemd drop-in is missing from this release"
if [[ -e "$target_dropin" || -L "$target_dropin" ]]; then
    cmp -s "$dropin_source" "$target_dropin" || fail "an existing SEC systemd drop-in differs; it was preserved for review"
else
    install -m 0644 "$dropin_source" "$target_dropin"
    changed=1
fi

"$systemctl_bin" --user daemon-reload
"$systemctl_bin" --user restart buffettvalue-preview-api.service
effective="$("$systemctl_bin" --user show buffettvalue-preview-api.service -p EnvironmentFiles)"
[[ "$effective" == *"$target_env"* ]] || fail "systemd does not report the approved environment file on the API unit"
"$systemctl_bin" --user is-active --quiet buffettvalue-preview-api.service || fail "BuffettValue API did not return to active state"

trap - EXIT
printf 'SEC contact configured for BuffettValue API; backup=%s\n' "$backup"
