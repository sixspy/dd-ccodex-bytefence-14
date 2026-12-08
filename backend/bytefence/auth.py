"""编解码台登录与会话校验。"""

import hashlib
import secrets

from fastapi import Header, HTTPException

from backend.bytefence.clock import now_text
from backend.bytefence.db import connect, one

PEPPER = "bytefence-tlv-v1"


def hash_password(password: str) -> str:
    raw = f"{PEPPER}:{password}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def enter(conn, username: str, password: str) -> dict | None:
    row = one(
        conn,
        """
        SELECT username, password_hash, display_name, role_name, bench_lane
        FROM users WHERE username = ?
        """,
        (username.strip(),),
    )
    if row is None or row["password_hash"] != hash_password(password):
        return None
    token = secrets.token_hex(16)
    conn.execute(
        "INSERT INTO sessions (token, username, issued_at) VALUES (?, ?, ?)",
        (token, row["username"], now_text()),
    )
    return {
        "token": token,
        "username": row["username"],
        "display_name": row["display_name"],
        "role_name": row["role_name"],
        "bench_lane": row["bench_lane"],
    }


def leave(conn, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def user_by_token(conn, token: str) -> dict | None:
    row = one(
        conn,
        """
        SELECT u.username, u.display_name, u.role_name, u.bench_lane
        FROM sessions s
        JOIN users u ON u.username = s.username
        WHERE s.token = ?
        """,
        (token,),
    )
    if row is None:
        return None
    return dict(row)


def bearer_user(authorization: str | None) -> dict:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="未登录")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(status_code=401, detail="未登录")
    conn = connect()
    try:
        user = user_by_token(conn, token)
    finally:
        conn.close()
    if user is None:
        raise HTTPException(status_code=401, detail="会话失效")
    user["token"] = token
    return user


def user_dep(authorization: str | None = Header(default=None)) -> dict:
    return bearer_user(authorization)