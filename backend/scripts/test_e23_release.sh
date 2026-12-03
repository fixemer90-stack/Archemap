#!/usr/bin/env bash
# Exercise E23's opt-in route, outbox migration, and report queue cases on disposable services.
set -euo pipefail
cd -- "$(dirname -- "$0")/.."
python=${E23_TEST_PYTHON:-.venv/bin/python}
pg=$(pg_config --bindir)
scratch=$(mktemp -d "${TMPDIR:?Use a private temporary directory}/e23-release.XXXXXX")
cleanup() {
    redis-cli -s "$scratch/redis.sock" shutdown nosave >/dev/null 2>&1 || true
    "$pg/pg_ctl" -D "$scratch/pg" -m immediate -w stop >/dev/null 2>&1 || true
    if [[ "$scratch" == "${TMPDIR}/e23-release."* ]]; then rm -rf -- "$scratch"; fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

"$pg/initdb" -D "$scratch/pg" -U e23_ci -A trust --encoding=UTF8 --locale=C.UTF-8 --no-sync >"$scratch/init.log"
"$pg/pg_ctl" -D "$scratch/pg" -l "$scratch/pg.log" -o "-F -c listen_addresses='' -k $scratch -c lock_timeout=5000" -w start
redis-server --port 0 --unixsocket "$scratch/redis.sock" --unixsocketperm 700 --save '' --appendonly no --daemonize yes --dir "$scratch"
for attempt in {1..25}; do
    if redis-cli -s "$scratch/redis.sock" ping >/dev/null 2>&1; then break; fi
    sleep 0.2
done
redis-cli -s "$scratch/redis.sock" ping
"$pg/createdb" -h "$scratch" -U e23_ci e23_tests
"$pg/createdb" -h "$scratch" -U e23_ci e23_migration
"$pg/createdb" -h "$scratch" -U e23_ci e23_retention_source
"$pg/createdb" -h "$scratch" -U e23_ci e23_retention_restore
"$pg/createdb" -h "$scratch" -U e23_ci e23_retention_tests
"$pg/createdb" -h "$scratch" -U e23_ci e23_s09_tests
"$pg/createdb" -h "$scratch" -U e23_ci e23_s05_tests
export E23_S09_DISPOSABLE_DATABASE_URL="postgresql+asyncpg://e23_ci@/e23_s09_tests?host=$scratch"
export TEST_DATABASE_URL="postgresql+asyncpg://e23_ci@/e23_tests?host=$scratch" DATABASE_URL="postgresql+asyncpg://e23_ci@/e23_tests?host=$scratch"
export BUSINESS_EVENT_MIGRATION_DATABASE_URL="postgresql+asyncpg://e23_ci@/e23_migration?host=$scratch"
export REDIS_URL="unix://$scratch/redis.sock?db=0" CELERY_BROKER_URL="redis+socket://$scratch/redis.sock?virtual_host=1" CELERY_RESULT_BACKEND="redis+socket://$scratch/redis.sock?virtual_host=2"
export E23_DISPOSABLE_TEST_DATABASES=1 LLM_ENABLED=false LLM_PROVIDER=mock CAREER_LLM_PROVIDER=mock CHILD_LLM_PROVIDER=mock
export E23_RESTORE_TEST_SOCKET="$scratch"
export TEST_E23_RETENTION_DATABASE_URL="postgresql+asyncpg://e23_ci@/e23_retention_tests?host=$scratch"
export BUSINESS_ALERTS_ENABLED=false YANDEX_METRICA_EXPORT_ENABLED=false
run_collector() (
    export E23_S05_DISPOSABLE=1
    export DATABASE_URL="postgresql+asyncpg://e23_ci@/e23_s05_tests?host=$scratch"
    "$python" -m alembic upgrade head
    "$python" -m pytest -q --tb=short --basetemp "$scratch/collector-pytest" \
        tests/integration/test_e23_s05_collector_runtime.py "$@"
)
if [[ "${E23_S05_ONLY:-0}" == 1 ]]; then
    run_collector "$@"
    exit
fi
DATABASE_URL="$TEST_E23_RETENTION_DATABASE_URL" "$python" -m alembic upgrade e23ret001 >"$scratch/retention-alembic.log" 2>&1 || {
    cat "$scratch/retention-alembic.log" >&2
    exit 1
}
DATABASE_URL="$E23_S09_DISPOSABLE_DATABASE_URL" "$python" -m alembic upgrade e23ret001 >"$scratch/s09-alembic.log" 2>&1 || {
    cat "$scratch/s09-alembic.log" >&2
    exit 1
}
"$python" -m pytest -q --tb=short --basetemp "$scratch/pytest" \
    tests/unit/test_business_cohorts.py tests/unit/test_business_event_schema.py \
    tests/unit/test_e23_overview_route.py tests/unit/test_e23_s05_collector.py tests/unit/test_landing_document_counter.py \
    tests/unit/test_e23_privacy_operator.py tests/integration/test_e23_privacy_restore.py \
    tests/integration/test_e23_retention_postgresql.py \
    tests/integration/test_e23_overview_postgresql.py tests/integration/test_business_event_outbox.py \
    tests/integration/test_e23_funnel_acquisition_redis.py \
    tests/integration/test_e23_self_d7_commit.py \
    tests/integration/test_billing_business_events.py tests/integration/test_business_usage_evidence.py \
    tests/integration/test_career_report_requested.py tests/integration/test_child_business_events.py "$@"
if [[ "$#" == 0 ]]; then run_collector; fi
