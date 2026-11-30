-- Fresh principals only; a collision or any verification failure rolls back all grants/roles.
BEGIN;
\ir target.sql
CREATE ROLE e23_app NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
CREATE ROLE e23_expiry NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
CREATE ROLE e23_erasure NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
CREATE ROLE e23_expiry_reader NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
GRANT CONNECT ON DATABASE :"expected_database" TO e23_app, e23_expiry, e23_erasure, e23_expiry_reader;
GRANT USAGE ON SCHEMA public TO e23_app, e23_expiry, e23_erasure, e23_expiry_reader;

-- Explicit e23ret001 application inventory. No future/default grants; qualify new relations with each release.
GRANT SELECT, INSERT, UPDATE, DELETE ON
    public.astrotype_v2_natal_aspects, public.astrotype_v2_natal_chart_balances,
    public.astrotype_v2_natal_chart_patterns, public.astrotype_v2_natal_charts,
    public.astrotype_v2_natal_fact_evidence, public.astrotype_v2_natal_facts,
    public.astrotype_v2_natal_houses, public.astrotype_v2_natal_infographic_data,
    public.astrotype_v2_natal_planet_positions, public.astrotype_v2_natal_report_generations,
    public.astrotype_v2_natal_reports, public.astrotype_v2_natal_syntheses,
    public.astrotype_v2_report_outlines, public.astrotype_v2_report_segment_generations,
    public.career_answers, public.career_archetype_scores, public.career_dimension_evidence,
    public.career_dimension_scores, public.career_environment_axes, public.career_generations,
    public.career_interpretation_facts, public.career_path_steps, public.career_profiles,
    public.career_questionnaire_sessions, public.career_reports, public.career_resolutions,
    public.career_role_matches, public.career_segment_generations, public.chart_snapshots,
    public.child_age_snapshots, public.child_answers, public.child_chart_versions,
    public.child_context_resolutions, public.child_generation_events, public.child_generations,
    public.child_guidance_facts, public.child_interaction_scores, public.child_need_scores,
    public.child_parent_style_scores, public.child_profiles, public.child_questionnaire_sessions,
    public.child_report_age_guidance, public.child_report_assemblies, public.child_reports,
    public.child_segment_generations, public.child_synastry_evidence,
    public.email_verifications, public.entitlements, public.identity_links, public.password_resets,
    public.payment_webhooks, public.payments, public.person_profiles, public.profile_active_natal_reports,
    public.profile_birth_data_revisions, public.report_narratives, public.report_versions, public.reports,
    public.subscription_events, public.subscriptions, public.users
TO e23_app;
GRANT SELECT ON public.astrotype_v2_aspect_definitions, public.astrotype_v2_aspect_pair_interpretations,
    public.subscription_plans, public.yookassa_merchant_bindings, public.e23_retention_coverage TO e23_app;
GRANT SELECT, INSERT ON public.audit_log, public.business_events, public.business_transport_usage,
    public.business_self_readiness_evidence, public.business_daily_count_contributions TO e23_app;
GRANT UPDATE ON public.business_self_readiness_evidence TO e23_app;
GRANT SELECT, INSERT, UPDATE ON public.business_event_outbox, public.business_daily_counts,
    public.business_operations_heartbeats, public.business_incidents, public.business_operator_messages,
    public.business_telegram_deliveries, public.analytics_attributions,
    public.analytics_yandex_conversion_exports TO e23_app;
GRANT SELECT, INSERT ON public.business_child_usage_projection TO e23_app;
-- Consent revocation deletes the attribution snapshot through the ordinary application path.
GRANT DELETE ON public.analytics_attributions TO e23_app;

GRANT EXECUTE ON FUNCTION public.e23_expire_analytics() TO e23_expiry, e23_erasure;
GRANT EXECUTE ON FUNCTION public.e23_erase_analytics(uuid) TO e23_erasure;
GRANT SELECT ON public.e23_retention_coverage TO e23_expiry_reader;
\ir boundary.sql
COMMIT;
