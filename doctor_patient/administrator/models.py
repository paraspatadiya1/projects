from django.contrib.auth.models import User
from django.db import models


class AccountControl(models.Model):
    user = models.OneToOneField(
        User,
        on_delete=models.CASCADE,
        related_name='account_control',
    )
    is_blocked = models.BooleanField(default=False)
    blocked_reason = models.CharField(max_length=255, blank=True)
    blocked_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        state = "Blocked" if self.is_blocked else "Active"
        return f"{self.user.username} ({state})"


class ActivityLog(models.Model):
    CATEGORY_CHOICES = [
        ('auth', 'Authentication'),
        ('patient', 'Patient'),
        ('doctor', 'Doctor'),
        ('appointment', 'Appointment'),
        ('admin', 'Administration'),
    ]

    actor = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='activity_logs',
    )
    action = models.CharField(max_length=100)
    category = models.CharField(
        max_length=20,
        choices=CATEGORY_CHOICES,
        default='auth',
    )
    description = models.TextField()
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        who = self.actor.username if self.actor else 'System'
        return f"[{self.category}] {who}: {self.action}"


def is_user_blocked(user):
    if not user or not getattr(user, 'pk', None):
        return False
    control = AccountControl.objects.filter(user=user).first()
    return bool(control and control.is_blocked)


def get_client_ip(request):
    if not request:
        return None
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


def log_activity(request, actor, action, category='auth', description=''):
    ActivityLog.objects.create(
        actor=actor if (actor and getattr(actor, 'pk', None)) else None,
        action=action,
        category=category,
        description=description or action,
        ip_address=get_client_ip(request),
    )
