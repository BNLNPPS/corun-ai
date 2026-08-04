"""Tile-ready Capcom state owned by corun-ai."""

import re

from django.conf import settings

from .models import AppLog, Job, Page


def _short_description(job):
    prompt = job.prompt.content if job.prompt else ''
    text = re.sub(r'\s+', ' ', prompt).strip()
    if not text:
        text = job.definition.description or job.definition.name
    return text if len(text) <= 44 else text[:41].rstrip() + '…'


def corun_run_state():
    """Return the latest run not submitted through the REST API."""
    historical_rest_ids = {
        str(job_id) for job_id in AppLog.objects.filter(
            source='api',
            extra_data__job_id__isnull=False,
        ).values_list('extra_data__job_id', flat=True)
    }
    run = None
    for candidate in (
        Job.objects.select_related('definition', 'prompt')
        .order_by('-created_at')
        .iterator()
    ):
        submitted_via = str((candidate.data or {}).get('submitted_via') or '')
        if submitted_via == 'rest':
            continue
        if not submitted_via and str(candidate.id) in historical_rest_ids:
            continue
        run = candidate
        break

    base_url = settings.PUBLIC_BASE_URL.rstrip('/')
    if run is None:
        return {
            'source': 'corun-ai',
            'value': 'NO RUN',
            'url': f'{base_url}/queue/',
        }

    page_group_id = (
        (run.data or {}).get('result_page_group_id')
        or (run.data or {}).get('result_page_id')
    )
    url = (
        f'{base_url}/page/{page_group_id}/'
        if page_group_id else f'{base_url}/queue/'
    )
    return {
        'source': 'corun-ai',
        'value': _short_description(run),
        'url': url,
        'updated': run.created_at.timestamp(),
    }


def epicprod_report_state():
    """Return the latest ePIC production daily report as a Capcom tile."""
    report = (
        Page.objects.filter(
            is_current=True,
            section__name='epicprod.assessment',
            data__artifact_type='ai_assessment',
            data__subject_type='campaign',
            data__assessment_kind__in=['daily', 'nightly'],
        )
        .order_by('-created_at')
        .first()
    )
    if report is None:
        return {
            'source': 'epicprod-report',
            'value': 'NO REPORT',
            'url': f'{settings.PUBLIC_BASE_URL.rstrip("/")}/',
        }

    verdict = str((report.data or {}).get('verdict') or 'unknown').lower()
    return {
        'source': 'epicprod-report',
        'value': verdict.upper(),
        'url': (
            f'{settings.PUBLIC_BASE_URL.rstrip("/")}/page/'
            f'{report.group_id}/'
        ),
        'updated': report.created_at.timestamp(),
    }


def capcom_states():
    """Return every state tile supplied by corun-ai in one collection."""
    return [corun_run_state(), epicprod_report_state()]
