import hashlib
import secrets
import string

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth import Principal
from ..config import settings
from ..db import SessionLocal, get_db
from ..db import redis_client as r
from ..models import Click, Link, LinkIn, LinkOut
from ..rate_limit import rate_limit

router = APIRouter(prefix="/links", tags=["links"])
redirect = APIRouter()

B62 = string.digits + string.ascii_letters
RESERVED = {"links", "rag", "docs", "redoc", "openapi.json", "health", "favicon.ico"}


def _code() -> str:
    return "".join(secrets.choice(B62) for _ in range(7))


def _out(l: Link, clicks: int = 0, last=None) -> LinkOut:
    return LinkOut(
        code=l.code, url=l.url, short_url=f"{settings.base_url}/{l.code}",
        created_at=l.created_at, clicks=clicks, last_click_at=last,
    )


@router.post("", response_model=LinkOut, status_code=201)
def create_link(
    body: LinkIn,
    p: Principal = Depends(rate_limit("link_create", 30, 5)),
    db: Session = Depends(get_db),
):
    if body.alias and body.alias.lower() in RESERVED:
        raise HTTPException(400, "alias_reserved")
    for code in [body.alias] if body.alias else [_code() for _ in range(5)]:
        link = Link(code=code, url=str(body.url), owner_id=p.uid)
        db.add(link)
        try:
            db.commit()
            db.refresh(link)
            return _out(link)
        except IntegrityError:
            db.rollback()
    raise HTTPException(409, "alias_taken" if body.alias else "code_collision")


@router.get("", response_model=list[LinkOut])
def list_links(p: Principal = Depends(rate_limit("link_read", 120, 20)), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Link, func.count(Click.id), func.max(Click.ts))
        .outerjoin(Click, Click.link_id == Link.id)
        .where(Link.owner_id == p.uid)
        .group_by(Link.id)
        .order_by(Link.created_at.desc())
        .limit(200)
    ).all()
    return [_out(l, n, last) for l, n, last in rows]


@router.delete("/{code}", status_code=204)
def delete_link(code: str, p: Principal = Depends(rate_limit("link_create", 30, 5)), db: Session = Depends(get_db)):
    link = db.scalar(select(Link).where(Link.code == code, Link.owner_id == p.uid))
    if not link:
        raise HTTPException(404, "link_not_found")
    db.delete(link)
    db.commit()
    try:
        r.delete(f"l:{code}")
    except RedisError:
        pass
    return Response(status_code=204)


def _log_click(link_id: int, ref: str | None, ua: str | None) -> None:
    """Single-INSERT click log; stores only referrer + hashed UA."""
    try:
        with SessionLocal() as s:
            s.add(Click(
                link_id=link_id,
                referrer=(ref or "")[:512] or None,
                ua_hash=hashlib.sha256(ua.encode()).hexdigest()[:16] if ua else None,
            ))
            s.commit()
    except IntegrityError:  # link deleted mid-flight
        pass


@redirect.get("/{code}", include_in_schema=False)
def go(code: str, request: Request, bg: BackgroundTasks, db: Session = Depends(get_db)):
    if len(code) > 32:
        raise HTTPException(404, "link_not_found")
    hit = None
    try:
        hit = r.get(f"l:{code}")
    except RedisError:
        pass
    if hit:
        try:
            lid_s, url = hit.split("|", 1)
            lid = int(lid_s)
        except ValueError:
            hit = None
    if not hit:
        link = db.scalar(select(Link).where(Link.code == code))
        if not link:
            raise HTTPException(404, "link_not_found")
        lid, url = link.id, link.url
        try:
            r.set(f"l:{code}", f"{lid}|{url}", ex=3600)
        except RedisError:
            pass
    bg.add_task(_log_click, lid, request.headers.get("referer"), request.headers.get("user-agent"))
    return RedirectResponse(url, status_code=307)
