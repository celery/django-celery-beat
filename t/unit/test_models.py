import os
from datetime import datetime, timedelta
from unittest.mock import patch

try:
    from zoneinfo import ZoneInfo, available_timezones
except ImportError:
    from backports.zoneinfo import ZoneInfo, available_timezones

import pytest
from celery import schedules
from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db.migrations.autodetector import MigrationAutodetector
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.questioner import NonInteractiveMigrationQuestioner
from django.db.migrations.state import ProjectState
from django.test import TestCase, override_settings
from django.utils import timezone

from django_celery_beat import migrations as beat_migrations
from django_celery_beat.models import (DAYS, ClockedSchedule, CrontabSchedule,
                                       FormatError, IntervalSchedule,
                                       MissingFieldError, PeriodicTasks,
                                       SolarSchedule, WrongArgumentError,
                                       crontab_schedule_celery_timezone)
from t.proj.models import O2OToPeriodicTasks


class MigrationTests(TestCase):
    def test_no_future_duplicate_migration_numbers(self):
        """Verify no duplicate migration numbers.

        Migration files with the same number can cause issues with
        backward migrations, so avoid them.
        """
        path = os.path.dirname(beat_migrations.__file__)
        files = [f[:4] for f in os.listdir(path) if f.endswith('.py')]
        expected_duplicates = [
            (3, '0006'),
        ]
        duplicates_extra = sum(count - 1 for count, _ in expected_duplicates)
        duplicates_numbers = [number for _, number in expected_duplicates]
        self.assertEqual(
            len(files), len(set(files)) + duplicates_extra,
            msg=('Detected migration files with the same migration number'
                 ' (besides {})'.format(' and '.join(duplicates_numbers))))

    def test_models_match_migrations(self):
        """Make sure that no model changes exist.

        This logic is taken from django's makemigrations.py file.
        Here just detect if model changes exist that require
        a migration, and if so we fail.
        """
        app_labels = ['django_celery_beat']
        loader = MigrationLoader(None, ignore_no_migrations=True)
        questioner = NonInteractiveMigrationQuestioner(
            specified_apps=app_labels, dry_run=False)
        autodetector = MigrationAutodetector(
            loader.project_state(),
            ProjectState.from_apps(apps),
            questioner,
        )
        changes = autodetector.changes(
            graph=loader.graph,
            trim_to_apps=app_labels,
            convert_apps=app_labels,
            migration_name='fake_name',
        )
        self.assertTrue(
            not changes,
            msg='Model changes exist that do not have a migration')


class TestDuplicatesMixin:
    def _test_duplicate_schedules(self, cls, kwargs, schedule=None):
        sched1 = cls.objects.create(**kwargs)
        cls.objects.create(**kwargs)
        self.assertEqual(cls.objects.filter(**kwargs).count(), 2)
        # try to create a duplicate schedule from a celery schedule
        if schedule is None:
            schedule = sched1.schedule
        sched3 = cls.from_schedule(schedule)
        # the schedule should be the first of the 2 previous duplicates
        self.assertEqual(sched3, sched1)
        # and the duplicates should not be deleted !
        self.assertEqual(cls.objects.filter(**kwargs).count(), 2)


class CrontabScheduleTestCase(TestCase, TestDuplicatesMixin):
    FIRST_VALID_TIMEZONE = available_timezones().pop()

    def test_default_timezone_without_settings_config(self):
        assert crontab_schedule_celery_timezone() == "UTC"

    @override_settings(CELERY_TIMEZONE=FIRST_VALID_TIMEZONE)
    def test_default_timezone_with_settings_config(self):
        assert crontab_schedule_celery_timezone() == self.FIRST_VALID_TIMEZONE

    def test_duplicate_schedules(self):
        # See: https://github.com/celery/django-celery-beat/issues/322
        kwargs = {
            "minute": "*",
            "hour": "4",
            "day_of_week": "*",
            "day_of_month": "*",
            "month_of_year": "*",
        }
        schedule = schedules.crontab(hour="4")
        self._test_duplicate_schedules(CrontabSchedule, kwargs, schedule)

    def test_date_that_does_not_exist(self):
        # See: https://github.com/celery/django-celery-beat/issues/748
        for day_of_month, month_of_year in [
            ("31", "2"), ("30,31", "2"), ("31", "2,4,6,9,11"),
        ]:
            with self.subTest(day=day_of_month, month=month_of_year):
                crontab = CrontabSchedule(
                    day_of_month=day_of_month, month_of_year=month_of_year)
                with self.assertRaises(ValidationError):
                    crontab.full_clean()
                with self.assertRaises(ValueError):
                    crontab.schedule  # noqa: B018

    def test_date_that_exists(self):
        for day_of_month, month_of_year in [
            ("29", "2"), ("28-31", "2"), ("31", "2,3"), ("31", "*"),
            ("*", "2"), ("*", "*"),
        ]:
            with self.subTest(day=day_of_month, month=month_of_year):
                crontab = CrontabSchedule(
                    day_of_month=day_of_month, month_of_year=month_of_year)
                crontab.full_clean()
                assert crontab.schedule

    def test_invalid_day_is_reported_once(self):
        with self.assertRaises(ValidationError) as cm:
            CrontabSchedule(day_of_month="32", month_of_year="2").full_clean()
        assert list(cm.exception.message_dict) == ["day_of_month"]


