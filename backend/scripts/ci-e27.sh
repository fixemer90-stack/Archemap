#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
export PATH="$(pg_config --bindir):$PATH"
work=$(mktemp -d "${TMPDIR:-/tmp}/e27-XXXXXXXX")
cleanup() {
    if [[ -n ${redis_pid:-} ]]; then
        kill "$redis_pid" 2>/dev/null || true
        wait "$redis_pid" || true
    fi
    if [[ -f $work/db/postmaster.pid ]]; then
        pg_ctl -D "$work/db" -m fast -w stop || return 1
    fi
    rm -rf -- "$work"
}
trap cleanup EXIT
trap 'exit 1' INT TERM
export PGHOST="$work" PGUSER=e27 PGPORT=5432
unset PGSERVICE PGHOSTADDR PGOPTIONS E27_MIGRATION_REHEARSAL PYTEST_ADDOPTS
initdb -D "$work/db" -U e27 -A trust --no-sync --encoding=UTF8 --locale=C >/dev/null
pg_ctl -D "$work/db" -l "$work/postgres.log" -o "-F -h '' -k '$work' -p $PGPORT" -w start
redis-server --port 0 --unixsocket "$work/redis.sock" --unixsocketperm 700 \
    --dir "$work" --save '' --appendonly no >"$work/redis.log" 2>&1 &
redis_pid=$!
for _ in {1..100}; do
    [[ -S $work/redis.sock ]] && break
    sleep 0.1
done
[[ $(redis-cli -s "$work/redis.sock" ping) == PONG ]]
export REDIS_URL="unix://$work/redis.sock" CELERY_BROKER_URL="redis+socket://$work/redis.sock?virtual_host=2"
export CELERY_RESULT_BACKEND='cache+memory://' ENVIRONMENT=test AUTO_VERIFY_EMAIL=true
export BUSINESS_MONITORING_ENABLED=false LLM_ENABLED=true LLM_PROVIDER=mock LLM_API_KEY=''
TAROT_CONTEXT_HMAC_KEY=$(openssl rand -hex 32)
export TAROT_CONTEXT_HMAC_KEY

select_db() {
    export DATABASE_URL="postgresql+asyncpg://e27@/$1?host=$work"
    export E27_STORAGE_TEST_URL="$DATABASE_URL" TEST_DATABASE_URL="$DATABASE_URL"
}
run_tests() {
    python -m pytest --noconftest -q -ra --tb=short --junitxml="$work/results.xml" "$@"
    python - "$work/results.xml" <<'PY'
import sys
import xml.etree.ElementTree as ET

cases = ET.parse(sys.argv[1]).findall('.//testcase')
if not cases or any(case.find('skipped') is not None for case in cases):
    sys.exit('E27 requires a nonempty suite with zero skips')
PY
}

createdb e27_main
select_db e27_main
# Pin the historical roundtrip; later revisions own separate rehearsals.
python -m alembic upgrade e27s080001
createdb e27_restore
pg_dump -Fc e27_main | pg_restore --exit-on-error -d e27_restore
select_db e27_restore
E27_MIGRATION_REHEARSAL=1 run_tests tests/integration/test_tarot_migration.py
select_db e27_main
python -m alembic upgrade head
run_tests tests/integration --ignore=tests/integration/test_tarot_migration.py -o python_files=test_tarot_*.py
