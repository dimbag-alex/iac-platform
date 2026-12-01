"""!
@file models.py
@brief ORM-модели подсистемы хранения данных (ТЗ 4.2.5, 4.3.1):
пользователи, сессии, версии спецификаций стендов, журнал аудита.
"""
from sqlalchemy import Boolean, Column, DateTime, Integer, String, Text, func

from .database import Base


class User(Base):
    """! Учётная запись пользователя АИС (локальная аутентификация, роли)."""

    __tablename__ = "users"

    username = Column(String(64), primary_key=True)
    password_hash = Column(String(256), nullable=False)
    role = Column(String(16), nullable=False, default="viewer")  # admin/operator/viewer
    totp_secret = Column(String(64), nullable=True)  # MFA (RFC 6238), None = выключено
    failed_attempts = Column(Integer, nullable=False, default=0)
    locked = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class Session(Base):
    """! Сессионный токен аутентифицированного пользователя."""

    __tablename__ = "sessions"

    token = Column(String(64), primary_key=True)
    username = Column(String(64), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    expires_at = Column(DateTime(timezone=True), nullable=False)


class StandSpecVersion(Base):
    """! Версия спецификации стенда (версионирование конфигураций, ТЗ 4.2.3)."""

    __tablename__ = "stand_specs"

    stand = Column(String(64), primary_key=True)
    version = Column(Integer, primary_key=True)
    yaml = Column(Text, nullable=False)
    applied_by = Column(String(64), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class AuditEvent(Base):
    """! Событие аудита: мутирующая операция или вход пользователя (ТЗ 4.1.10)."""

    __tablename__ = "audit_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ts = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    username = Column(String(64), nullable=False, index=True)
    action = Column(String(64), nullable=False)  # vm.create, stand.apply, auth.login, ...
    object_ref = Column(String(256), nullable=False, default="")
    result = Column(String(16), nullable=False, default="ok")  # ok / error
    detail = Column(Text, nullable=False, default="")
