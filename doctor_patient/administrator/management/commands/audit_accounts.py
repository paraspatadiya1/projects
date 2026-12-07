"""
Report (and optionally clean up) duplicate or orphaned accounts.

    python manage.py audit_accounts            # report only, changes nothing
    python manage.py audit_accounts --apply    # delete safe-to-delete orphan duplicates

A user is an "orphan duplicate" only when ALL of these are true:
  * another account uses the same e-mail address (case-insensitive)
  * it is not staff / superuser
  * it has no doctor profile and no patient profile
  * it has no appointments, messages, reviews
Anything else is only reported so you can decide by hand.
"""
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Count
from django.db.models.functions import Lower

from administrator.models import log_activity
from patient.models import Appointment, Message, Review


def _roles(user):
    roles = []
    if user.is_superuser:
        roles.append('superuser')
    elif user.is_staff:
        roles.append('admin')
    if hasattr(user, 'doctor_profile'):
        roles.append('doctor')
    if hasattr(user, 'patient_profile'):
        roles.append('patient')
    return roles


def _has_records(user):
    return (
        Appointment.objects.filter(patient=user).exists()
        or Message.objects.filter(patient=user).exists()
        or Message.objects.filter(sender=user).exists()
        or Review.objects.filter(patient=user).exists()
    )


def _is_orphan(user):
    return not _roles(user) and not user.is_staff and not _has_records(user)


class Command(BaseCommand):
    help = "Report duplicate e-mail addresses and accounts without a role; --apply removes safe orphans."

    def add_arguments(self, parser):
        parser.add_argument(
            '--apply',
            action='store_true',
            help="Delete orphan duplicate accounts (no role, no records). Without this flag nothing is changed.",
        )

    def handle(self, *args, **options):
        apply_changes = options['apply']
        out = self.stdout

        groups = (
            User.objects.exclude(email='')
            .annotate(email_lower=Lower('email'))
            .values('email_lower')
            .annotate(total=Count('id'))
            .filter(total__gt=1)
        )

        out.write(self.style.MIGRATE_HEADING("Duplicate e-mail addresses"))
        if not groups:
            out.write("  none found.")
        deleted = 0

        for group in groups:
            users = list(
                User.objects.annotate(email_lower=Lower('email'))
                .filter(email_lower=group['email_lower'])
                .order_by('id')
            )
            out.write(f"\n  {group['email_lower']}  ({len(users)} accounts)")
            for u in users:
                roles = ', '.join(_roles(u)) or 'NO ROLE'
                note = ' <- orphan (safe to delete)' if _is_orphan(u) else ''
                out.write(f"    id={u.id:<4} username={u.username:<28} roles={roles}{note}")

            keepers = [u for u in users if not _is_orphan(u)]
            orphans = [u for u in users if _is_orphan(u)]

            if orphans and keepers and apply_changes:
                for u in orphans:
                    with transaction.atomic():
                        name = u.username
                        u.delete()
                    log_activity(None, None, "Removed duplicate orphan account", 'admin', f"audit_accounts removed '{name}'.")
                    deleted += 1
                    out.write(self.style.SUCCESS(f"    deleted orphan '{name}'"))
            elif len(keepers) > 1:
                out.write(self.style.WARNING(
                    "    Several accounts with roles share this e-mail. Change the e-mail of one of them "
                    "(admin console -> Users / Doctors / Patients -> Edit). Nothing was changed."
                ))

        out.write(self.style.MIGRATE_HEADING("\nAccounts holding more than one role"))
        multi = [u for u in User.objects.all().order_by('id') if len(_roles(u)) > 1]
        if not multi:
            out.write("  none found.")
        for u in multi:
            out.write(f"  id={u.id} username={u.username} roles={', '.join(_roles(u))}")

        out.write(self.style.MIGRATE_HEADING("\nAccounts with no role (not staff, no doctor/patient profile)"))
        roleless = [u for u in User.objects.all().order_by('id') if not _roles(u)]
        if not roleless:
            out.write("  none found.")
        for u in roleless:
            out.write(f"  id={u.id} username={u.username} email={u.email or '-'} records={'yes' if _has_records(u) else 'no'}")

        if apply_changes:
            out.write(self.style.SUCCESS(f"\nDone. Deleted {deleted} orphan duplicate account(s)."))
        else:
            out.write("\nReport only - nothing was changed. Re-run with --apply to delete orphan duplicates.")
