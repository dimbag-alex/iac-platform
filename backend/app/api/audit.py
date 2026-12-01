"""!
@file audit.py
@brief Журнал аудита: просмотр событий изменения инфраструктуры (ТЗ 4.1.10).
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session as DbSession

from ..db import repository
from ..db.models import User
from .deps import get_db, require_role

router = APIRouter(tags=["audit"])


def _event_dto(event) -> dict:
    """! Представление события аудита для API."""
    ts = event.ts.isoformat() if event.ts else None
    return {
        "id": event.id,
        "ts": ts,
        "username": event.username,
        "action": event.action,
        "object": event.object_ref,
        "result": event.result,
        "detail": event.detail,
    }


@router.get("/audit/events")
def list_audit_events(
    limit: int = Query(100, ge=1, le=1000),
    username: Optional[str] = Query(None, description="Фильтр по пользователю"),
    action: Optional[str] = Query(None, description="Фильтр по действию, напр. vm.create"),
    db: DbSession = Depends(get_db),
    _: User = Depends(require_role("admin")),
) -> List[dict]:
    """! Журнал аудита платформы, новые события первыми (только admin)."""
    return [_event_dto(e) for e in repository.list_audit(db, limit=limit,
                                                         username=username, action=action)]
