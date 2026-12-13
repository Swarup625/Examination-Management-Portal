# Examination Management Portal (EMP V2)

Modular Flask + Vue 3 + Bootstrap 5 + SQLite + Redis + Celery implementation.

## Module Architecture

- `app.py` — Application entry point, request-scoped SQLite lifecycle hooks, error handlers, and blueprint registration.
- `db.py` — Programmatic SQLite schema creation (`init_db()`), foreign-key & WAL enforcement, and single Admin account seeding.
- `security.py` — Session authentication (`@login_required`), role-based access control (`@roles_required`), audit logging, and shared query helpers.
- `cache_store.py` — Redis caching adapter with explicit TTLs and prefix invalidation.
- `celery_app.py` & `tasks.py` — Asynchronous CSV export job and Celery Beat scheduled daily reminders & monthly admin HTML reports.
- `routes/auth.py` — Login, student self-registration, profile updates, notifications, and role dashboards.
- `routes/catalog.py` — Redis-cached read endpoints for courses, examinations, rubrics, slots, and bookings.
- `routes/admin.py` — Admin CRUD, timeline status transitions, rubrics, booking rescheduling/reassignment, result publishing, and summary reports.
- `routes/examiner.py` — Examiner slot creation/updating within allowed windows, rubric grading, and booking/examination completion.
- `routes/student.py` — Atomic seat booking (`BEGIN IMMEDIATE`), deadline-checked cancellation, published results, and async CSV export.
- `templates/index.html` & `static/*.js` — Single Jinja2 entry shell loading Bootstrap 5 and modular Vue 3 ES modules (`api.js`, `admin.js`, `examiner.js`, `student.js`, `app.js`).

## Quick Start

1. `python -m venv .venv && source .venv/bin/activate` (or `.venv\Scripts\activate` on Windows)
2. `pip install -r requirements.txt`
3. Copy `.env.example` to `.env` and update secrets/SMTP/webhook values as needed.
4. Start Redis: `redis-server`
5. Start Celery worker & beat:
   - `celery -A celery_app.celery worker --loglevel=info`
   - `celery -A celery_app.celery beat --loglevel=info`
6. Run the web server: `python app.py`
7. Run tests: `python -m unittest test_app.py`
