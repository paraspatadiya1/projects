import re
from datetime import datetime, time, timedelta

from django.contrib.auth.models import User
from django.db import models


_WEEKDAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun']


class Doctor(models.Model):

    APPROVAL_STATUS = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
    ]

    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='doctor_profile'
    )

    profile_picture = models.ImageField(
        upload_to='doctor/profile_pictures/',
        blank=True,
        null=True
    )

    phone = models.CharField(
        max_length=15,
        blank=True
    )

    specialization = models.CharField(
        max_length=150
    )

    qualification = models.CharField(
        max_length=200
    )

    experience = models.PositiveIntegerField(
        default=0
    )

    license_number = models.CharField(
        max_length=100,
        unique=True,
        blank=True,
        null=True
    )

    consultation_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0
    )

    about = models.TextField(
        blank=True
    )

    clinic_name = models.CharField(
        max_length=200,
        blank=True
    )

    clinic_address = models.TextField(
        blank=True
    )

    city = models.CharField(
        max_length=100,
        blank=True
    )

    state = models.CharField(
        max_length=100,
        blank=True
    )

    available_days = models.CharField(
        max_length=120,
        default='Mon, Tue, Wed, Thu, Fri, Sat',
    )

    available_from = models.TimeField(
        default=time(9, 0),
    )

    available_to = models.TimeField(
        default=time(18, 0),
    )

    slot_duration = models.PositiveIntegerField(
        default=30,
    )

    approval_status = models.CharField(
        max_length=20,
        choices=APPROVAL_STATUS,
        default='Pending'
    )

    is_available = models.BooleanField(
        default=True
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    def __str__(self):
        return self.user.get_full_name() or self.user.username

    @property
    def name(self):
        return self.user.get_full_name() or self.user.username

    def get_time_slots(self):
        start = self.available_from or time(9, 0)
        end = self.available_to or time(18, 0)
        step = self.slot_duration if self.slot_duration and self.slot_duration >= 10 else 30

        base_date = datetime.today().date()
        current_dt = datetime.combine(base_date, start)
        end_dt = datetime.combine(base_date, end)
        if end_dt <= current_dt:
            end_dt = datetime.combine(base_date, time(18, 0))
            current_dt = datetime.combine(base_date, time(9, 0))

        slots = []
        while current_dt <= end_dt and len(slots) < 48:
            slots.append((current_dt.strftime('%H:%M'), current_dt.strftime('%I:%M %p')))
            current_dt += timedelta(minutes=step)
        return slots

    # ------------------------------------------------------------------
    # Availability helpers (no database change)
    # ------------------------------------------------------------------

    def working_weekdays(self):
        """
        Parse `available_days` ("Mon, Tue, Wed" or "Mon-Fri, Sat") into a set of
        weekday numbers (Monday = 0). Returns an empty set if nothing can be
        parsed, which callers treat as "no restriction".
        """
        text = (self.available_days or '').lower()
        days = set()

        for start, end in re.findall(r'([a-z]{3})[a-z]*\s*(?:-|\bto\b)\s*([a-z]{3})[a-z]*', text):
            if start in _WEEKDAYS and end in _WEEKDAYS:
                i = _WEEKDAYS.index(start)
                j = _WEEKDAYS.index(end)
                while True:
                    days.add(i)
                    if i == j:
                        break
                    i = (i + 1) % 7
        text = re.sub(r'[a-z]{3}[a-z]*\s*(?:-|\bto\b)\s*[a-z]{3}[a-z]*', ' ', text)

        for token in re.split(r'[^a-z]+', text):
            if token[:3] in _WEEKDAYS:
                days.add(_WEEKDAYS.index(token[:3]))
        return days

    def works_on(self, day):
        days = self.working_weekdays()
        return not days or day.weekday() in days

    def within_hours(self, at):
        start = self.available_from or time(9, 0)
        end = self.available_to or time(18, 0)
        return start <= at <= end
