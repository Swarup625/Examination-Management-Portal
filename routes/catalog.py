from flask import Blueprint, g, jsonify, request, session
from cache_store import cache_get, cache_set
from security import api_error, get_exam, login_required, roles_required

catalog_bp = Blueprint("catalog", __name__)


@catalog_bp.get("/api/courses")
@login_required
def courses_list():
    cached = cache_get("courses:all")
    if cached is not None:
        return jsonify({"ok": True, "courses": cached})
    rows = [dict(r) for r in g.db.execute("SELECT * FROM courses ORDER BY code").fetchall()]
    cache_set("courses:all", rows, 90)
    return jsonify({"ok": True, "courses": rows})


@catalog_bp.get("/api/examinations")
@login_required
def examinations_list():
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip()
    exam_type = request.args.get("exam_type", "").strip()
    cache_key = f"exams:{g.current_user['role']}:{session.get('user_id')}:{q}:{status}:{exam_type}"

    cached = cache_get(cache_key)
    if cached is not None:
        return jsonify({"ok": True, "examinations": cached})

    params = []
    sql = """
        SELECT e.*, c.code AS course_code, c.name AS course_name
        FROM examinations e
        JOIN courses c ON c.id = e.course_id
        WHERE 1=1
    """
    if g.current_user["role"] == "examiner":
        sql += " AND EXISTS(SELECT 1 FROM examiner_assignments a WHERE a.examination_id = e.id AND a.examiner_id = ?)"
        params.append(session["user_id"])
    elif g.current_user["role"] == "student":
        sql += " AND e.status IN ('Slot Creation','Booking Open','Closed','Completed')"

    if q:
        sql += " AND (e.name LIKE ? OR c.code LIKE ? OR c.name LIKE ?)"
        params.extend([f"%{q}%"] * 3)
    if status:
        sql += " AND e.status = ?"
        params.append(status)
    if exam_type:
        sql += " AND e.exam_type = ?"
        params.append(exam_type)

    sql += " ORDER BY e.id DESC"
    rows = [dict(r) for r in g.db.execute(sql, params).fetchall()]
    cache_set(cache_key, rows, 45)
    return jsonify({"ok": True, "examinations": rows})


@catalog_bp.get("/api/examinations/<int:exam_id>/rubrics")
@login_required
def rubrics_list(exam_id: int):
    cached = cache_get(f"rubrics:{exam_id}")
    if cached is not None:
        return jsonify({"ok": True, "rubrics": cached})
    if not get_exam(exam_id):
        return api_error("Examination not found.", 404)
    rows = [dict(r) for r in g.db.execute("SELECT * FROM rubrics WHERE examination_id = ? ORDER BY id", (exam_id,)).fetchall()]
    cache_set(f"rubrics:{exam_id}", rows, 120)
    return jsonify({"ok": True, "rubrics": rows})


@catalog_bp.get("/api/slots")
@login_required
def slots_list():
    exam_id = request.args.get("examination_id")
    cache_key = f"slots:{g.current_user['role']}:{session.get('user_id')}:{exam_id or ''}"
    cached = cache_get(cache_key)
    if cached is not None:
        return jsonify({"ok": True, "slots": cached})

    params = []
    sql = """
        SELECT s.*, e.name AS examination_name, e.status AS examination_status, u.full_name AS examiner_name
        FROM exam_slots s
        JOIN examinations e ON e.id = s.examination_id
        JOIN users u ON u.id = s.examiner_id
        WHERE 1=1
    """
    if exam_id:
        sql += " AND s.examination_id = ?"
        params.append(exam_id)
    if g.current_user["role"] == "examiner":
        sql += " AND s.examiner_id = ?"
        params.append(session["user_id"])
    elif g.current_user["role"] == "student":
        sql += " AND s.status = 'Available' AND s.available_seats > 0 AND e.status = 'Booking Open'"

    sql += " ORDER BY s.exam_date, s.start_time"
    rows = [dict(r) for r in g.db.execute(sql, params).fetchall()]
    cache_set(cache_key, rows, 25)
    return jsonify({"ok": True, "slots": rows})


@catalog_bp.get("/api/bookings")
@roles_required("admin", "examiner", "student")
def bookings_list():
    sql = """
        SELECT b.id AS booking_id, b.status AS booking_status, b.booked_at,
               s.id AS slot_id, s.exam_date, s.start_time, s.end_time,
               e.id AS examination_id, e.name AS examination_name, c.code AS course_code,
               st.full_name AS student_name, st.id AS student_id,
               ex.full_name AS examiner_name,
               ev.total_marks, ev.remarks, ev.status AS evaluation_status
        FROM bookings b
        JOIN exam_slots s ON s.id = b.slot_id
        JOIN examinations e ON e.id = s.examination_id
        JOIN courses c ON c.id = e.course_id
        JOIN users st ON st.id = b.student_id
        JOIN users ex ON ex.id = s.examiner_id
        LEFT JOIN evaluations ev ON ev.booking_id = b.id
        WHERE 1=1
    """
    params = []
    if g.current_user["role"] == "student":
        sql += " AND b.student_id = ?"
        params.append(session["user_id"])
    elif g.current_user["role"] == "examiner":
        sql += " AND s.examiner_id = ?"
        params.append(session["user_id"])

    if request.args.get("q"):
        sql += " AND (st.full_name LIKE ? OR e.name LIKE ?)"
        params.extend([f"%{request.args['q']}%"] * 2)

    sql += " ORDER BY s.exam_date DESC, s.start_time"
    return jsonify({"ok": True, "bookings": [dict(r) for r in g.db.execute(sql, params).fetchall()]})
