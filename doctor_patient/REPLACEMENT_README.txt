DOCTOR-PATIENT PROJECT REPLACEMENT PACKAGE

This package is based on the project ZIP you uploaded. It preserves your three Django apps,
templates, models, migrations, and URLs. The main replacement change is a safer,
environment-variable-based PostgreSQL configuration in doctor_patient/settings.py.
The requirements file has also been normalized to UTF-8.

IMPORTANT:
- This is a replacement copy of your uploaded source, not a claim that the application
  has passed runtime tests. Django/PostgreSQL were not available in the inspection runtime.
- Keep a copy of your existing project before replacing anything.
- Do not overwrite your existing database or migrations.
- Set POSTGRES_PASSWORD to your own PostgreSQL password before running the server.
- The old password embedded in the uploaded settings file is intentionally not carried over.

WINDOWS / POWERSHELL:
1. Extract this ZIP into a new folder first.
2. Open PowerShell in that folder.
3. Activate your existing virtual environment, or create one:
   py -m venv denv
   .\denv\Scripts\Activate.ps1
4. Install dependencies:
   pip install -r requirements.txt
5. Set your PostgreSQL connection values for this PowerShell session:
   $env:POSTGRES_DB = "doctor_patient_db"
   $env:POSTGRES_USER = "postgres"
   $env:POSTGRES_PASSWORD = "YOUR_POSTGRES_PASSWORD"
   $env:POSTGRES_HOST = "localhost"
   $env:POSTGRES_PORT = "5432"
   $env:DJANGO_SECRET_KEY = "replace-with-a-long-random-secret"
6. Check project configuration:
   python manage.py check
7. Check migrations:
   python manage.py showmigrations
8. Apply migrations only after confirming the target database is the correct one:
   python manage.py migrate
9. Create the administrator if needed:
   python manage.py createsuperuser
10. Run:
    python manage.py runserver

PORTAL URLS:
Patient signup:       http://127.0.0.1:8000/register/
Patient login:        http://127.0.0.1:8000/login/
Doctor signup:        http://127.0.0.1:8000/doctor/register/
Doctor login:         http://127.0.0.1:8000/doctor/login/
Administrator login:  http://127.0.0.1:8000/administrator/login/
Django admin:         http://127.0.0.1:8000/admin/

DOCTOR APPROVAL:
Doctor registrations are intended to remain pending until an administrator approves them.
Create/login as a superuser, open the administrator portal, and approve the doctor there.

TESTING:
Run:
  python manage.py test
If any command reports an error, copy the full terminal output for diagnosis.
