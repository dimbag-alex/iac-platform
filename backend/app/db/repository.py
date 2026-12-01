"""!
@file repository.py
@brief Репозитории подсистемы хранения данных: чтение/запись сущностей БД.
"""
import secrets
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from sqlalchemy.orm import Session as DbSession

from .models import AuditEvent, Session, StandSpecVersion, User


# --- Пользователи ----------------------------------------------------------

def get_user(db: DbSession, username: str) -> Optional[User]:
    """! Пользователь по имени или None."""
    return db.get(User, username)


def list_users(db: DbSession) -> List[User]:
    """! Все пользователи по имени."""
    return db.query(User).order_by(User.username).all()


def create_user(db: DbSession, username: str, password_hash: str, role: str) -> User:
    """! Создание пользователя с ролью."""
    user = User(username=username, password_hash=password_hash, role=role)
    db.add(user)
    db.commit()
    return user


def update_user(db: DbSession, user: User, *, role: Optional[str] = None,
                password_hash: Optional[str] = None, locked: Optional[bool] = None,
                totp_secret: Optional[str] = ...) -> User:
    """! Изменение атрибутов пользователя (только переданных)."""
    if role is not None:
        user.role = role
    if password_hash is not None:
        user.password_hash = password_hash
    if locked is not None:
        user.locked = locked
        if not locked:
            user.failed_attempts = 0
    if totp_secret is not ...:
        user.totp_secret = totp_secret
    db.commit()
    return user


def delete_user(db: DbSession, user: User) -> None:
    """! Удаление пользователя и его сессий."""
    db.query(Session).filter(Session.username == user.username).delete()
    db.delete(user)
    db.commit()


def count_admins(db: DbSession) -> int:
    """! Число администраторов (для защиты от удаления последнего)."""
    return db.query(User).filter(User.role == "admin").count()


# --- Сессии ------------------------------------------------------------------

def create_session(db: DbSession, username: str, ttl_hours: float) -> Session:
    """! Новая сессия со случайным токеном и сроком жизни."""
    session = Session(
        token=secrets.token_hex(24),
        username=username,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=ttl_hours),
    )
    db.add(session)
    db.commit()
    return session


def get_valid_session(db: DbSession, token: str) -> Optional[Session]:
    """! Сессия по токену, если она существует и не истекла."""
    session = db.get(Session, token)
    if session is None:
        return None
    expires = session.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires < datetime.now(timezone.utc):
        db.delete(session)
        db.commit()
        return None
    return session


def delete_session(db: DbSession, token: str) -> None:
    """! Завершение сессии (logout)."""
    db.query(Session).filter(Session.token == token).delete()
    db.commit()


# --- Версии спецификаций стендов ----------------------------------------------

def save_stand_version(db: DbSession, stand: str, yaml: str, applied_by: str) -> int:
    """! Сохраняет новую версию спецификации; возвращает её номер."""
    last = (
        db.query(StandSpecVersion)
        .filter(StandSpecVersion.stand == stand)
        .order_by(StandSpecVersion.version.desc())
        .first()
    )
    version = (last.version + 1) if last else 1
    db.add(StandSpecVersion(stand=stand, version=version, yaml=yaml, applied_by=applied_by))
    db.commit()
    return version


def list_stands(db: DbSession) -> List[StandSpecVersion]:
    """! Последние версии всех известных стендов."""
    rows = db.query(StandSpecVersion).order_by(StandSpecVersion.stand,
                                               StandSpecVersion.version).all()
    latest = {}
    for row in rows:
        latest[row.stand] = row
    return list(latest.values())


def get_stand_version(db: DbSession, stand: str, version: Optional[int] = None) -> Optional[StandSpecVersion]:
    """! Конкретная версия спецификации; по умолчанию — последняя."""
    query = db.query(StandSpecVersion).filter(StandSpecVersion.stand == stand)
    if version is None:
        return query.order_by(StandSpecVersion.version.desc()).first()
    return query.filter(StandSpecVersion.version == version).first()


# --- Аудит ---------------------------------------------------------------------

def record_audit(db: DbSession, username: str, action: str,
                 object_ref: str = "", result: str = "ok", detail: str = "") -> None:
    """! Запись события аудита (фиксация операций изменения, ТЗ 4.1.10)."""
    db.add(AuditEvent(username=username, action=action, object_ref=object_ref,
                      result=result, detail=detail[:2000]))
    db.commit()


def list_audit(db: DbSession, limit: int = 100, username: Optional[str] = None,
               action: Optional[str] = None) -> List[AuditEvent]:
    """! Журнал аудита, новые события первыми, с фильтрами."""
    query = db.query(AuditEvent)
    if username:
        query = query.filter(AuditEvent.username == username)
    if action:
        query = query.filter(AuditEvent.action == action)
    return query.order_by(AuditEvent.id.desc()).limit(limit).all()
