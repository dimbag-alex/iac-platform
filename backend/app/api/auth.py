"""!
@file auth.py
@brief Подсистема аутентификации и авторизации (ТЗ 4.2.6, 4.1.13):
локальный вход с MFA (TOTP), сессии, блокировка после неудачных попыток,
управление пользователями и ролями (admin).
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session as DbSession

from ..config import settings
from ..db import repository
from ..db.models import User
from ..security import hash_password, verify_password, verify_totp
from .deps import _bearer_token, get_current_user, get_db, require_role

router = APIRouter(tags=["auth"])


# ---------- Схемы ----------

class LoginRequest(BaseModel):
    """! Запрос входа: логин, пароль, опциональный TOTP-код."""

    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1)
    totp: Optional[str] = Field(None, description="Одноразовый код MFA, если включён")


class UserCreateRequest(BaseModel):
    """! Создание пользователя администратором."""

    username: str = Field(..., min_length=2, max_length=64, pattern=r"^[a-z0-9._-]+$")
    password: str = Field(..., min_length=4)
    role: str = Field("viewer", pattern="^(viewer|operator|admin)$")


class UserUpdateRequest(BaseModel):
    """! Изменение пользователя: роль, сброс пароля, разблокировка."""

    role: Optional[str] = Field(None, pattern="^(viewer|operator|admin)$")
    password: Optional[str] = Field(None, min_length=4)
    unlock: bool = False


def _user_dto(user: User) -> dict:
    """! Публичное представление пользователя (без хешей и секретов)."""
    return {
        "username": user.username,
        "role": user.role,
        "mfa_enabled": bool(user.totp_secret),
        "locked": user.locked,
    }


# ---------- Вход / выход / текущий пользователь ----------

@router.post("/auth/login")
def login(request: LoginRequest, db: DbSession = Depends(get_db)) -> dict:
    """!
    @brief Аутентификация: пароль + опциональный TOTP; блокировка после
    IAC_LOCKOUT_THRESHOLD неудачных попыток подряд.
    """
    user = repository.get_user(db, request.username)
    if user is None:
        # Одинаковый ответ для отсутствующего пользователя и неверного пароля
        raise HTTPException(status_code=401, detail="Неверное имя пользователя или пароль")
    if user.locked:
        repository.record_audit(db, user.username, "auth.login", result="error",
                                detail="вход в заблокированную учётную запись")
        raise HTTPException(status_code=423, detail="Учётная запись заблокирована")
    if not verify_password(request.password, user.password_hash):
        user.failed_attempts += 1
        if user.failed_attempts >= settings.auth.lockout_threshold:
            user.locked = True
        db.commit()
        repository.record_audit(db, user.username, "auth.login", result="error",
                                detail=f"неверный пароль (попытка {user.failed_attempts})")
        raise HTTPException(status_code=401, detail="Неверное имя пользователя или пароль")
    if user.totp_secret and not verify_totp(user.totp_secret, request.totp or ""):
        repository.record_audit(db, user.username, "auth.login", result="error",
                                detail="неверный код MFA")
        raise HTTPException(status_code=401, detail="Требуется корректный код MFA")
    user.failed_attempts = 0
    db.commit()
    session = repository.create_session(db, user.username, settings.auth.session_ttl_hours)
    repository.record_audit(db, user.username, "auth.login")
    return {"token": session.token, "user": _user_dto(user)}


@router.post("/auth/logout")
def logout(request: Request, db: DbSession = Depends(get_db),
           user: User = Depends(get_current_user)) -> dict:
    """! Завершение текущей сессии (инвалидация Bearer-токена)."""
    token = _bearer_token(request)
    if token:
        repository.delete_session(db, token)
    repository.record_audit(db, user.username, "auth.logout")
    return {"status": "logged_out"}


@router.get("/auth/me")
def me(user: User = Depends(get_current_user)) -> dict:
    """! Сведения о текущем пользователе."""
    return _user_dto(user)


# ---------- Управление пользователями (admin) ----------

@router.get("/users")
def list_users(db: DbSession = Depends(get_db),
               _: User = Depends(require_role("admin"))) -> List[dict]:
    """! Список пользователей (администрирование, ТЗ 4.2.2)."""
    return [_user_dto(u) for u in repository.list_users(db)]


@router.post("/users", status_code=201)
def create_user(request: UserCreateRequest, db: DbSession = Depends(get_db),
                admin: User = Depends(require_role("admin"))) -> dict:
    """! Создание пользователя с ролью."""
    if repository.get_user(db, request.username):
        raise HTTPException(status_code=409, detail="Пользователь уже существует")
    user = repository.create_user(db, request.username,
                                  hash_password(request.password), request.role)
    repository.record_audit(db, admin.username, "user.create", object_ref=user.username)
    return _user_dto(user)


@router.patch("/users/{username}")
def update_user(username: str, request: UserUpdateRequest,
                db: DbSession = Depends(get_db),
                admin: User = Depends(require_role("admin"))) -> dict:
    """! Смена роли, сброс пароля, разблокировка учётной записи."""
    user = repository.get_user(db, username)
    if user is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    if user.role == "admin" and request.role and request.role != "admin" \
            and repository.count_admins(db) <= 1:
        raise HTTPException(status_code=409, detail="Нельзя понизить последнего администратора")
    repository.update_user(
        db, user,
        role=request.role,
        password_hash=hash_password(request.password) if request.password else None,
        locked=False if request.unlock else None,
    )
    repository.record_audit(db, admin.username, "user.update", object_ref=username,
                            detail=f"role={request.role} unlock={request.unlock}")
    return _user_dto(user)


@router.delete("/users/{username}")
def delete_user(username: str, db: DbSession = Depends(get_db),
                admin: User = Depends(require_role("admin"))) -> dict:
    """! Удаление пользователя (кроме самого себя и последнего администратора)."""
    user = repository.get_user(db, username)
    if user is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    if username == admin.username:
        raise HTTPException(status_code=409, detail="Нельзя удалить собственную учётную запись")
    if user.role == "admin" and repository.count_admins(db) <= 1:
        raise HTTPException(status_code=409, detail="Нельзя удалить последнего администратора")
    repository.delete_user(db, user)
    repository.record_audit(db, admin.username, "user.delete", object_ref=username)
    return {"status": "deleted", "username": username}