class SolarScheduleTestCase(TestCase):
    EVENT_CHOICES = SolarSchedule._meta.get_field("event").choices

    def test_celery_solar_schedules_sorted(self):
        assert all(
            self.EVENT_CHOICES[i] <= self.EVENT_CHOICES[i + 1]
            for i in range(len(self.EVENT_CHOICES) - 1)
        ), "SolarSchedule event choices are unsorted"

    def test_celery_solar_schedules_included_as_event_choices(self):
        """Make sure that all Celery solar schedules are included
        in SolarSchedule `event` field choices, keeping synchronized
        Celery solar events with `django-celery-beat` supported solar
        events.

        This test is necessary because Celery solar schedules are
        hardcoded at models so that Django can discover their translations.
        """
        event_choices_values = [value for value, tr in self.EVENT_CHOICES]
        for solar_event in schedules.solar._all_events:
            assert solar_event in event_choices_values

        for event_choice in event_choices_values:
            assert event_choice in schedules.solar._all_events


class IntervalScheduleTestCase(TestCase, TestDuplicatesMixin):

    def test_duplicate_schedules(self):
        kwargs = {'every': 1, 'period': IntervalSchedule.SECONDS}
        schedule = schedules.schedule(run_every=1.0)
        self._test_duplicate_schedules(IntervalSchedule, kwargs, schedule)

    def test_from_schedule_default_period_seconds(self):
        schedule = schedules.schedule(run_every=timedelta(minutes=3))
        result = IntervalSchedule.from_schedule(schedule)
        self.assertIsInstance(result.every, int)
        self.assertEqual(result.every, 180)
        self.assertEqual(result.period, IntervalSchedule.SECONDS)

    def test_from_schedule_period_minutes(self):
        schedule = schedules.schedule(run_every=timedelta(minutes=3))
        result = IntervalSchedule.from_schedule(
            schedule,
            period=IntervalSchedule.MINUTES
        )
        self.assertIsInstance(result.every, int)
        self.assertEqual(result.every, 3)
        self.assertEqual(result.period, IntervalSchedule.MINUTES)

    def test_from_schedule_period_hours(self):
        schedule = schedules.schedule(run_every=timedelta(hours=2))
        result = IntervalSchedule.from_schedule(schedule, period=IntervalSchedule.HOURS)
        self.assertIsInstance(result.every, int)
        self.assertEqual(result.every, 2)
        self.assertEqual(result.period, IntervalSchedule.HOURS)

    def test_from_schedule_period_days(self):
        schedule = schedules.schedule(run_every=timedelta(days=5))
        result = IntervalSchedule.from_schedule(schedule, period=IntervalSchedule.DAYS)
        self.assertIsInstance(result.every, int)
        self.assertEqual(result.every, 5)
        self.assertEqual(result.period, IntervalSchedule.DAYS)

    def test_from_schedule_period_microseconds(self):
        schedule = schedules.schedule(run_every=timedelta(microseconds=50_000))
        result = IntervalSchedule.from_schedule(
            schedule,
            period=IntervalSchedule.MICROSECONDS
        )
        self.assertIsInstance(result.every, int)
        self.assertEqual(result.every, 50_000)
        self.assertEqual(result.period, IntervalSchedule.MICROSECONDS)

    def test_from_schedule_period_rounds_down(self):
        schedule = schedules.schedule(run_every=timedelta(seconds=100))
        result = IntervalSchedule.from_schedule(
            schedule,
            period=IntervalSchedule.MINUTES
        )
        self.assertIsInstance(result.every, int)
        self.assertEqual(result.every, 1)
        self.assertEqual(result.period, IntervalSchedule.MINUTES)

    def test_from_schedule_period_raises_when_run_every_below_period(self):
        schedule = schedules.schedule(run_every=timedelta(seconds=30))
        with self.assertRaises(ValidationError):
            IntervalSchedule.from_schedule(schedule, period=IntervalSchedule.MINUTES)


