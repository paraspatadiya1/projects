from django.db import models

# Create your models here.

from django.db import models
from django.contrib.auth.models import User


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
