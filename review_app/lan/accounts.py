"""Standalone and shared annotator accounts and legacy attribution mapping."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from review_app.backend.db.models import (
    Annotator,
    AnnotatorProjectAccess,
    BrowserSession,
    LegacyAnnotatorAlias,
)

SESSION_LIFETIME = timedelta(hours=12)
USERNAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789._-")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _hash_token(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    if len(password) < 4 or len(password) > 1024:
        raise ValueError("Password must be between 4 and 1024 characters")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024
    )
    return "scrypt$32768$8$1${}${}".format(salt.hex(), digest.hex())


def verify_password(password: str, stored_hash: str | None) -> bool:
    if stored_hash is None:
        # Keep the no-account path close to a real verification cost.
        hashlib.scrypt(
            password.encode("utf-8"),
            salt=b"review-app-dummy!",
            n=2**15,
            r=8,
            p=1,
            maxmem=64 * 1024 * 1024,
        )
        return False
    try:
        algorithm, n, r, p, salt_hex, digest_hex = stored_hash.split("$")
        if algorithm != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=bytes.fromhex(salt_hex),
            n=int(n),
            r=int(r),
            p=int(p),
            maxmem=64 * 1024 * 1024,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


def normalize_username(username: str) -> str:
    value = username.strip().casefold()
    if not 1 <= len(value) <= 64 or any(char not in USERNAME_CHARS for char in value):
        raise ValueError(
            "Username must be 1–64 characters: letters, numbers, dot, dash, or underscore"
        )
    return value


def username_from_display_name(session: Session, display_name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", display_name).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", ".", ascii_name.casefold()).strip(".-_") or "user"
    base = base[:64].rstrip(".-_") or "user"
    candidate = base
    suffix = 2
    while session.scalar(select(Annotator.name).where(Annotator.username == candidate)):
        tail = str(suffix)
        candidate = f"{base[: 64 - len(tail)].rstrip('.-_')}{tail}"
        suffix += 1
    return candidate


def provision_legacy_local_accounts(session: Session) -> None:
    """Turn existing local annotator names into passwordless sign-in accounts."""
    rows = session.scalars(
        select(Annotator).where(Annotator.username.is_(None)).order_by(Annotator.name)
    ).all()
    for row in rows:
        display_name = (row.display_name or row.name).strip() or row.name
        row.display_name = display_name
        row.username = username_from_display_name(session, display_name)
        row.role = "annotator"


def username_for_identity(session: Session, identity: str | None) -> str:
    """Resolve an attribution or assignment key to a user-facing username."""
    if not identity:
        return "Unknown annotator"
    account = session.get(Annotator, identity)
    if account is not None and account.username:
        return account.username
    alias = session.get(LegacyAnnotatorAlias, identity)
    if alias is not None:
        account = session.get(Annotator, alias.annotator_name)
        if account is not None and account.username:
            return account.username
    # Historical data can refer to an identity that has since been deleted.
    # Never expose its internal key as a label.
    return "Unknown annotator"


def register_account(
    session: Session,
    *,
    display_name: str,
    password: str | None,
    require_password: bool,
) -> Annotator:
    display_name = display_name.strip()
    if not display_name:
        raise ValueError("Display name is required")
    if len(display_name) > 120:
        raise ValueError("Display name must be at most 120 characters")
    if require_password and not password:
        raise ValueError("Password is required")
    username = username_from_display_name(session, display_name)

    account = Annotator(
        name=f"user:{uuid.uuid4()}" if require_password else username,
        display_name=display_name,
        username=username,
        password_hash=hash_password(password) if password else None,
        role="annotator",
        disabled=False,
    )
    session.add(account)
    return account


def create_bootstrap_admin(session: Session, display_name: str, password: str) -> Annotator:
    if session.scalar(select(Annotator.name).where(Annotator.role == "admin")):
        raise ValueError("An admin account already exists")
    display_name = display_name.strip()
    if not display_name:
        raise ValueError("Display name is required")
    username = username_from_display_name(session, display_name)
    account = Annotator(
        name=f"user:{uuid.uuid4()}",
        display_name=display_name,
        username=username,
        password_hash=hash_password(password),
        role="admin",
        disabled=False,
    )
    session.add(account)
    return account


def set_account_password(session: Session, account: Annotator, password: str) -> None:
    if account.disabled:
        raise ValueError("Account is disabled")
    account.password_hash = hash_password(password)
    session.query(BrowserSession).filter_by(annotator_name=account.name).delete()


def _expired(value: datetime) -> bool:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value <= now_utc()


def authenticate(
    session: Session, username: str, password: str, *, allow_passwordless: bool = False
) -> Annotator | None:
    try:
        username = normalize_username(username)
    except ValueError:
        verify_password(password, None)
        return None
    account = session.scalar(select(Annotator).where(Annotator.username == username))
    if account is None or account.disabled:
        if account is None:
            verify_password(password, None)
        return None
    if account.password_hash is None:
        if allow_passwordless and not password:
            return account
        verify_password(password, None)
        return None
    if not verify_password(password, account.password_hash):
        return None
    return account


def create_session(session: Session, account: Annotator) -> str:
    token = secrets.token_urlsafe(32)
    session.query(BrowserSession).filter(BrowserSession.expires_at <= now_utc()).delete()
    session.add(
        BrowserSession(
            token_hash=_hash_token(token),
            annotator_name=account.name,
            created_at=now_utc(),
            expires_at=now_utc() + SESSION_LIFETIME,
        )
    )
    return token


def session_account(
    session: Session, token: str | None, *, allow_passwordless: bool = False
) -> Annotator | None:
    if not token:
        return None
    row = session.get(BrowserSession, _hash_token(token))
    if row is None:
        return None
    if _expired(row.expires_at):
        session.delete(row)
        return None
    account = session.get(Annotator, row.annotator_name)
    if (
        account is None
        or account.disabled
        or (account.password_hash is None and not allow_passwordless)
    ):
        session.delete(row)
        return None
    return account


def revoke_session(session: Session, token: str | None) -> None:
    if token:
        row = session.get(BrowserSession, _hash_token(token))
        if row is not None:
            session.delete(row)


def revoke_account_sessions(session: Session, annotator_name: str) -> None:
    session.query(BrowserSession).filter_by(annotator_name=annotator_name).delete()


def map_legacy_identity(session: Session, legacy_id: str, account: Annotator) -> None:
    legacy_id = legacy_id.strip()
    if not legacy_id or legacy_id == account.name:
        raise ValueError("Choose a non-empty legacy ID different from the account ID")
    source = session.get(Annotator, legacy_id)
    if source and (source.username or source.password_hash):
        raise ValueError("That ID is already a sign-in account")
    existing = session.get(LegacyAnnotatorAlias, legacy_id)
    if existing and existing.annotator_name != account.name:
        raise ValueError("That legacy ID is already mapped to another account")
    if existing is None:
        session.add(LegacyAnnotatorAlias(legacy_id=legacy_id, annotator_name=account.name))


def canonical_annotator_id(session: Session, identity: str) -> str:
    alias = session.get(LegacyAnnotatorAlias, identity)
    return alias.annotator_name if alias else identity


def account_projects(session: Session, account: Annotator) -> set[str]:
    if account.role == "admin":
        from review_app.backend.db.models import Project

        return set(session.scalars(select(Project.id)))
    return set(
        session.scalars(
            select(AnnotatorProjectAccess.project_id).where(
                AnnotatorProjectAccess.annotator_name == account.name
            )
        )
    )
