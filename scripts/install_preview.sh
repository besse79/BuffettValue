#!/usr/bin/env bash
set -euo pipefail
umask 077
root="$HOME/buffettvalue-preview"
src="$(cd "$(dirname "$0")/.." && pwd)"
sha="$(git -C "$src" rev-parse HEAD)"
runtime="$root/releases/$sha"
units="$HOME/.config/systemd/user"
mkdir -p "$root/backups" "$root/releases" "$units"
exec 9>"$root/install.lock"
flock -n 9
export XDG_RUNTIME_DIR="/run/user/$(id -u)"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$XDG_RUNTIME_DIR/bus"
systemctl --user show-environment >/dev/null
backup="$(mktemp -d "$root/backups/preview.XXXXXXXX")"
for unit in buffettvalue-preview-api.service buffettvalue-preview-web.service; do
 if [[ -f "$units/$unit" ]]; then cp -a "$units/$unit" "$backup/"; fi
 systemctl --user is-active "$unit" > "$backup/$unit.active" || true
 systemctl --user is-enabled "$unit" > "$backup/$unit.enabled" || true
done
(cd "$backup"; sha256sum ./* > SHA256SUMS; sha256sum -c SHA256SUMS)
rollback(){
 trap - ERR
 for unit in buffettvalue-preview-web.service buffettvalue-preview-api.service; do
  systemctl --user stop "$unit" || true
  systemctl --user disable "$unit" || true
  if [[ -f "$backup/$unit" ]]; then cp -a "$backup/$unit" "$units/$unit"; else rm -f "$units/$unit"; fi
 done
 systemctl --user daemon-reload
 for unit in buffettvalue-preview-api.service buffettvalue-preview-web.service; do
  if grep -qx enabled "$backup/$unit.enabled"; then systemctl --user enable "$unit"; fi
  if grep -qx active "$backup/$unit.active"; then systemctl --user start "$unit"; fi
 done
}
if [[ ! -f "$runtime/.ready" ]]; then
 mkdir -p "$runtime"
 git -C "$src" archive "$sha" | tar -x -C "$runtime"
 python3 -m venv "$runtime/.venv"
 "$runtime/.venv/bin/pip" install -r "$runtime/requirements-api.txt"
 (cd "$runtime"; .venv/bin/python -m unittest discover -s tests)
 (cd "$runtime/web"; npm install --no-audit --no-fund; npm run build)
 touch "$runtime/.ready"
fi
node="$(command -v node)"
trap 'rollback; exit 1' ERR
cat > "$units/buffettvalue-preview-api.service" <<EOF
[Unit]
Description=BuffettValue preview API
[Service]
WorkingDirectory=$runtime
ExecStart=$runtime/.venv/bin/python -m uvicorn buffettvalue.api:app --host 127.0.0.1 --port 8013
Restart=on-failure
NoNewPrivileges=true
[Install]
WantedBy=default.target
EOF
cat > "$units/buffettvalue-preview-web.service" <<EOF
[Unit]
Description=BuffettValue preview Next.js
After=buffettvalue-preview-api.service
[Service]
WorkingDirectory=$runtime/web
ExecStart=$node $runtime/web/node_modules/next/dist/bin/next start -H 127.0.0.1 -p 3013
Restart=on-failure
NoNewPrivileges=true
[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable buffettvalue-preview-api.service buffettvalue-preview-web.service
systemctl --user restart buffettvalue-preview-api.service buffettvalue-preview-web.service
sec_source="${BUFFETTVALUE_SEC_ENV_SOURCE:-$HOME/trading-factory-closure/paper-ledgers/config/buffettvalue-sec.env}"
if [[ -f "$sec_source" ]]; then
 "$src/scripts/install_sec_contact.sh" "$sec_source"
fi
curl --retry 15 --retry-connrefused --retry-delay 2 -fsS http://127.0.0.1:8013/health
curl --retry 15 --retry-connrefused --retry-delay 2 -fsS http://127.0.0.1:3013/ > "$backup/web.html"
grep -q BuffettValue "$backup/web.html"
curl -fsS -H 'Content-Type: application/json' --data @"$runtime/examples/dcf-example.json" http://127.0.0.1:3013/api/dcf | "$runtime/.venv/bin/python" -c 'import json,sys; assert json.load(sys.stdin)["paper_eligible"] is False'
trap - ERR
echo "BUFFETTVALUE_PREVIEW_PASS $sha"
