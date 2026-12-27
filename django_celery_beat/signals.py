"""Django Application signals."""

from celery import schedules
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _


def validate_crontab(sender, instance, raw, update_fields, **kwargs):
    """Check the crontab text beat will read, before saving it."""
    if raw:
        return

    spec = {}
    for name in ('minute', 'hour', 'day_of_week', 'day_of_month',
                 'month_of_year'):
        if update_fields is not None and name not in update_fields:
            continue
        value = getattr(instance, name)
        if not hasattr(value, 'resolve_expression'):
            # Celery accepts lists in memory, but not their stored repr.
            spec[name] = sender._meta.get_field(name).get_prep_value(value)
    if spec:
        try:
            schedules.crontab(**spec)
        except (TypeError, ValueError, schedules.ParseException) as exc:
            raise ValidationError(
                _('Invalid crontab: %(error)s'), params={'error': str(exc)}
            ) from exc


def signals_connect():
    """Connect to signals."""
    from django.db.models import signals  # noqa: PLC0415

    from .models import (ClockedSchedule, CrontabSchedule,  # noqa: PLC0415
                         IntervalSchedule, PeriodicTask, PeriodicTasks,
                         SolarSchedule)

    signals.pre_save.connect(
        PeriodicTasks.changed, sender=PeriodicTask
    )
    signals.pre_delete.connect(
        PeriodicTasks.changed, sender=PeriodicTask
    )

    signals.post_save.connect(
        PeriodicTasks.update_changed, sender=IntervalSchedule
    )
    signals.pre_delete.connect(
        PeriodicTasks.update_changed, sender=IntervalSchedule
    )

    signals.pre_save.connect(validate_crontab, sender=CrontabSchedule)
    signals.post_save.connect(
        PeriodicTasks.update_changed, sender=CrontabSchedule
    )
    signals.post_delete.connect(
        PeriodicTasks.update_changed, sender=CrontabSchedule
    )

    signals.post_save.connect(
        PeriodicTasks.update_changed, sender=SolarSchedule
    )
    signals.post_delete.connect(
        PeriodicTasks.update_changed, sender=SolarSchedule
    )

    signals.post_save.connect(
        PeriodicTasks.update_changed, sender=ClockedSchedule
    )
    signals.post_delete.connect(
        PeriodicTasks.update_changed, sender=ClockedSchedule
    )
