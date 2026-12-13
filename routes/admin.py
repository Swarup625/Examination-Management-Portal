import sqlite3
from flask import Blueprint, g, jsonify, request, session
from werkzeug.security import generate_password_hash
from cache_store import cache_clear
from security import api_error, audit, body, get_exam, get_public_user, is_examiner_assigned, roles_required

admin_bp = Blueprint("admin", __name__)


@admin_bp.get("/api/admin/users")
@roles_required("admin")
def list_users():
    role_filter = request.args.get("role", "").strip()
    query = request.args.get("q", "").strip()
    sql = "SELECT id, email, role, full_name, phone, is_active, created_at FROM users WHERE role != 'admin'"
    params = []
    if role_filter in ("student", "examiner"):
        sql += " AND role = ?"
        params.append(role_filter)
    if query:
        sql += " AND (full_name LIKE ? OR email LIKE ?)"
        params.extend([f"%{query}%", f"%{query}%"])
    sql += " ORDER BY role, full_name LIMIT 200"
    return jsonify({"ok": True, "users": [dict(r) for r in g.db.execute(sql, params).fetchall()]})


@admin_bp.patch("/api/admin/users/<int:user_id>/status")
@roles_required("admin")
def set_user_status(user_id: int):
    active = body().get("is_active")
    if not isinstance(active, bool):
        return api_error("is_active must be true or false.")
    cur = g.db.execute(
        "UPDATE users SET is_active = ? WHERE id = ? AND role != 'admin'",
        (int(active), user_id),
    )
    g.db.commit()
    if cur.rowcount == 0:
        return api_error("User not found or the administrator account cannot be modified.", 404)
    audit("user_status_changed", "user", user_id, str(active))
    return jsonify({"ok": True})


@admin_bp.get("/api/admin/examiners")
@roles_required("admin")
def examiners_list():
    rows = [
        dict(r)
        for r in g.db.execute(
            """
            SELECT u.id, u.full_name, u.email, u.is_active, p.department, p.designation
            FROM users u
            LEFT JOIN examiner_profiles p ON p.user_id = u.id
            WHERE u.role = 'examiner'
            ORDER BY u.full_name
            """
        ).fetchall()
    ]
    return jsonify({"ok": True, "examiners": rows})


@admin_bp.post("/api/admin/examiners")
@roles_required("admin")
def create_examiner():
    d = body()
    name = str(d.get("full_name", "")).strip()
    email = str(d.get("email", "")).strip().lower()
    password = str(d.get("password", ""))
    department = str(d.get("department", "")).strip() or None
    designation = str(d.get("designation", "")).strip() or None
    if len(name) < 2 or "@" not in email or len(password) < 8:
        return api_error("Name, valid email, and password of at least 8 characters are required.")
    try:
        cur = g.db.execute(
            "INSERT INTO users (email, password_hash, role, full_name) VALUES (?, ?, 'examiner', ?)",
            (email, generate_password_hash(password), name),
        )
        user_id = cur.lastrowid
        g.db.execute(
            "INSERT INTO examiner_profiles (user_id, department, designation) VALUES (?, ?, ?)",
            (user_id, department, designation),
        )
        g.db.commit()
    except sqlite3.IntegrityError:
        g.db.rollback()
        return api_error("An account with that email already exists.", 409)
    audit("examiner_created", "user", user_id)
    return jsonify({"ok": True, "user": get_public_user(user_id)}), 201


@admin_bp.post("/api/admin/courses")
@roles_required("admin")
def course_create():
    d = body()
    code = str(d.get("code", "")).strip().upper()
    name = str(d.get("name", "")).strip()
    if not code or not name:
        return api_error("Course code and name are required.")
    try:
        cur = g.db.execute(
            "INSERT INTO courses (code, name, description, status) VALUES (?, ?, ?, ?)",
            (code, name, str(d.get("description", "")).strip(), d.get("status", "Active")),
        )
        g.db.commit()
    except sqlite3.IntegrityError:
        return api_error("Course code already exists.")
    cache_clear("courses:")
    cache_clear("exams:")
    audit("course_created", "course", cur.lastrowid, code)
    return jsonify({"ok": True, "id": cur.lastrowid}), 201


