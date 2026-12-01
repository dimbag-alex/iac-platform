"""!
@file deps.py
@brief Зависимости FastAPI: доступ к БД, аутентификация/авторизация,
подсистема интеграции с гипервизором.
"""
from functools import lru_cache
from typing import Optional

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session as DbSession

from ..config import settings
from ..db.database import init_schema, make_engine, make_session_factory
from ..db import repository
from ..db.models import User
from ..security import hash_password
from ..zvirt import (
    ZvirtError,
    ZvirtService,
    build_service,
    error_detail,
    http_status_for,
)

#: Иерархия ролей: больше число — шире права (ТЗ 4.2.6, ролевая модель).
ROLE_LEVEL = {"viewer": 1, "operator": 2, "admin": 3}


# ------------------------------------------------------------------
# База данных
# ------------------------------------------------------------------

_session_factory = None


def configure_database(url: str, *, seed_admin_password: Optional[str] = None) -> None:
    """!
    @brief Инициализирует подключение к БД и схему; создаёт admin при пустой БД.
    Вызывается один раз при старте приложения (и в тестах с in-memory SQLite).
    """
    global _session_factory
    engine = make_engine(url)
    init_schema(engine)
    _session_factory = make_session_factory(engine)
    with _session_factory() as db:
        if not repository.list_users(db) and seed_admin_password is not None:
            repository.create_user(db, "admin", hash_password(seed_admin_password), "admin")


def get_db() -> DbSession:
    """! Сессия БД на время запроса (закрывается по завершении)."""
    if _session_factory is None:
        raise HTTPException(status_code=503, detail="База данных не инициализирована")
    db = _session_factory()
    try:
        yield db
    finally:
        db.close()


# ------------------------------------------------------------------
# Аутентификация и роли
# ------------------------------------------------------------------

def _bearer_token(request: Request) -> Optional[str]:
    """! Токен из заголовка Authorization: Bearer <token>."""
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        return header[7:].strip()
    return None


def get_current_user(request: Request, db: DbSession = Depends(get_db)) -> User:
    """!
    @brief Текущий пользователь по сессионному токену.
    @raises HTTPException 401 — токен отсутствует, недействителен или истёк.
    """
    token = _bearer_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="Требуется аутентификация (Bearer-токен)")
    session = repository.get_valid_session(db, token)
    if session is None:
        raise HTTPException(status_code=401, detail="Сессия недействительна или истекла")
    user = repository.get_user(db, session.username)
    if user is None or user.locked:
        raise HTTPException(status_code=401, detail="Учётная запись недоступна")
    return user


def require_role(min_role: str):
    """!
    @brief Фабрика зависимости: требует роль не ниже заданной.
    @param min_role Минимальная роль: viewer / operator / admin.
    """
    def checker(user: User = Depends(get_current_user)) -> User:
        if ROLE_LEVEL.get(user.role, 0) < ROLE_LEVEL[min_role]:
            raise HTTPException(
                status_code=403,
                detail=f"Недостаточно прав: требуется роль '{min_role}'",
            )
        return user
    return checker


# ------------------------------------------------------------------
# Интеграция с гипервизором
# ------------------------------------------------------------------

@lru_cache(maxsize=1)
def _service_cache() -> ZvirtService:
    """! Синглтон сервиса интеграции на время жизни процесса."""
    return build_service(
        engine_url=settings.zvirt.url,
        username=settings.zvirt.username,
        password=settings.zvirt.password,
        verify_tls=settings.zvirt.verify_tls,
        timeout=settings.zvirt.timeout,
    )


def get_service() -> Optional[ZvirtService]:
    """! Сервис интеграции или None, если подключение не настроено."""
    if not settings.zvirt.configured:
        return None
    return _service_cache()


def require_service() -> ZvirtService:
    """! Сервис интеграции или HTTP 503 для эндпоинтов, требующих гипервизор."""
    service = get_service()
    if service is None:
        raise HTTPException(
            status_code=503,
            detail="Подключение к zVirt не настроено "
            "(задайте ZVIRT_URL, ZVIRT_USERNAME, ZVIRT_PASSWORD)",
        )
    return service


def raise_http(error: ZvirtError) -> None:
    """! Преобразует ошибку интеграции в HTTPException с подходящим статусом."""
    raise HTTPException(status_code=http_status_for(error), detail=error_detail(error))


# ------------------------------------------------------------------
# Подсистема оркестрации IaC
# ------------------------------------------------------------------

@lru_cache(maxsize=1)
def _artifact_store_cache():
    """! Синглтон хранилища сгенерированных артефактов (ТЗ 4.3.1)."""
    from pathlib import Path

    from ..orchestration import ArtifactStore

    return ArtifactStore(Path(settings.orchestration.artifacts_dir))


def get_artifact_store():
    """! Хранилище артефактов оркестрации (для DI в эндпоинтах)."""
    return _artifact_store_cache()
