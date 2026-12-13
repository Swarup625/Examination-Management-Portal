import csv
import json
import os
import smtplib
import urllib.request
from datetime import datetime, timedelta
from email.message import EmailMessage

from celery_app import celery
from db import BASE_DIR, connect_db


def _send_email(to_email: str, subject: str, html_body: str) -> bool:
    host = os.environ.get("SMTP_HOST", "").strip()
    if not host or not to_email:
        return False
    port = int(os.environ.get("SMTP_PORT", "587"))
    user = os.environ.get("SMTP_USER", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "").strip()
    sender = os.environ.get("SMTP_FROM", "noreply@emp.local").strip()

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content("Please view this message in an HTML-capable email client.")
    msg.add_alternative(html_body, subtype="html")

    with smtplib.SMTP(host, port, timeout=10) as smtp:
        smtp.starttls()
        if user and password:
            smtp.login(user, password)
        smtp.send_message(msg)
    return True


def _post_google_chat(text: str) -> bool:
    webhook = os.environ.get("GOOGLE_CHAT_WEBHOOK_URL", "").strip()
    if not webhook:
        return False
    req = urllib.request.Request(
        webhook,
        data=json.dumps({"text": text}).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=UTF-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return 200 <= resp.status < 300


@celery.task(name="tasks.export_student_history")
def export_student_history(student_id: int) -> dict:
    conn = connect_db()
    exports_dir = BASE_DIR / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    cur = conn.execute(
        "INSERT INTO export_jobs (student_id, status) VALUES (?, 'Running')",
        (student_id,),
    )
    job_id = cur.lastrowid
    conn.commit()

    try:
        rows = conn.execute(
            """
            SELECT COALESCE(sp.student_number, CAST(u.id AS TEXT)) AS student_code,
                   e.name AS examination_name,
                   c.code || ' - ' || c.name AS course_label,
                   s.exam_date,
                   ex.full_name AS examiner_name,
                   CASE
                       WHEN e.results_published = 1 AND ev.status = 'Submitted'
                       THEN CAST(ev.total_marks AS TEXT)
                       ELSE 'Pending'
                   END AS marks_obtained,
                   b.status AS booking_status
            FROM bookings b
            JOIN users u ON u.id = b.student_id
            LEFT JOIN student_profiles sp ON sp.user_id = u.id
            JOIN exam_slots s ON s.id = b.slot_id
            JOIN examinations e ON e.id = s.examination_id
            JOIN courses c ON c.id = e.course_id
            JOIN users ex ON ex.id = s.examiner_id
            LEFT JOIN evaluations ev ON ev.booking_id = b.id
            WHERE b.student_id = ?
            ORDER BY s.exam_date DESC, s.start_time
            """,
            (student_id,),
        ).fetchall()

        out_path = exports_dir / f"student_{student_id}_job_{job_id}.csv"
        with out_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow([
                "Student ID",
                "Examination Name",
                "Course",
                "Examination Date",
                "Examiner",
                "Marks Obtained",
                "Booking Status",
            ])
            for r in rows:
                writer.writerow([
                    r["student_code"],
                    r["examination_name"],
                    r["course_label"],
                    r["exam_date"],
                    r["examiner_name"],
                    r["marks_obtained"],
                    r["booking_status"],
                ])

        conn.execute(
            "UPDATE export_jobs SET status = 'Completed', file_path = ?, completed_at = CURRENT_TIMESTAMP WHERE id = ?",
            (str(out_path), job_id),
        )
        conn.execute(
            "INSERT INTO notifications (user_id, title, message) VALUES (?, ?, ?)",
            (
                student_id,
                "Examination history CSV ready",
                f"Your examination history export (#{job_id}) has completed and is ready for download.",
            ),
        )
        conn.commit()
        return {"ok": True, "job_id": job_id, "file_path": str(out_path)}
    except Exception as exc:
        conn.execute(
            "UPDATE export_jobs SET status = 'Failed', completed_at = CURRENT_TIMESTAMP WHERE id = ?",
            (job_id,),
        )
        conn.commit()
        return {"ok": False, "job_id": job_id, "error": str(exc)}
    finally:
        conn.close()


@celery.task(name="tasks.send_daily_reminders")
def send_daily_reminders() -> dict:
    conn = connect_db()
    try:
        tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
        rows = conn.execute(
            """
            SELECT b.student_id, st.full_name AS student_name, st.email AS student_email,
                   e.name AS examination_name, e.instructions,
                   s.exam_date, s.start_time, s.end_time,
                   ex.full_name AS examiner_name
            FROM bookings b
            JOIN users st ON st.id = b.student_id
            JOIN exam_slots s ON s.id = b.slot_id
            JOIN examinations e ON e.id = s.examination_id
            JOIN users ex ON ex.id = s.examiner_id
            WHERE b.status = 'Booked' AND s.exam_date = ?
            """,
            (tomorrow,),
        ).fetchall()

        sent = 0
        for r in rows:
            instructions = r["instructions"] or "Arrive 10 minutes prior to your scheduled slot."
            summary = (
                f"Reminder: {r['examination_name']} on {r['exam_date']} "
                f"({r['start_time']} - {r['end_time']}) with {r['examiner_name']}. "
                f"Instructions: {instructions}"
            )
            conn.execute(
                "INSERT INTO notifications (user_id, title, message) VALUES (?, ?, ?)",
                (r["student_id"], f"Exam Reminder: {r['examination_name']}", summary),
            )
            html = (
                f"<h3>Upcoming Examination Reminder</h3>"
                f"<p>Hello {r['student_name']},</p>"
                f"<ul>"
                f"<li><strong>Examination:</strong> {r['examination_name']}</li>"
                f"<li><strong>Date &amp; Time:</strong> {r['exam_date']} ({r['start_time']} - {r['end_time']})</li>"
                f"<li><strong>Assigned Examiner:</strong> {r['examiner_name']}</li>"
                f"<li><strong>Instructions:</strong> {instructions}</li>"
                f"</ul>"
            )
            try:
                _send_email(r["student_email"], f"Reminder: {r['examination_name']}", html)
            except Exception:
                pass
            try:
                _post_google_chat(f"[{r['student_name']}] {summary}")
            except Exception:
                pass
            sent += 1

        conn.commit()
        return {"ok": True, "reminders_processed": sent}
    finally:
        conn.close()


@celery.task(name="tasks.send_monthly_report")
def send_monthly_report() -> dict:
    conn = connect_db()
    try:
        admin = conn.execute("SELECT email, full_name FROM users WHERE role = 'admin' LIMIT 1").fetchone()
        exams_conducted = conn.execute("SELECT COUNT(*) FROM examinations WHERE status = 'Completed'").fetchone()[0]
        students_evaluated = conn.execute("SELECT COUNT(*) FROM evaluations WHERE status = 'Submitted'").fetchone()[0]
        completed_bookings = conn.execute("SELECT COUNT(*) FROM bookings WHERE status = 'Completed'").fetchone()[0]
        pending_evaluations = conn.execute("SELECT COUNT(*) FROM evaluations WHERE status = 'Pending'").fetchone()[0]
        active_examiners = conn.execute(
            """
            SELECT u.full_name, COUNT(ev.id) AS evaluated_count
            FROM users u
            LEFT JOIN evaluations ev ON ev.examiner_id = u.id AND ev.status = 'Submitted'
            WHERE u.role = 'examiner'
            GROUP BY u.id
            ORDER BY evaluated_count DESC, u.full_name
            LIMIT 5
            """
        ).fetchall()

        examiner_rows = "".join(
            f"<tr><td>{r['full_name']}</td><td>{r['evaluated_count']}</td></tr>"
            for r in active_examiners
        ) or "<tr><td colspan='2'>No examiner activity recorded.</td></tr>"

        html = f"""
        <html><body>
        <h2>Monthly Examination Report</h2>
        <p>Summary generated on {datetime.now().strftime('%Y-%m-%d')}:</p>
        <table border="1" cellpadding="6" cellspacing="0">
          <tr><th>Metric</th><th>Count</th></tr>
          <tr><td>Examinations Conducted</td><td>{exams_conducted}</td></tr>
          <tr><td>Students Evaluated</td><td>{students_evaluated}</td></tr>
          <tr><td>Completed Bookings</td><td>{completed_bookings}</td></tr>
          <tr><td>Pending Evaluations</td><td>{pending_evaluations}</td></tr>
        </table>
        <h3>Most Active Examiners</h3>
        <table border="1" cellpadding="6" cellspacing="0">
          <tr><th>Examiner</th><th>Evaluations Submitted</th></tr>
          {examiner_rows}
        </table>
        </body></html>
        """

        reports_dir = BASE_DIR / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        report_file = reports_dir / f"monthly_report_{datetime.now().strftime('%Y_%m')}.html"
        report_file.write_text(html, encoding="utf-8")

        emailed = False
        if admin:
            try:
                emailed = _send_email(admin["email"], "EMP V2 - Monthly Examination Report", html)
            except Exception:
                emailed = False

        return {"ok": True, "report_file": str(report_file), "emailed": emailed}
    finally:
        conn.close()
