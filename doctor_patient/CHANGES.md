# Changes in this update

Run after copying the files over your project:

    python manage.py check
    python manage.py test            # patient, doctor and administrator suites
    python manage.py audit_accounts  # report duplicate e-mails / role-less accounts
    python manage.py audit_accounts --apply   # optional: delete safe orphan duplicates

No model fields changed, so there are no new migrations.

New: common/access.py, administrator/management/commands/audit_accounts.py,
22 missing templates + doctor/layout.html, administrator/layout.html,
patient/templates/_form_fields.html, _portal_links.html, tests.
Edited: settings.py, doctor/models.py (helpers only), all three views.py, base.html,
login/register templates, doctor appointments/dashboard templates.
