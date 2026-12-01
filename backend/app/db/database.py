"""!
@file database.py
@brief Подключение к БД: engine, фабрика сессий, инициализация схемы.

По умолчанию — SQLite (однофайловая БД для лабораторного развёртывания).
PostgreSQL поддерживается сменой DATABASE_URL без изменения кода (ТЗ 4.3.3).
"""
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import declarative_base, sessionmaker

#: Базовый класс ORM-моделей подсистемы хранения данных.
Base = declarative_base()


def make_engine(url: str) -> Engine:
    """!
    @brief Создаёт engine SQLAlchemy под DSN (sqlite:///... или postgresql://...).
    @param url Строка подключения (DATABASE_URL).

    Для in-memory SQLite применяется StaticPool: одна общая connection на
    процесс, иначе каждая сессия видела бы пустую БД (актуально для тестов).
    """
    if url.startswith("sqlite") and ":memory:" in url or url == "sqlite://":
        from sqlalchemy.pool import StaticPool

        return create_engine(url, connect_args={"check_same_thread": False},
                             poolclass=StaticPool)
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=connect_args, pool_pre_ping=True)


def make_session_factory(engine: Engine) -> sessionmaker:
    """! Фабрика сессий БД (autoflush off — явный контроль транзакций)."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_schema(engine: Engine) -> None:
    """! Идемпотентная инициализация схемы (CREATE TABLE IF NOT EXISTS)."""
    from . import models  # noqa: F401 — регистрация моделей в metadata

    Base.metadata.create_all(engine)