class ClockedScheduleTestCase(TestCase, TestDuplicatesMixin):

    def test_duplicate_schedules(self):
        kwargs = {'clocked_time': timezone.now()}
        self._test_duplicate_schedules(ClockedSchedule, kwargs)

    # IMPORTANT: we must have a valid timezone (not UTC) for accurate testing
    @override_settings(TIME_ZONE='Africa/Cairo')
    def test_timezone_format(self):
        """Ensure scheduled time is not shown in UTC when timezone is used"""
        tz_info = datetime.now(ZoneInfo(settings.TIME_ZONE))
        schedule, _created = ClockedSchedule.objects.get_or_create(
            clocked_time=tz_info)
        # testnig str(schedule) calls make_aware() internally
        assert str(schedule.clocked_time) == str(schedule)


@pytest.mark.django_db
class OneToOneRelTestCase(TestCase):
    """
    Make sure that when OneToOne relation Model changed,
    the `PeriodicTasks.last_update` will be update.
    """

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.interval_schedule = IntervalSchedule.objects.create(
            every=10, period=DAYS
        )

    def test_trigger_update_when_saved(self):
        o2o_to_periodic_tasks = O2OToPeriodicTasks.objects.create(
            name='name1',
            task='task1',
            enabled=True,
            interval=self.interval_schedule
        )
        not_changed_dt = PeriodicTasks.last_change()
        o2o_to_periodic_tasks.enabled = True  # Change something on instance.
        o2o_to_periodic_tasks.save()
        has_changed_dt = PeriodicTasks.last_change()
        self.assertTrue(
            not_changed_dt != has_changed_dt,
            'The `PeriodicTasks.last_update` has not be update.'
        )
        # Check the `PeriodicTasks` does be updated.

    def test_trigger_update_when_deleted(self):
        o2o_to_periodic_tasks = O2OToPeriodicTasks.objects.create(
            name='name1',
            task='task1',
            enabled=True,
            interval=self.interval_schedule
        )
        not_changed_dt = PeriodicTasks.last_change()
        o2o_to_periodic_tasks.delete()
        has_changed_dt = PeriodicTasks.last_change()
        self.assertTrue(
            not_changed_dt != has_changed_dt,
            'The `PeriodicTasks.last_update` has not be update.'
        )
        # Check the `PeriodicTasks` does be updated.


class HumanReadableTestCase(TestCase):
    def test_good(self):
        """Valid crontab display."""
        cron = CrontabSchedule.objects.create(
            hour="2",
            minute="0",
            day_of_week="mon",
        )
        self.assertNotEqual(
            cron.human_readable, "0 2 * * mon UTC"
        )

    def test_invalid(self):
        """Invalid crontab display."""
        cron = CrontabSchedule.objects.create(
            hour="2",
            minute="0",
            day_of_week="xxx",
        )
        self.assertEqual(
            cron.human_readable, "0 2 * * xxx UTC"
        )

    def test_long_name(self):
        """Long day name display."""
        for day_day_of_week, expected in (
            ("1", ", only on Monday"),
            ("mon", ", only on Monday"),
            ("Monday,tue", ", only on Monday and Tuesday"),
            ("sat-sun/2", ", only on Saturday"),
            ("mon-wed", ", only on Monday, Tuesday, and Wednesday"),
            ("*", ""),
            ("0-6", ""),
            ("2-1", ""),
            ("mon-sun", ""),
            ("tue-mon", ""),
        ):
            cron = CrontabSchedule.objects.create(
                hour="2",
                minute="0",
                day_of_week=day_day_of_week,
            )

            self.assertEqual(
                cron.human_readable,
                f"At 02:00 AM{expected} UTC",
                day_day_of_week,
            )

    def test_uses_12h_time_format(self):
        """Ensure human_readable uses 12-hour format regardless of default."""
        cron = CrontabSchedule.objects.create(
            hour="14",
            minute="30",
            day_of_week="*",
        )
        self.assertEqual(cron.human_readable, "At 02:30 PM UTC")

    def test_format_error_fallback(self):
        """FormatError falls back to raw cron expression."""
        cron = CrontabSchedule.objects.create(
            hour="2", minute="0", day_of_week="mon",
        )
        with patch(
            "django_celery_beat.models.get_description",
            side_effect=FormatError("bad"),
        ):
            self.assertEqual(cron.human_readable, "0 2 * * 1 UTC")

    def test_missing_field_error_fallback(self):
        """MissingFieldError falls back to raw cron expression."""
        cron = CrontabSchedule.objects.create(
            hour="2", minute="0", day_of_week="mon",
        )
        with patch(
            "django_celery_beat.models.get_description",
            side_effect=MissingFieldError("bad"),
        ):
            self.assertEqual(cron.human_readable, "0 2 * * 1 UTC")

    def test_wrong_argument_error_fallback(self):
        """WrongArgumentError falls back to raw cron expression."""
        cron = CrontabSchedule.objects.create(
            hour="2", minute="0", day_of_week="mon",
        )
        with patch(
            "django_celery_beat.models.get_description",
            side_effect=WrongArgumentError("bad"),
        ):
            self.assertEqual(cron.human_readable, "0 2 * * 1 UTC")
