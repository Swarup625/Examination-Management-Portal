from functools import wraps
from flask import g, jsonify, request, session


def api_error(message: str, status: int = 400):
    return jsonify({"ok": False, "error": message}), status


def body() -> dict:
    return request.get_json(silent=True) or {}


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        user_id = session.get("user_id")
        if not user_id:
            return api_error("Please log in first.", 401)
        user = g.db.execute(
            "SELECT id, email, role, full_name, phone, is_active FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if user is None or not user["is_active"]:
            session.clear()
            return api_error("Account is unavailable. Please log in again.", 401)
        g.current_user = dict(user)
        return view(*args, **kwargs)

    return wrapped


def roles_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.current_user["role"] not in roles:
                return api_error("You do not have permission to perform this action.", 403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def audit(action: str, entity_type: str, entity_id=None, details: str = "") -> None:
    actor_id = session.get("user_id")
    g.db.execute(
        "INSERT INTO audit_logs (actor_id, action, entity_type, entity_id, details) VALUES (?, ?, ?, ?, ?)",
        (actor_id, action, entity_type, entity_id, details),
    )
    g.db.commit()


def get_public_user(user_id: int):
    row = g.db.execute(
        "SELECT id, email, role, full_name, phone, created_at FROM users WHERE id = ?",
        (user_id,),
    ).fetchone()
    return dict(row) if row else None


def get_exam(exam_id: int):
    return g.db.execute(
        """
        SELECT e.*, c.code AS course_code, c.name AS course_name
        FROM examinations e
        JOIN courses c ON c.id = e.course_id
        WHERE e.id = ?
        """,
        (exam_id,),
    ).fetchone()


def is_examiner_assigned(exam_id: int, examiner_id: int) -> bool:
    return (
        g.db.execute(
            "SELECT 1 FROM examiner_assignments WHERE examination_id = ? AND examiner_id = ?",
            (exam_id, examiner_id),
        ).fetchone()
        is not None
    )
