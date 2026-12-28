"""Celery worker application configuration."""

from __future__ import annotations

from celery import Celery

from app.config import settings
from app.infrastructure.observability import configure_metrics
from app.modules.profiles.observability import configure_monitor_gauges


def configure_worker_observability() -> bool:
    """Export worker-side Career metrics through the configured OTLP endpoint."""

    configured = configure_metrics(
        endpoint=settings.OTEL_EXPORTER_OTLP_METRICS_ENDPOINT,
        service_name=f"{settings.OTEL_SERVICE_NAME}-worker",
    )
    configure_monitor_gauges(enabled=settings.BIRTH_DATA_REFINEMENT_MONITOR_EXPORTER)
    return configured


configure_worker_observability()

app = Celery(
    "archemap_workers",
    include=["workers.tasks.self_dispatch"],
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
)

app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    result_expires=3600,
    task_soft_time_limit=300,
    task_time_limit=600,
    task_routes={
        "self_v3.dispatch": {"queue": "celery"},
        "self_v3.generate": {"queue": "celery"},
        "profiles.monitor_birth_data_refinements": {"queue": "birth-data-monitor"},
        "analytics.project_business_events": {"queue": "celery"},
        "analytics.evaluate_business_operations": {"queue": "celery"},
        "tarot.interpret": {"queue": "celery"},
        "tarot.reconcile": {"queue": "celery"},
    },
    beat_schedule={
        "dispatch-self-v3": {"task": "self_v3.dispatch", "schedule": 5.0, "options": {"expires": 10}},
        **(
            {"reconcile-tarot-attempts": {"task": "tarot.reconcile", "schedule": 30.0, "options": {"expires": 60}}}
            if settings.TAROT_ENABLED
            else {}
        ),
        **(
            {
                "project-business-events": {
                    "task": "analytics.project_business_events",
                    "schedule": 60.0,
                    "options": {"expires": 110},
                },
                "evaluate-business-operations": {
                    "task": "analytics.evaluate_business_operations",
                    "schedule": 60.0,
                    "options": {"expires": 110},
                },
            }
            if settings.BUSINESS_MONITORING_ENABLED
            else {}
        ),
        "check-subscription-renewals": {
            "task": "workers.tasks.renewals.check_and_renew_subscriptions",
            "schedule": 3600.0,  # every hour
        },
        "run-reconciliation": {
            "task": "workers.tasks.reconciliation.run_payment_reconciliation",
            "schedule": 86400.0,  # daily
        },
        "monitor-career-pipeline": {
            "task": "career.monitor_pipeline",
            "schedule": 300.0,
        },
        "reconcile-career-publications": {
            "task": "career.reconcile_publications",
            "schedule": 60.0,
        },
        "reconcile-child-generations": {
            "task": "child.reconcile_generations",
            "schedule": float(settings.CHILD_GENERATION_RECONCILE_INTERVAL_SECONDS),
        },
        "reconcile-self-narratives": {
            "task": "astrotype_v2.reconcile_interrupted_narratives",
            "schedule": 60.0,
        },
        "dispatch-birth-data-refinements": {
            "task": "profiles.dispatch_birth_data_refinements",
            "schedule": 60.0,
        },
        "monitor-birth-data-refinements": {
            "task": "profiles.monitor_birth_data_refinements",
            "schedule": float(settings.BIRTH_DATA_REFINEMENT_MONITOR_INTERVAL_SECONDS),
        },
    },
)

app.autodiscover_tasks(["workers.tasks"])
