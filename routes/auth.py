import sqlite3
from flask import Blueprint, g, jsonify, session
from werkzeug.security import check_password_hash, generate_password_hash
from security import api_error, audit, body, get_public_user, login_required

auth_bp = Blueprint("auth", __name__)


@auth_bp.post("/api/auth/register")
def register():
    data = body()
    name = str(data.get("full_name", "")).strip()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    student_number = str(data.get("student_number", "")).strip() or None
    department = str(data.get("department", "")).strip() or None
    programme = str(data.get("programme", "")).strip() or None
    semester_val = data.get("semester")
    semester = int(semester_val) if str(semester_val or "").isdigit() else None

    if len(name) < 2:
        return api_error("Enter your full name.")
    if "@" not in email or len(email) > 254:
        return api_error("Enter a valid email address.")
    if len(password) < 8:
        return api_error("Password must contain at least 8 characters.")
    if semester is not None and not 1 <= semester <= 20:
        return api_error("Semester must be between 1 and 20.")

    try:
        cur = g.db.execute(
            "INSERT INTO users (email, password_hash, role, full_name) VALUES (?, ?, 'student', ?)",
            (email, generate_password_hash(password), name),
        )
        user_id = cur.lastrowid
        g.db.execute(
            """
            INSERT INTO student_profiles (user_id, student_number, department, programme, semester)
            VALUES (?, ?, ?, ?, ?)
            """,
            (user_id, student_number, department, programme, semester),
        )
        g.db.commit()
    except sqlite3.IntegrityError as exc:
        g.db.rollback()
        if "email" in str(exc).lower():
            return api_error("An account with this email already exists.", 409)
        return api_error("Student number is already in use or profile data is invalid.", 409)

    session.clear()
    session["user_id"] = user_id
    audit("student_registered", "user", user_id)
    return jsonify({"ok": True, "user": get_public_user(user_id)}), 201


@auth_bp.post("/api/auth/login")
def login():
    data = body()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    user = g.db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
    if user is None or not check_password_hash(user["password_hash"], password) or not user["is_active"]:
        return api_error("Invalid email or password.", 401)
    session.clear()
    session["user_id"] = user["id"]
    return jsonify({"ok": True, "user": get_public_user(user["id"])})


@auth_bp.post("/api/auth/logout")
def logout():
    session.clear()
    return jsonify({"ok": True, "message": "Logged out."})


@auth_bp.get("/api/auth/me")
@login_required
def me():
    return jsonify({"ok": True, "user": get_public_user(g.current_user["id"])})


@auth_bp.get("/api/profile")
@login_required
def get_profile():
    user = get_public_user(g.current_user["id"])
    if g.current_user["role"] == "student":
        prof = g.db.execute(
            "SELECT student_number, department, programme, semester FROM student_profiles WHERE user_id = ?",
            (g.current_user["id"],),
        ).fetchone()
        if prof:
            user.update(dict(prof))
    return jsonify({"ok": True, "profile": user})


@auth_bp.put("/api/profile")
@login_required
def update_profile():
    data = body()
    name = str(data.get("full_name", g.current_user["full_name"])).strip()
    phone = str(data.get("phone", "")).strip() or None
    if len(name) < 2:
        return api_error("Full name must contain at least 2 characters.")

    g.db.execute("UPDATE users SET full_name = ?, phone = ? WHERE id = ?", (name, phone, g.current_user["id"]))

    if g.current_user["role"] == "student":
        student_number = str(data.get("student_number", "")).strip() or None
        department = str(data.get("department", "")).strip() or None
        programme = str(data.get("programme", "")).strip() or None
        semester_val = data.get("semester")
        semester = int(semester_val) if str(semester_val or "").isdigit() else None
        if semester is not None and not 1 <= semester <= 20:
            g.db.rollback()
            return api_error("Semester must be between 1 and 20.")
        try:
            g.db.execute(
                """
                UPDATE student_profiles
                SET student_number = ?, department = ?, programme = ?, semester = ?
                WHERE user_id = ?
                """,
                (student_number, department, programme, semester, g.current_user["id"]),
            )
        except sqlite3.IntegrityError:
            g.db.rollback()
            return api_error("That student number is already in use.", 409)

    g.db.commit()
    return jsonify({"ok": True, "user": get_public_user(g.current_user["id"])})


