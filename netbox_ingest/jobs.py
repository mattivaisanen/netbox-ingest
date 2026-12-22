"""
Background jobs, in NetBox's own job queue.

Jobs are created without a NetBox object (instance=None) on purpose: a job
row pointing at a plugin model would break NetBox's Jobs list once the
plugin is removed. The run is passed by ID instead, and the job is named
after its source.

A source with an interval gets one recurring job ("Ingest: <name>"). Saving
the source replaces it (signals.py). A recurring job whose source is gone
or disabled stops itself. It runs as the source's owner, who NetBox notifies
when it fails.
"""
import logging
from datetime import timedelta

import django_rq
from django.db import transaction
from django.utils import timezone

from core.exceptions import JobFailed
from netbox.jobs import JobRunner

from .settings import get_setting

logger = logging.getLogger('netbox_ingest.jobs')

SCHEDULE_PREFIX = 'Ingest: '


def job_name(source):
    return f'{SCHEDULE_PREFIX}{source.name} (#{source.pk})'


class IngestJob(JobRunner):
    """Runs a source, or applies a dry run."""

    class Meta:
        name = 'Ingest'

    @classmethod
    def enqueue(cls, *args, **kwargs):
        """Every job, a schedule's next one included, may take job_timeout seconds."""
        kwargs.setdefault('job_timeout', int(get_setting('job_timeout')))
        return super().enqueue(*args, **kwargs)

    def run(self, *args, source_id=None, run_id=None, dry_run=False, action='run', **kwargs):
        from . import engine
        from .choices import RunStatusChoices, TriggerChoices
        from .models import Run, Source

        if action == 'apply':
            run = Run.objects.select_related('source').get(pk=run_id)
            counts = engine.apply(run, self.job.user)
            self.logger.info(f"Applied {run}: {counts.get('written', 0)} written, {counts.get('stale', 0)} "
                             "changed after the dry run.")
            return

        if run_id is not None:
            run = Run.objects.select_related('source').get(pk=run_id)
        else:
            # A scheduled run: the source may have changed or gone since.
            source = Source.objects.filter(pk=source_id).first()
            if source is None or not source.enabled or not source.interval:
                self.logger.info('The source was deleted, disabled or no longer has a schedule. This '
                                 'schedule has ended.')
                self.job.interval = None
                return
            if self.job.interval != source.interval:
                self.job.interval = source.interval
            # The owner may have changed since this was scheduled.
            self.job.user = source.owner
            run = Run.objects.create(source=source, trigger=TriggerChoices.SCHEDULE, job_id=self.job.job_id)
        run.job_id = self.job.job_id
        Run.objects.filter(pk=run.pk).update(job_id=self.job.job_id)
        engine.execute(run)
        self.logger.info(f'{run}: {run.get_status_display()}. {counts_text(run.counts)}')
        if run.status == RunStatusChoices.FAILED:
            self.logger.error(run.error)
            # NetBox marks the job failed, notifies its user and still
            # schedules the next one.
            self.job.error = run.error
            raise JobFailed()


def counts_text(counts):
    return ', '.join(f'{n} {name}' for name, n in sorted((counts or {}).items()) if n) or 'nothing to do'


class QueueError(Exception):
    pass


def enqueue_run(run, user=None):
    """Queues a run made by a person or the API."""
    from .models import Run

    try:
        with transaction.atomic():
            job = IngestJob.enqueue(name=job_name(run.source), user=user, run_id=run.pk)
            Run.objects.filter(pk=run.pk).update(job_id=job.job_id)
        return job
    except Exception as exc:  # noqa: BLE001 - shown instead of a server error
        logger.exception('Could not queue run %s', run.pk)
        raise QueueError(f'NetBox could not start the job ({exc}). Check that Redis and the NetBox worker are '
                         'running.') from exc


def enqueue_apply(run, user):
    """
    Marks a dry run as applying and queues the job that writes it. The mark
    and the job's ID are saved together, before the job can start, so
    engine.reap_stale_runs() can always tell whether the job is still there.
    """
    from .choices import RunStatusChoices
    from .models import Run

    runs = Run.objects.filter(pk=run.pk)
    try:
        with transaction.atomic():
            job = IngestJob.enqueue(name=job_name(run.source), user=user, run_id=run.pk, action='apply')
            runs.update(status=RunStatusChoices.APPLYING, job_id=job.job_id)
        return job
    except Exception as exc:  # noqa: BLE001
        logger.exception('Could not queue apply of run %s', run.pk)
        runs.update(status=RunStatusChoices.DRY_RUN)
        raise QueueError(f'NetBox could not start the job ({exc}).') from exc


def is_waiting(job_id):
    """True while NetBox's job queue still has the job and will run it, or is running it."""
    from core.models import Job

    job = Job.objects.filter(job_id=job_id).first() if job_id else None
    if job is None:
        return False
    queue = django_rq.get_queue(job.queue_name)
    rq_job = queue.fetch_job(str(job_id))
    return rq_job is not None and rq_job.get_status() in ('queued', 'started', 'deferred', 'scheduled')


def scheduled_jobs(source_id):
    from core.choices import JobStatusChoices
    from core.models import Job

    return Job.objects.filter(
        name__startswith=SCHEDULE_PREFIX, name__endswith=f'(#{source_id})', interval__isnull=False,
        status__in=JobStatusChoices.ENQUEUED_STATE_CHOICES,
    )


def next_run(source):
    job = scheduled_jobs(source.pk).order_by('scheduled').first()
    return job.scheduled if job else None


def sync_schedule(source):
    """Makes the source's recurring job match its interval (or removes it)."""
    for job in scheduled_jobs(source.pk):
        job.delete()
    if source.enabled and source.interval:
        IngestJob.enqueue(
            name=job_name(source), schedule_at=timezone.now() + timedelta(minutes=source.interval),
            interval=source.interval, user=source.owner, notifications='on_failure', source_id=source.pk,
        )


def drop_schedule(source_id):
    for job in scheduled_jobs(source_id):
        job.delete()
