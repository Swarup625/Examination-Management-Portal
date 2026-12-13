import os
import sqlite3
from pathlib import Path
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin','examiner','student')),
    full_name TEXT NOT NULL,
    phone TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS student_profiles (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    student_number TEXT UNIQUE,
    department TEXT,
    programme TEXT,
    semester INTEGER
);

CREATE TABLE IF NOT EXISTS examiner_profiles (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    department TEXT,
    designation TEXT
);

CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL,
    description TEXT,
    status TEXT NOT NULL DEFAULT 'Active' CHECK(status IN ('Active','Inactive')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS examinations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id INTEGER NOT NULL REFERENCES courses(id),
    name TEXT NOT NULL,
    exam_type TEXT NOT NULL CHECK(exam_type IN ('Viva','Practical','Project Demo','Assessment')),
    duration_minutes INTEGER NOT NULL CHECK(duration_minutes > 0),
    max_marks REAL NOT NULL CHECK(max_marks > 0),
    instructions TEXT,
    slot_creation_start TEXT,
    slot_creation_end TEXT,
    booking_start TEXT,
    booking_end TEXT,
    status TEXT NOT NULL DEFAULT 'Draft'
        CHECK(status IN ('Draft','Slot Creation','Booking Open','Closed','Completed')),
    results_published INTEGER NOT NULL DEFAULT 0 CHECK(results_published IN (0,1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS examiner_assignments (
    examination_id INTEGER NOT NULL REFERENCES examinations(id) ON DELETE CASCADE,
    examiner_id INTEGER NOT NULL REFERENCES users(id),
    PRIMARY KEY (examination_id, examiner_id)
);

CREATE TABLE IF NOT EXISTS rubrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    examination_id INTEGER NOT NULL REFERENCES examinations(id) ON DELETE CASCADE,
    criterion_name TEXT NOT NULL,
    max_marks REAL NOT NULL CHECK(max_marks > 0),
    weightage REAL NOT NULL DEFAULT 1 CHECK(weightage > 0),
    description TEXT
);

CREATE TABLE IF NOT EXISTS exam_slots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    examination_id INTEGER NOT NULL REFERENCES examinations(id) ON DELETE CASCADE,
    examiner_id INTEGER NOT NULL REFERENCES users(id),
    exam_date TEXT NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    max_capacity INTEGER NOT NULL CHECK(max_capacity > 0),
    available_seats INTEGER NOT NULL CHECK(available_seats >= 0),
    status TEXT NOT NULL DEFAULT 'Available'
        CHECK(status IN ('Available','Full','Cancelled','Completed')),
    meeting_link TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK(available_seats <= max_capacity)
);

CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL REFERENCES users(id),
    slot_id INTEGER NOT NULL REFERENCES exam_slots(id),
    booked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT,
    status TEXT NOT NULL DEFAULT 'Booked'
        CHECK(status IN ('Booked','Cancelled','Completed')),
    UNIQUE(student_id, slot_id)
);

CREATE TABLE IF NOT EXISTS evaluations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    booking_id INTEGER NOT NULL UNIQUE REFERENCES bookings(id),
    student_id INTEGER NOT NULL REFERENCES users(id),
    examiner_id INTEGER NOT NULL REFERENCES users(id),
    total_marks REAL,
    remarks TEXT,
    evaluated_at TEXT,
    status TEXT NOT NULL DEFAULT 'Pending'
        CHECK(status IN ('Pending','Submitted'))
);

CREATE TABLE IF NOT EXISTS evaluation_scores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    evaluation_id INTEGER NOT NULL REFERENCES evaluations(id) ON DELETE CASCADE,
    rubric_id INTEGER NOT NULL REFERENCES rubrics(id),
    marks_awarded REAL NOT NULL CHECK(marks_awarded >= 0),
    UNIQUE(evaluation_id, rubric_id)
);

CREATE TABLE IF NOT EXISTS result_publications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    examination_id INTEGER NOT NULL REFERENCES examinations(id),
    published_by INTEGER NOT NULL REFERENCES users(id),
    published_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(examination_id)
);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    is_read INTEGER NOT NULL DEFAULT 0 CHECK(is_read IN (0,1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS export_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    student_id INTEGER NOT NULL REFERENCES users(id),
    status TEXT NOT NULL DEFAULT 'Queued'
        CHECK(status IN ('Queued','Running','Completed','Failed')),
    file_path TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id INTEGER REFERENCES users(id),
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id INTEGER,
    details TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_examinations_status ON examinations(status);
CREATE INDEX IF NOT EXISTS idx_slots_exam_date ON exam_slots(examination_id, exam_date);
CREATE INDEX IF NOT EXISTS idx_bookings_student ON bookings(student_id, status);
CREATE INDEX IF NOT EXISTS idx_evaluations_status ON evaluations(status);
"""


def get_db_path() -> Path:
    return Path(os.environ.get("EMP_DATABASE", BASE_DIR / "emp.db"))


def connect_db() -> sqlite3.Connection:
    conn = sqlite3.connect(get_db_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db() -> None:
    db_path = get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect_db()
    try:
        conn.executescript(SCHEMA)
        admin_email = os.environ.get("EMP_ADMIN_EMAIL", "admin@emp.local").strip().lower()
        admin_password = os.environ.get("EMP_ADMIN_PASSWORD", "Admin@123")
        admin_exists = conn.execute(
            "SELECT id FROM users WHERE role = 'admin' LIMIT 1"
        ).fetchone()
        if admin_exists is None:
            conn.execute(
                "INSERT INTO users (email, password_hash, role, full_name) VALUES (?, ?, 'admin', ?)",
                (admin_email, generate_password_hash(admin_password), "EMP Administrator"),
            )
        conn.commit()
    finally:
        conn.close()