@admin_bp.put("/api/admin/courses/<int:course_id>")
@roles_required("admin")
def course_update(course_id: int):
    d = body()
    code = str(d.get("code", "")).strip().upper()
    name = str(d.get("name", "")).strip()
    if not code or not name:
        return api_error("Course code and name are required.")
    try:
        cur = g.db.execute(
            "UPDATE courses SET code = ?, name = ?, description = ?, status = ? WHERE id = ?",
            (code, name, d.get("description", ""), d.get("status", "Active"), course_id),
        )
        g.db.commit()
    except sqlite3.IntegrityError:
        return api_error("Course code already exists.")
    if not cur.rowcount:
        return api_error("Course not found.", 404)
    cache_clear("courses:")
    cache_clear("exams:")
    audit("course_updated", "course", course_id, code)
    return jsonify({"ok": True})


@admin_bp.delete("/api/admin/courses/<int:course_id>")
@roles_required("admin")
def course_delete(course_id: int):
    if g.db.execute("SELECT 1 FROM examinations WHERE course_id = ?", (course_id,)).fetchone():
        return api_error("Course has examinations; deactivate it instead.")
    cur = g.db.execute("DELETE FROM courses WHERE id = ?", (course_id,))
    g.db.commit()
    if not cur.rowcount:
        return api_error("Course not found.", 404)
    cache_clear("courses:")
    cache_clear("exams:")
    audit("course_deleted", "course", course_id)
    return jsonify({"ok": True})


