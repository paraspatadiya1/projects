"""
Shared access-control helpers used by the patient, doctor and administrator apps.

Nothing here defines models, so no migration is needed.
"""
from functools import wraps

from django.contrib import messages
from django.core.cache import cache
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme


# ---------------------------------------------------------------------------
# Redirect safety
# ---------------------------------------------------------------------------

def safe_next_url(request, default, param='next'):
    """Return the ?next= / POST next value only if it points at this site."""
    candidate = request.POST.get(param) or request.GET.get(param) or ''
    if candidate and url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return default


# ---------------------------------------------------------------------------
# Role helpers (one central User table, role = related profile / staff flag)
# ---------------------------------------------------------------------------

def is_patient(user):
    return bool(user and user.is_authenticated and hasattr(user, 'patient_profile'))


def is_doctor(user):
    return bool(user and user.is_authenticated and hasattr(user, 'doctor_profile'))


def is_admin(user):
    return bool(user and user.is_authenticated and (user.is_staff or user.is_superuser))


# ---------------------------------------------------------------------------
# Doctors visible to / bookable by patients
# ---------------------------------------------------------------------------

def bookable_doctors():
    """
    Doctors a patient may see and book: approved by an admin, marked available,
    account active and not blocked.
    """
    from doctor.models import Doctor

    return (
        Doctor.objects.filter(
            approval_status='Approved',
            is_available=True,
            user__is_active=True,
        )
        .exclude(user__account_control__is_blocked=True)
    )


# ---------------------------------------------------------------------------
# Administrator permissions
# ---------------------------------------------------------------------------

def admin_perm_required(*perms):
    """
    Use under @staff_required. Superusers pass automatically (Django grants
    them every permission); other staff need the listed Django permissions,
    e.g. 'auth.delete_user' or 'doctor.change_doctor'.
    """
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not request.user.has_perms(perms):
                messages.error(request, "You do not have permission to perform this action.")
                return redirect('administrator:home')
            return view_func(request, *args, **kwargs)
        return _wrapped
    return decorator


def target_is_protected(actor, target, allow_self=False):
    """
    True when `actor` must not change `target`:
      - only a superuser may change another superuser
      - nobody may block / deactivate / delete themselves (unless allow_self)
    """
    if target.is_superuser and not actor.is_superuser:
        return True
    if not allow_self and target.pk == actor.pk:
        return True
    return False


# ---------------------------------------------------------------------------
# Login throttling (simple per IP + identifier lock-out, uses Django cache)
# ---------------------------------------------------------------------------

LOGIN_FAIL_LIMIT = 5
LOGIN_FAIL_WINDOW = 15 * 60  # seconds


def _throttle_key(request, identifier):
    ip = request.META.get('REMOTE_ADDR', 'unknown')
    return f"loginfail:{ip}:{(identifier or '').strip().lower()}"


def login_is_throttled(request, identifier):
    return cache.get(_throttle_key(request, identifier), 0) >= LOGIN_FAIL_LIMIT


def login_register_failure(request, identifier):
    key = _throttle_key(request, identifier)
    cache.set(key, cache.get(key, 0) + 1, LOGIN_FAIL_WINDOW)


def login_clear_failures(request, identifier):
    cache.delete(_throttle_key(request, identifier))
