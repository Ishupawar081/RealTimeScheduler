import hashlib, hmac, os
from datetime import timedelta
import jwt
from fastapi import Depends, Header, HTTPException, Query
from .config import settings
from .db import get_db
from .models import Student, utcnow


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 120_000)
    return salt.hex() + "$" + dk.hex()


def verify_password(pw: str, stored: str) -> bool:
    salt, dk = stored.split("$")
    cand = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 120_000)
    return hmac.compare_digest(cand.hex(), dk)


def make_token(student: Student) -> str:
    exp = utcnow() + timedelta(minutes=settings.jwt_ttl_minutes)
    return jwt.encode({"sub": str(student.id), "role": student.role, "exp": exp},
                      settings.jwt_secret, algorithm="HS256")


def current_user(authorization: str | None = Header(None), token: str | None = Query(None),
                 db=Depends(get_db)) -> Student:
    raw = token
    if authorization and authorization.lower().startswith("bearer "):
        raw = authorization[7:]
    if not raw:
        raise HTTPException(401, "missing token")
    try:
        data = jwt.decode(raw, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(401, "invalid token")
    user = db.get(Student, int(data["sub"]))
    if not user:
        raise HTTPException(401, "unknown user")
    if user.active is False:
        raise HTTPException(403, "account deactivated; contact the lab administrator")
    return user


def require_admin(user: Student = Depends(current_user)) -> Student:
    if user.role != "admin":
        raise HTTPException(403, "admin only")
    return user
