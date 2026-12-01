INSERT INTO public.business_operator_messages
SELECT 'synthetic-key-' || i, 'projection_backlog', CASE WHEN i % 2 = 0 THEN 'resolved' ELSE 'opened' END,
       now() - interval '3 minutes' + i * interval '1 second', '{"synthetic_payload":"not-on-wire"}'::jsonb
FROM generate_series(1, 52) AS rows(i);
INSERT INTO public.business_operator_messages VALUES
    ('synthetic-key-duplicate', 'projection_backlog', 'opened',
        (SELECT created_at FROM public.business_operator_messages WHERE message_key = 'synthetic-key-1'), '{}'),
    ('synthetic-key-unknown', 'unknown_code', 'opened', now() - interval '30 seconds', '{}'),
    ('synthetic-key-reminder', 'projection_backlog', 'reminder', now() - interval '30 seconds', '{}'),
    ('synthetic-key-old', 'projection_backlog', 'opened', now() - interval '25 hours', '{}');