@auth_bp.get("/api/dashboard")
@login_required
def dashboard():
    role = g.current_user["role"]
    user_id = g.current_user["id"]

    if role == "admin":
        counts = {
            "courses": g.db.execute("SELECT COUNT(*) n FROM courses").fetchone()["n"],
            "examinations": g.db.execute("SELECT COUNT(*) n FROM examinations").fetchone()["n"],
            "students": g.db.execute("SELECT COUNT(*) n FROM users WHERE role = 'student'").fetchone()["n"],
            "examiners": g.db.execute("SELECT COUNT(*) n FROM users WHERE role = 'examiner'").fetchone()["n"],
            "slots": g.db.execute("SELECT COUNT(*) n FROM exam_slots").fetchone()["n"],
            "bookings": g.db.execute("SELECT COUNT(*) n FROM bookings WHERE status = 'Booked'").fetchone()["n"],
        }
        recent = g.db.execute(
            """
            SELECT e.id, e.name, e.exam_type, e.status, c.code AS course_code, c.name AS course_name
            FROM examinations e JOIN courses c ON c.id = e.course_id
            ORDER BY e.id DESC LIMIT 5
            """
        ).fetchall()
        return jsonify({"ok": True, "role": role, "counts": counts, "recent_examinations": [dict(r) for r in recent]})

    if role == "examiner":
        assigned = g.db.execute(
            """
            SELECT e.id, e.name, e.status, c.code AS course_code
            FROM examinations e
            JOIN courses c ON c.id = e.course_id
            JOIN examiner_assignments a ON a.examination_id = e.id
            WHERE a.examiner_id = ?
            ORDER BY e.id DESC
            """,
            (user_id,),
        ).fetchall()
        slot_count = g.db.execute("SELECT COUNT(*) n FROM exam_slots WHERE examiner_id = ?", (user_id,)).fetchone()["n"]
        booked_count = g.db.execute(
            """
            SELECT COUNT(*) n FROM bookings b JOIN exam_slots s ON s.id = b.slot_id
            WHERE s.examiner_id = ? AND b.status = 'Booked'
            """,
            (user_id,),
        ).fetchone()["n"]
        pending_count = g.db.execute(
            "SELECT COUNT(*) n FROM evaluations WHERE examiner_id = ? AND status = 'Pending'",
            (user_id,),
        ).fetchone()["n"]
        return jsonify({
            "ok": True,
            "role": role,
            "counts": {
                "assigned_examinations": len(assigned),
                "slots": slot_count,
                "booked_students": booked_count,
                "pending_evaluations": pending_count,
            },
            "assigned_examinations": [dict(r) for r in assigned],
        })

    upcoming = g.db.execute(
        """
        SELECT b.id AS booking_id, b.status AS booking_status, s.exam_date, s.start_time, s.end_time,
               e.name AS examination_name, c.code AS course_code, u.full_name AS examiner_name
        FROM bookings b
        JOIN exam_slots s ON s.id = b.slot_id
        JOIN examinations e ON e.id = s.examination_id
        JOIN courses c ON c.id = e.course_id
        JOIN users u ON u.id = s.examiner_id
        WHERE b.student_id = ? AND b.status = 'Booked'
        ORDER BY s.exam_date, s.start_time LIMIT 10
        """,
        (user_id,),
    ).fetchall()
    available = g.db.execute(
        """
        SELECT e.id, e.name, e.exam_type, e.duration_minutes, e.max_marks, e.status,
               c.code AS course_code, c.name AS course_name
        FROM examinations e JOIN courses c ON c.id = e.course_id
        WHERE e.status IN ('Slot Creation', 'Booking Open')
        ORDER BY e.id DESC LIMIT 10
        """
    ).fetchall()
    available_slots = g.db.execute(
        """
        SELECT COUNT(*) n FROM exam_slots s
        JOIN examinations e ON e.id = s.examination_id
        WHERE s.status = 'Available' AND s.available_seats > 0 AND e.status = 'Booking Open'
        """
    ).fetchone()["n"]
    results = g.db.execute(
        """
        SELECT e.name AS examination_name, c.code AS course_code, v.total_marks, v.remarks, v.evaluated_at
        FROM evaluations v
        JOIN bookings b ON b.id = v.booking_id
        JOIN exam_slots s ON s.id = b.slot_id
        JOIN examinations e ON e.id = s.examination_id
        JOIN courses c ON c.id = e.course_id
        WHERE v.student_id = ? AND v.status = 'Submitted' AND e.results_published = 1
        ORDER BY v.evaluated_at DESC LIMIT 10
        """,
        (user_id,),
    ).fetchall()
    return jsonify({
        "ok": True,
        "role": role,
        "counts": {
            "available_examinations": len(available),
            "available_slots": available_slots,
            "upcoming_bookings": len(upcoming),
            "published_results": len(results),
        },
        "available_examinations": [dict(r) for r in available],
        "upcoming_bookings": [dict(r) for r in upcoming],
        "published_results": [dict(r) for r in results],
    })


@auth_bp.get("/api/notifications")
@login_required
def notifications_list():
    rows = [
        dict(r)
        for r in g.db.execute(
            "SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 50",
            (session["user_id"],),
        ).fetchall()
    ]
    return jsonify({"ok": True, "notifications": rows})
