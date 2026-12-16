-- Run with psql -X -q. Check for INVESTIGATE separately from psql errors.
\set ON_ERROR_STOP on
BEGIN READ ONLY;
SET LOCAL statement_timeout = '10s';
-- One snapshot. Include all pending work even if it predates the 24-hour sample.
WITH sample AS (
    SELECT r.kind, a.state, a.no, a.created_at, a.dispatch_at, a.finished_at,
           a.lease_until, a.error_code,
           (a.usage->>'http_attempts')::bigint AS calls,
           (a.usage->>'total_tokens')::bigint AS tokens
    FROM tarot_attempts a JOIN tarot_readings r ON r.id = a.reading_id
    WHERE a.created_at >= now() - interval '24 hours'
       OR a.finished_at >= now() - interval '24 hours'
       OR a.state IN ('queued', 'running')
), metrics AS (
    SELECT kind, state, count(*) AS attempts,
           count(*) FILTER (WHERE no = 1 AND created_at >= now() - interval '24 hours') AS accepted_24h,
           count(*) FILTER (WHERE dispatch_at IS NOT NULL) AS marked,
           sum(calls) AS http_attempts, sum(tokens) AS known_tokens,
           count(*) FILTER (WHERE calls > 1) AS duplicate_sends,
           count(*) FILTER (WHERE dispatch_at IS NOT NULL AND finished_at IS NOT NULL AND calls IS NULL) AS missing_usage,
           count(*) FILTER (WHERE error_code = 'outcome_unknown') AS unknown_outcomes,
           count(*) FILTER (WHERE state = 'running' AND lease_until > now()) AS active_leases,
           count(*) FILTER (WHERE state = 'running' AND (lease_until IS NULL OR lease_until <= now())) AS expired_leases,
           max(now() - created_at) FILTER (WHERE state = 'queued') AS queue_age,
           avg(finished_at - dispatch_at) FILTER (WHERE state = 'ready') AS avg_dispatch_to_ready
    FROM sample GROUP BY kind, state
)
SELECT coalesce(json_agg(metrics ORDER BY kind, state), '[]'::json) AS report,
       coalesce(bool_or(duplicate_sends > 0 OR unknown_outcomes > 0 OR expired_leases > 0
                        OR missing_usage > 0 OR queue_age > interval '5 minutes'), false) AS investigate
FROM metrics
\gset
ROLLBACK;
\echo :report
\if :investigate
  \echo INVESTIGATE
\else
  \echo OK
\endif