@admin_bp.post("/api/admin/examinations")
@roles_required("admin")
def examination_create():
    d = body()
    required = ["course_id", "name", "exam_type", "duration_minutes", "max_marks"]
    if any(d.get(k) in (None, "") for k in required):
        return api_error("Course, name, type, duration and maximum marks are required.")
    try:
        cur = g.db.execute(
            """
            INSERT INTO examinations (
                course_id, name, exam_type, duration_minutes, max_marks, instructions,
                slot_creation_start, slot_creation_end, booking_start, booking_end, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(d["course_id"]),
                str(d["name"]).strip(),
                d["exam_type"],
                int(d["duration_minutes"]),
                float(d["max_marks"]),
                d.get("instructions", ""),
                d.get("slot_creation_start"),
                d.get("slot_creation_end"),
                d.get("booking_start"),
                d.get("booking_end"),
                d.get("status", "Draft"),
            ),
        )
        exam_id = cur.lastrowid
        for eid in d.get("examiner_ids", []):
            g.db.execute(
                "INSERT OR IGNORE INTO examiner_assignments (examination_id, examiner_id) SELECT ?, id FROM users WHERE id = ? AND role = 'examiner'",
                (exam_id, int(eid)),
            )
        g.db.commit()
    except (ValueError, sqlite3.IntegrityError):
        return api_error("Invalid examination details or course.")
    cache_clear("exams:")
    audit("examination_created", "examination", exam_id)
    return jsonify({"ok": True, "id": exam_id}), 201


@admin_bp.get("/api/admin/examinations/<int:exam_id>/assignments")
@roles_required("admin")
def examination_assignments(exam_id: int):
    if not get_exam(exam_id):
        return api_error("Examination not found.", 404)
    rows = [
        r["examiner_id"]
        for r in g.db.execute(
            "SELECT examiner_id FROM examiner_assignments WHERE examination_id = ?", (exam_id,)
        ).fetchall()
    ]
    return jsonify({"ok": True, "examiner_ids": rows})


@admin_bp.put("/api/admin/examinations/<int:exam_id>")
@roles_required("admin")
def examination_update(exam_id: int):
    d = body()
    allowed = [
        "course_id", "name", "exam_type", "duration_minutes", "max_marks",
        "instructions", "slot_creation_start", "slot_creation_end",
        "booking_start", "booking_end", "status",
    ]
    old = get_exam(exam_id)
    if not old:
        return api_error("Examination not found.", 404)
    vals = {k: d.get(k, old[k]) for k in allowed}
    try:
        g.db.execute(
            """
            UPDATE examinations
            SET course_id=?, name=?, exam_type=?, duration_minutes=?, max_marks=?,
                instructions=?, slot_creation_start=?, slot_creation_end=?,
                booking_start=?, booking_end=?, status=?
            WHERE id=?
            """,
            tuple(vals[k] for k in allowed) + (exam_id,),
        )
        if "examiner_ids" in d:
            g.db.execute("DELETE FROM examiner_assignments WHERE examination_id = ?", (exam_id,))
            for eid in d["examiner_ids"]:
                g.db.execute(
                    "INSERT OR IGNORE INTO examiner_assignments (examination_id, examiner_id) SELECT ?, id FROM users WHERE id = ? AND role = 'examiner'",
                    (exam_id, int(eid)),
                )
        g.db.commit()
    except (ValueError, sqlite3.IntegrityError):
        return api_error("Invalid examination update.")
    cache_clear("exams:")
    audit("examination_updated", "examination", exam_id)
    return jsonify({"ok": True})


@admin_bp.delete("/api/admin/examinations/<int:exam_id>")
@roles_required("admin")
def examination_delete(exam_id: int):
    if g.db.execute(
        "SELECT 1 FROM bookings b JOIN exam_slots s ON s.id = b.slot_id WHERE s.examination_id = ?",
        (exam_id,),
    ).fetchone():
        return api_error("Examination has booking history and cannot be deleted.")
    cur = g.db.execute("DELETE FROM examinations WHERE id = ?", (exam_id,))
    g.db.commit()
    if not cur.rowcount:
        return api_error("Examination not found.", 404)
    cache_clear("exams:")
    audit("examination_deleted", "examination", exam_id)
    return jsonify({"ok": True})


@admin_bp.post("/api/admin/examinations/<int:exam_id>/timeline-action")
@roles_required("admin")
def timeline_action(exam_id: int):
    status = body().get("status")
    if status not in ("Draft", "Slot Creation", "Booking Open", "Closed", "Completed"):
        return api_error("Invalid examination status.")
    if not get_exam(exam_id):
        return api_error("Examination not found.", 404)
    if status == "Booking Open" and not g.db.execute(
        "SELECT 1 FROM exam_slots WHERE examination_id = ? AND status IN ('Available','Full')",
        (exam_id,),
    ).fetchone():
        return api_error("Create at least one slot before opening booking.")
    g.db.execute("UPDATE examinations SET status = ? WHERE id = ?", (status, exam_id))
    g.db.commit()
    cache_clear("exams:")
    cache_clear("slots:")
    audit("timeline_changed", "examination", exam_id, status)
    return jsonify({"ok": True})


@admin_bp.post("/api/admin/examinations/<int:exam_id>/publish")
@roles_required("admin")
def publish_results(exam_id: int):
    if not get_exam(exam_id):
        return api_error("Examination not found.", 404)
    pending = g.db.execute(
        """
        SELECT COUNT(*) n FROM bookings b
        JOIN exam_slots s ON s.id = b.slot_id
        LEFT JOIN evaluations v ON v.booking_id = b.id
        WHERE s.examination_id = ? AND b.status = 'Booked' AND (v.id IS NULL OR v.status != 'Submitted')
        """,
        (exam_id,),
    ).fetchone()["n"]
    if pending:
        return api_error(f"{pending} booked student(s) still have pending evaluations.")
    g.db.execute(
        "INSERT OR IGNORE INTO result_publications (examination_id, published_by) VALUES (?, ?)",
        (exam_id, session["user_id"]),
    )
    g.db.execute("UPDATE examinations SET results_published = 1, status = 'Completed' WHERE id = ?", (exam_id,))
    g.db.commit()
    cache_clear("exams:")
    audit("results_published", "examination", exam_id)
    return jsonify({"ok": True})


@admin_bp.post("/api/admin/examinations/<int:exam_id>/rubrics")
@roles_required("admin")
def rubric_create(exam_id: int):
    d = body()
    name = str(d.get("criterion_name", "")).strip()
    try:
        marks = float(d.get("max_marks", 0))
        weight = float(d.get("weightage", 1))
    except (ValueError, TypeError):
        return api_error("Marks and weightage must be numeric.")
    exam = get_exam(exam_id)
    if not name or marks <= 0 or weight <= 0 or not exam:
        return api_error("Valid criterion, marks, weightage and examination are required.")
    current = g.db.execute("SELECT COALESCE(SUM(max_marks), 0) FROM rubrics WHERE examination_id = ?", (exam_id,)).fetchone()[0]
    if current + marks > exam["max_marks"]:
        return api_error("The total rubric marks cannot exceed the examination maximum marks.")
    cur = g.db.execute(
        "INSERT INTO rubrics (examination_id, criterion_name, max_marks, weightage, description) VALUES (?, ?, ?, ?, ?)",
        (exam_id, name, marks, weight, d.get("description", "")),
    )
    g.db.commit()
    cache_clear("rubrics:")
    audit("rubric_created", "rubric", cur.lastrowid)
    return jsonify({"ok": True, "id": cur.lastrowid}), 201


@admin_bp.put("/api/admin/rubrics/<int:rubric_id>")
@roles_required("admin")
def rubric_update(rubric_id: int):
    d = body()
    cur = g.db.execute(
        "UPDATE rubrics SET criterion_name=?, max_marks=?, weightage=?, description=? WHERE id=?",
        (
            str(d.get("criterion_name", "")).strip(),
            float(d.get("max_marks", 0)),
            float(d.get("weightage", 1)),
            d.get("description", ""),
            rubric_id,
        ),
    )
    g.db.commit()
    if not cur.rowcount:
        return api_error("Rubric not found.", 404)
    cache_clear("rubrics:")
    return jsonify({"ok": True})


@admin_bp.delete("/api/admin/rubrics/<int:rubric_id>")
@roles_required("admin")
def rubric_delete(rubric_id: int):
    if g.db.execute("SELECT 1 FROM evaluation_scores WHERE rubric_id = ?", (rubric_id,)).fetchone():
        return api_error("Rubric is already used in an evaluation.")
    cur = g.db.execute("DELETE FROM rubrics WHERE id = ?", (rubric_id,))
    g.db.commit()
    if not cur.rowcount:
        return api_error("Rubric not found.", 404)
    cache_clear("rubrics:")
    return jsonify({"ok": True})


@admin_bp.post("/api/admin/bookings/<int:booking_id>/reschedule")
@roles_required("admin")
def admin_reschedule(booking_id: int):
    target = g.db.execute(
        "SELECT * FROM exam_slots WHERE id = ? AND status = 'Available' AND available_seats > 0",
        (body().get("slot_id"),),
    ).fetchone()
    old = g.db.execute(
        "SELECT b.*, s.examination_id AS old_exam FROM bookings b JOIN exam_slots s ON s.id = b.slot_id WHERE b.id = ? AND b.status = 'Booked'",
        (booking_id,),
    ).fetchone()
    if not old or not target or target["examination_id"] != old["old_exam"]:
        return api_error("Booking or compatible target slot not found.")
    if g.db.execute(
        "SELECT 1 FROM bookings WHERE student_id = ? AND slot_id = ? AND status = 'Booked'",
        (old["student_id"], target["id"]),
    ).fetchone():
        return api_error("Student already has this slot.")

    g.db.execute("BEGIN IMMEDIATE")
    reserved = g.db.execute(
        """
        UPDATE exam_slots
        SET available_seats = available_seats - 1,
            status = CASE WHEN available_seats - 1 = 0 THEN 'Full' ELSE 'Available' END
        WHERE id = ? AND status = 'Available' AND available_seats > 0
        """,
        (target["id"],),
    ).rowcount
    if not reserved:
        g.db.rollback()
        return api_error("The target slot is no longer available.")

    g.db.execute("UPDATE exam_slots SET available_seats = available_seats + 1, status = 'Available' WHERE id = ?", (old["slot_id"],))
    g.db.execute("UPDATE bookings SET slot_id = ? WHERE id = ?", (target["id"], booking_id))
    g.db.execute("UPDATE evaluations SET examiner_id = ? WHERE booking_id = ?", (target["examiner_id"], booking_id))
    g.db.commit()
    cache_clear("slots:")
    audit("booking_rescheduled", "booking", booking_id)
    return jsonify({"ok": True})


@admin_bp.post("/api/admin/bookings/<int:booking_id>/reassign")
@roles_required("admin")
def admin_reassign(booking_id: int):
    examiner_id = body().get("examiner_id")
    b = g.db.execute(
        "SELECT b.*, s.examination_id FROM bookings b JOIN exam_slots s ON s.id = b.slot_id WHERE b.id = ? AND b.status = 'Booked'",
        (booking_id,),
    ).fetchone()
    if not b or not is_examiner_assigned(b["examination_id"], examiner_id):
        return api_error("Booking or assigned examiner not found.")
    g.db.execute("UPDATE exam_slots SET examiner_id = ? WHERE id = (SELECT slot_id FROM bookings WHERE id = ?)", (examiner_id, booking_id))
    g.db.execute("UPDATE evaluations SET examiner_id = ? WHERE booking_id = ?", (examiner_id, booking_id))
    g.db.commit()
    cache_clear("slots:")
    audit("examiner_reassigned", "booking", booking_id, str(examiner_id))
    return jsonify({"ok": True})


@admin_bp.get("/api/admin/reports/summary")
@roles_required("admin")
def reports_summary():
    def count(sql):
        return g.db.execute(sql).fetchone()[0]

    stats = {
        "courses": count("SELECT COUNT(*) FROM courses"),
        "examinations": count("SELECT COUNT(*) FROM examinations"),
        "students": count("SELECT COUNT(*) FROM users WHERE role = 'student'"),
        "examiners": count("SELECT COUNT(*) FROM users WHERE role = 'examiner'"),
        "slots": count("SELECT COUNT(*) FROM exam_slots"),
        "bookings": count("SELECT COUNT(*) FROM bookings WHERE status = 'Booked'"),
        "evaluated": count("SELECT COUNT(*) FROM evaluations WHERE status = 'Submitted'"),
        "pending_evaluations": count("SELECT COUNT(*) FROM evaluations WHERE status = 'Pending'"),
    }
    active = [
        dict(r)
        for r in g.db.execute(
            """
            SELECT u.full_name, COUNT(b.id) AS completed
            FROM users u
            JOIN exam_slots s ON s.examiner_id = u.id
            JOIN bookings b ON b.slot_id = s.id AND b.status = 'Completed'
            WHERE u.role = 'examiner'
            GROUP BY u.id ORDER BY completed DESC LIMIT 5
            """
        ).fetchall()
    ]
    return jsonify({"ok": True, "stats": stats, "active_examiners": active})


@admin_bp.get("/api/admin/audit")
@roles_required("admin")
def audit_history():
    rows = g.db.execute(
        """
        SELECT a.id, a.action, a.entity_type, a.entity_id, a.details, a.created_at, u.full_name AS actor
        FROM audit_logs a LEFT JOIN users u ON u.id = a.actor_id
        ORDER BY a.id DESC LIMIT 100
        """
    ).fetchall()
    return jsonify({"ok": True, "logs": [dict(r) for r in rows]})
