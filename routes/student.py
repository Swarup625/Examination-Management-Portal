import os
import sqlite3
from flask import Blueprint, g, jsonify, send_file, session
from cache_store import cache_clear
from security import api_error, audit, body, roles_required

student_bp = Blueprint("student", __name__)


@student_bp.post("/api/student/bookings")
@roles_required("student")
def booking_create():
    sid = body().get("slot_id")
    slot = g.db.execute(
        """
        SELECT s.*, e.status AS exam_status, e.booking_start, e.booking_end, e.id AS exam_id, e.name AS exam_name
        FROM exam_slots s
        JOIN examinations e ON e.id = s.examination_id
        WHERE s.id = ?
        """,
        (sid,),
    ).fetchone()
    if not slot or slot["status"] != "Available" or slot["available_seats"] < 1:
        return api_error("This slot is no longer available.")
    if slot["exam_status"] != "Booking Open":
        return api_error("Booking is not open for this examination.")
    if slot["booking_start"] and g.db.execute("SELECT datetime('now','localtime') < datetime(?)", (slot["booking_start"],)).fetchone()[0]:
        return api_error("Booking period has not started.")
    if slot["booking_end"] and g.db.execute("SELECT datetime('now','localtime') > datetime(?)", (slot["booking_end"],)).fetchone()[0]:
        return api_error("Booking deadline has passed.")

    try:
        g.db.execute("BEGIN IMMEDIATE")
        duplicate = g.db.execute(
            """
            SELECT 1 FROM bookings b JOIN exam_slots sx ON sx.id = b.slot_id
            WHERE b.student_id = ? AND sx.examination_id = ? AND b.status = 'Booked'
            """,
            (session["user_id"], slot["exam_id"]),
        ).fetchone()
        if duplicate:
            g.db.rollback()
            return api_error("You already have a booking for this examination.")

        changed = g.db.execute(
            """
            UPDATE exam_slots
            SET available_seats = available_seats - 1,
                status = CASE WHEN available_seats - 1 = 0 THEN 'Full' ELSE 'Available' END
            WHERE id = ? AND status = 'Available' AND available_seats > 0
            """,
            (sid,),
        ).rowcount
        if not changed:
            g.db.rollback()
            return api_error("This slot has just been booked by someone else.")

        cur = g.db.execute(
            "INSERT INTO bookings (student_id, slot_id, status) VALUES (?, ?, 'Booked')",
            (session["user_id"], sid),
        )
        g.db.execute(
            "INSERT INTO evaluations (booking_id, student_id, examiner_id, status) VALUES (?, ?, ?, 'Pending')",
            (cur.lastrowid, session["user_id"], slot["examiner_id"]),
        )
        g.db.execute(
            "INSERT INTO notifications (user_id, title, message) VALUES (?, ?, ?)",
            (session["user_id"], "Booking confirmed", f"Your {slot['exam_name']} booking is confirmed."),
        )
        g.db.commit()
    except sqlite3.IntegrityError:
        g.db.rollback()
        return api_error("A booking already exists for this examination.")

    cache_clear("slots:")
    audit("booking_created", "booking", cur.lastrowid)
    return jsonify({"ok": True, "booking_id": cur.lastrowid}), 201


@student_bp.post("/api/student/bookings/<int:booking_id>/cancel")
@roles_required("student")
def booking_cancel(booking_id: int):
    b = g.db.execute(
        """
        SELECT b.*, s.id AS slot_id, s.examination_id, e.booking_end
        FROM bookings b
        JOIN exam_slots s ON s.id = b.slot_id
        JOIN examinations e ON e.id = s.examination_id
        WHERE b.id = ? AND b.student_id = ?
        """,
        (booking_id, session["user_id"]),
    ).fetchone()
    if not b or b["status"] != "Booked":
        return api_error("Active booking not found.", 404)

    g.db.execute("BEGIN IMMEDIATE")
    current = g.db.execute("SELECT status FROM bookings WHERE id = ? AND student_id = ?", (booking_id, session["user_id"])).fetchone()
    if not current or current["status"] != "Booked":
        g.db.rollback()
        return api_error("Booking is no longer active.")
    if b["booking_end"] and g.db.execute("SELECT datetime('now','localtime') > datetime(?)", (b["booking_end"],)).fetchone()[0]:
        g.db.rollback()
        return api_error("Cancellation deadline has passed.")

    g.db.execute("UPDATE bookings SET status = 'Cancelled' WHERE id = ? AND status = 'Booked'", (booking_id,))
    g.db.execute("UPDATE exam_slots SET available_seats = MIN(max_capacity, available_seats + 1), status = 'Available' WHERE id = ? AND status != 'Cancelled'", (b["slot_id"],))
    g.db.commit()
    cache_clear("slots:")
    audit("booking_cancelled", "booking", booking_id)
    return jsonify({"ok": True})


@student_bp.get("/api/student/results")
@roles_required("student")
def student_results():
    rows = [
        dict(r)
        for r in g.db.execute(
            """
            SELECT e.name AS examination_name, c.code AS course_code, s.exam_date,
                   ex.full_name AS examiner_name, v.total_marks, v.remarks, v.evaluated_at
            FROM evaluations v
            JOIN bookings b ON b.id = v.booking_id
            JOIN exam_slots s ON s.id = b.slot_id
            JOIN examinations e ON e.id = s.examination_id
            JOIN courses c ON c.id = e.course_id
            JOIN users ex ON ex.id = v.examiner_id
            WHERE v.student_id = ? AND v.status = 'Submitted' AND e.results_published = 1
            ORDER BY s.exam_date DESC
            """,
            (session["user_id"],),
        ).fetchall()
    ]
    return jsonify({"ok": True, "results": rows})


@student_bp.post("/api/student/exports")
@roles_required("student")
def export_history():
    try:
        from tasks import export_student_history
        job = export_student_history.delay(session["user_id"])
        return jsonify({"ok": True, "task_id": job.id, "message": "Export queued."}), 202
    except Exception:
        return api_error("Background worker is unavailable. Start Redis and the Celery worker, then retry.", 503)


@student_bp.get("/api/student/exports")
@roles_required("student")
def export_list():
    rows = [
        dict(r)
        for r in g.db.execute(
            "SELECT id, status, created_at, completed_at, file_path FROM export_jobs WHERE student_id = ? ORDER BY id DESC",
            (session["user_id"],),
        ).fetchall()
    ]
    for r in rows:
        if r["file_path"]:
            r["download_url"] = f"/api/student/exports/{r['id']}/download"
    return jsonify({"ok": True, "jobs": rows})


@student_bp.get("/api/student/exports/<int:job_id>/download")
@roles_required("student")
def export_download(job_id: int):
    row = g.db.execute("SELECT * FROM export_jobs WHERE id = ? AND student_id = ?", (job_id, session["user_id"])).fetchone()
    if not row or not row["file_path"] or not os.path.isfile(row["file_path"]):
        return api_error("Export file is not ready.", 404)
    return send_file(row["file_path"], as_attachment=True, download_name=f"examination-history-{job_id}.csv", mimetype="text/csv")
