import json
import hashlib
from dataclasses import dataclass

import firebase_admin
from fastapi import Header, HTTPException, Request
from firebase_admin import auth as fb_auth
from firebase_admin import credentials

from .config import settings


@dataclass(frozen=True)
class Principal:
    uid: str
    guest: bool


def _init() -> None:
    try:
        firebase_admin.get_app()
    except ValueError:
        cred = credentials.Certificate(json.loads(settings.firebase_credentials) if settings.firebase_credentials.startswith("{") else settings.firebase_credentials) if settings.firebase_credentials else None
        opts = {"projectId": settings.firebase_project_id} if settings.firebase_project_id else None
        firebase_admin.initialize_app(cred, opts)


def get_principal(
    request: Request,
    authorization: str | None = Header(None),
    x_guest_mode: str | None = Header(None),
) -> Principal:
    """Verify Firebase ID token, or allow gated guest mode keyed by salted IP hash."""
    if authorization and authorization.startswith("Bearer "):
        _init()
        try:
            claims = fb_auth.verify_id_token(authorization[7:])
        except Exception:
            raise HTTPException(401, "invalid_token") from None
        return Principal(claims["uid"], False)
    if x_guest_mode and x_guest_mode.lower() == "true":
        if not settings.guest_enabled:
            raise HTTPException(403, "guest_disabled")
        ip = request.client.host if request.client else "?"
        return Principal("guest:" + hashlib.sha256(f"{settings.ip_salt}{ip}".encode()).hexdigest()[:16], True)
    raise HTTPException(401, "missing_credentials")
