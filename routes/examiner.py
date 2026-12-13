from flask import Blueprint, g, jsonify, session
from cache_store import cache_clear
from security import api_error, audit, body, get_exam, is_examiner_assigned, roles_required

examiner_bp = Blueprint("examiner", __name__)


@examiner_bp.post("/api/examiner/slots")
@roles_required("examiner")
def slot_create():
    d = body()
    eid = d.get("examination_id")
    exam = get_exam(int(eid)) if str(eid or "").isdigit() else None
    if not exam or not is_examiner_assigned(int(eid), session["user_id"]):
        return api_error("You are not assigned to this examination.", 403)
    if exam["status"] != "Slot Creation":
        return api_error("Slot creation is not currently open.")
    if exam["slot_creation_start"] and g.db.execute("SELECT datetime(?) > datetime('now','localtime')", (exam["slot_creation_start"],)).fetchone()[0]:
        return api_error("Slot creation period has not started.")
    if exam["slot_creation_end"] and g.db.execute("SELECT datetime(?) < datetime('now','localtime')", (exam["slot_creation_end"],)).fetchone()[0]:
        return api_error("Slot creation period has ended.")

    date, start, end = d.get("exam_date"), d.get("start_time"), d.get("end_time")
    try:
        cap = int(d.get("max_capacity", 1))
    except (ValueError, TypeError):
        cap = 0
    if not date or not start or not end or end <= start or cap < 1:
        return api_error("Enter a valid date, time range and positive capacity.")

    conflict = g.db.execute(
        "SELECT 1 FROM exam_slots WHERE examiner_id = ? AND exam_date = ? AND status != 'Cancelled' AND start_time < ? AND end_time > ?",
        (session["user_id"], date, end, start),
    ).fetchone()
    if conflict:
        return api_error("This overlaps another slot in your schedule.")

    cur = g.db.execute(
        """
        INSERT INTO exam_slots (examination_id, examiner_id, exam_date, start_time, end_time, max_capacity, available_seats, meeting_link)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (int(eid), session["user_id"], date, start, end, cap, cap, d.get("meeting_link", "")),
    )
    g.db.commit()
    cache_clear("slots:")
    audit("slot_created", "slot", cur.lastrowid)
    return jsonify({"ok": True, "id": cur.lastrowid}), 201


@examiner_bp.put("/api/examiner/slots/<int:slot_id>")
@roles_required("examiner")
def slot_update(slot_id: int):
    s = g.db.execute("SELECT * FROM exam_slots WHERE id = ? AND examiner_id = ?", (slot_id, session["user_id"])).fetchone()
    if not s:
        return api_error("Slot not found.", 404)
    ex = get_exam(s["examination_id"])
    if ex["status"] != "Slot Creation" or g.db.execute("SELECT 1 FROM bookings WHERE slot_id = ? AND status = 'Booked'", (slot_id,)).fetchone():
        return api_error("Slots cannot be changed after booking begins or a booking exists.")

    d = body()
    date = d.get("exam_date", s["exam_date"])
    start = d.get("start_time", s["start_time"])
    end = d.get("end_time", s["end_time"])
    cap = int(d.get("max_capacity", s["max_capacity"]))
    if end <= start or cap < 1:
        return api_error("Invalid slot time or capacity.")

    conflict = g.db.execute(
        "SELECT 1 FROM exam_slots WHERE examiner_id = ? AND exam_date = ? AND id != ? AND status != 'Cancelled' AND start_time < ? AND end_time > ?",
        (session["user_id"], date, slot_id, end, start),
    ).fetchone()
    if conflict:
        return api_error("This overlaps another slot in your schedule.")

    g.db.execute(
        "UPDATE exam_slots SET exam_date=?, start_time=?, end_time=?, max_capacity=?, available_seats=?, meeting_link=? WHERE id=?",
        (date, start, end, cap, cap, d.get("meeting_link", s["meeting_link"]), slot_id),
    )
    g.db.commit()
    cache_clear("slots:")
    return jsonify({"ok": True})


@examiner_bp.delete("/api/examiner/slots/<int:slot_id>")
@roles_required("examiner")
def slot_delete(slot_id: int):
    s = g.db.execute("SELECT * FROM exam_slots WHERE id = ? AND examiner_id = ?", (slot_id, session["user_id"])).fetchone()
    if not s:
        return api_error("Slot not found.", 404)
    if get_exam(s["examination_id"])["status"] != "Slot Creation" or g.db.execute("SELECT 1 FROM bookings WHERE slot_id = ? AND status = 'Booked'", (slot_id,)).fetchone():
        return api_error("This slot can no longer be deleted.")
    g.db.execute("UPDATE exam_slots SET status = 'Cancelled', available_seats = 0 WHERE id = ?", (slot_id,))
    g.db.commit()
    cache_clear("slots:")
    return jsonify({"ok": True})


@examiner_bp.get("/api/examiner/evaluations")
@roles_required("examiner")
def examiner_evaluations():
    rows = [
        dict(r)
        for r in g.db.execute(
            """
            SELECT b.id AS booking_id, st.full_name AS student_name, st.email,
                   e.id AS examination_id, e.name AS examination_name, e.max_marks,
                   s.exam_date, s.start_time, ev.id AS evaluation_id, ev.total_marks, ev.remarks, ev.status
            FROM bookings b
            JOIN exam_slots s ON s.id = b.slot_id
            JOIN examinations e ON e.id = s.examination_id
            JOIN users st ON st.id = b.student_id
            JOIN evaluations ev ON ev.booking_id = b.id
            WHERE s.examiner_id = ? AND b.status = 'Booked'
            ORDER BY s.exam_date, s.start_time
            """,
            (session["user_id"],),
        ).fetchall()
    ]
    return jsonify({"ok": True, "evaluations": rows})


@examiner_bp.post("/api/examiner/evaluations/<int:booking_id>")
@roles_required("examiner")
def evaluation_submit(booking_id: int):
    d = body()
    b = g.db.execute(
        """
        SELECT b.*, s.examiner_id, s.examination_id, e.max_marks, e.results_published
        FROM bookings b
        JOIN exam_slots s ON s.id = b.slot_id
        JOIN examinations e ON e.id = s.examination_id
        WHERE b.id = ?
        """,
        (booking_id,),
    ).fetchone()
    if not b or b["examiner_id"] != session["user_id"] or b["status"] != "Booked":
        return api_error("You cannot evaluate this booking.", 403)
    if b["results_published"]:
        return api_error("Results are already published; evaluation is locked.")

    rubric_rows = g.db.execute("SELECT * FROM rubrics WHERE examination_id = ?", (b["examination_id"],)).fetchall()
    scores = d.get("scores", {})
    total = 0.0

    if rubric_rows:
        for r in rubric_rows:
            try:
                mark = float(scores.get(str(r["id"]), -1))
            except (ValueError, TypeError):
                mark = -1
            if mark < 0 or mark > r["max_marks"]:
                return api_error(f"Marks for {r['criterion_name']} must be between 0 and {r['max_marks']}.")
            total += mark
    else:
        try:
            total = float(d.get("total_marks", -1))
        except (ValueError, TypeError):
            total = -1

    if total < 0 or total > b["max_marks"]:
        return api_error(f"Total marks must be between 0 and {b['max_marks']}.")

    ev = g.db.execute("SELECT id FROM evaluations WHERE booking_id = ?", (booking_id,)).fetchone()
    if not ev:
        cur = g.db.execute(
            "INSERT INTO evaluations (booking_id, student_id, examiner_id, status) VALUES (?, ?, ?, 'Pending')",
            (booking_id, b["student_id"], session["user_id"]),
        )
        ev = {"id": cur.lastrowid}

    g.db.execute(
        "UPDATE evaluations SET total_marks = ?, remarks = ?, evaluated_at = CURRENT_TIMESTAMP, status = 'Submitted' WHERE id = ?",
        (total, d.get("remarks", ""), ev["id"]),
    )
    if rubric_rows:
        g.db.execute("DELETE FROM evaluation_scores WHERE evaluation_id = ?", (ev["id"],))
        for r in rubric_rows:
            g.db.execute(
                "INSERT INTO evaluation_scores (evaluation_id, rubric_id, marks_awarded) VALUES (?, ?, ?)",
                (ev["id"], r["id"], float(scores[str(r["id"])])),
            )
    g.db.commit()
    audit("evaluation_submitted", "evaluation", ev["id"])
    return jsonify({"ok": True, "total_marks": total})


@examiner_bp.post("/api/examiner/bookings/<int:booking_id>/complete")
@roles_required("examiner")
def examiner_complete_booking(booking_id: int):
    row = g.db.execute(
        """
        SELECT b.id, b.slot_id FROM bookings b
        JOIN exam_slots s ON s.id = b.slot_id
        WHERE b.id = ? AND s.examiner_id = ? AND b.status = 'Booked'
        """,
        (booking_id, session["user_id"]),
    ).fetchone()
    if not row:
        return api_error("Booking not found in your slots.", 404)
    ev = g.db.execute("SELECT status FROM evaluations WHERE booking_id = ?", (booking_id,)).fetchone()
    if not ev or ev["status"] != "Submitted":
        return api_error("Submit the evaluation before completing this booking.")
    g.db.execute("UPDATE bookings SET status = 'Completed', completed_at = CURRENT_TIMESTAMP WHERE id = ?", (booking_id,))
    remaining = g.db.execute("SELECT COUNT(*) FROM bookings WHERE slot_id = ? AND status = 'Booked'", (row["slot_id"],)).fetchone()[0]
    if remaining == 0:
        g.db.execute("UPDATE exam_slots SET status = 'Completed' WHERE id = ?", (row["slot_id"],))
    g.db.commit()
    cache_clear("slots:")
    audit("booking_completed", "booking", booking_id)
    return jsonify({"ok": True})


@examiner_bp.post("/api/examiner/examinations/<int:exam_id>/complete")
@roles_required("examiner")
def examiner_complete_examination(exam_id: int):
    if not is_examiner_assigned(exam_id, session["user_id"]):
        return api_error("You are not assigned to this examination.", 403)
    pending = g.db.execute(
        """
        SELECT COUNT(*) FROM bookings b
        JOIN exam_slots s ON s.id = b.slot_id
        LEFT JOIN evaluations v ON v.booking_id = b.id
        WHERE s.examination_id = ? AND b.status = 'Booked' AND (v.id IS NULL OR v.status != 'Submitted')
        """,
        (exam_id,),
    ).fetchone()[0]
    if pending:
        return api_error(f"{pending} booking(s) still need evaluation.")
    g.db.execute("UPDATE examinations SET status = 'Completed' WHERE id = ?", (exam_id,))
    g.db.commit()
    cache_clear("exams:")
    audit("examiner_marked_exam_completed", "examination", exam_id)
    return jsonify({"ok": True})
