#!/usr/bin/env bash
# No systemctl or PostgreSQL calls on the host: commands are explicit test doubles.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/registry" "$tmp/instance/app" "$tmp/bin"
MUSICBOT_INSTANCE_REGISTRY="$tmp/registry" bash "$root/setup_server.sh" \
  --instance audit-backup --path "$tmp/instance" --source "$root" --render-only "$tmp/render" >/dev/null
ctl="$tmp/render/musicbotctl-audit-backup"
bash -n "$ctl"
printf 'DATABASE_URL=postgresql+asyncpg://dummy:dummy@127.0.0.1:1/disposable_test\n' > "$tmp/instance/app/config.env"
cat > "$tmp/bin/sudo" <<'STUB'
#!/usr/bin/env bash
if [[ "${1:-}" == "-u" ]]; then shift 2; fi
exec "$@"
STUB
cat > "$tmp/bin/systemctl" <<'STUB'
#!/usr/bin/env bash
exit 3
STUB
cat > "$tmp/bin/pg_dump" <<'STUB'
#!/usr/bin/env bash
printf 'SELECT 1;\n'
exit "${MOCK_DUMP_EXIT:-0}"
STUB
cat > "$tmp/bin/psql" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
[[ " $* " == *" ON_ERROR_STOP=1 "* ]]
[[ " $* " == *" --single-transaction "* ]]
cat >/dev/null
exit "${MOCK_RESTORE_EXIT:-0}"
STUB
chmod +x "$tmp/bin/"*
export PATH="$tmp/bin:$PATH"
backups="$tmp/instance/var/backups"
if MOCK_DUMP_EXIT=7 bash "$ctl" backup; then
    echo "ERROR: failed dump reported success" >&2; exit 1
fi
[[ -z "$(find "$backups" -type f -print)" ]]
bash "$ctl" backup
file="$(find "$backups" -type f -name '*.sql.gz' -print -quit)"
[[ -n "$file" ]]
gzip -t "$file"
[[ "$(gzip -dc "$file")" == "SELECT 1;" ]]
bash "$ctl" restore "$file"
if MOCK_RESTORE_EXIT=8 bash "$ctl" restore "$file"; then
    echo "ERROR: failed restore reported success" >&2; exit 1
fi
printf 'Generated controller: failed dump cleanup, valid backup, restore exit propagation PASS (test doubles).\n'
