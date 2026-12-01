"""!
@file stands.py
@brief Эндпоинты декларативного управления стендами (IaC, п. 2.1 и 4.2.3 ТЗ).

Спецификация стенда передаётся в теле запроса как YAML (text/yaml)
или как уже разобранный JSON-объект той же структуры.
Применённые спецификации версионируются в БД: поддерживаются реестр стендов,
история версий, откат на предыдущую версию и проверка соответствия (drift).
"""
from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import ValidationError
from sqlalchemy.orm import Session as DbSession

from ..db import repository
from ..db.models import User
from ..schemas import StandSpec, load_stand_spec
from ..zvirt import ZvirtError, ZvirtService
from .deps import get_db, raise_http, require_role, require_service

router = APIRouter(tags=["stands"])


def _parse_spec(payload: dict) -> StandSpec:
    """! Валидация тела запроса как спецификации стенда."""
    try:
        if isinstance(payload, dict) and "yaml" in payload:
            return load_stand_spec(str(payload["yaml"]))
        return StandSpec(**payload)
    except (ValidationError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=f"Некорректная спецификация стенда: {exc}")


@router.post("/stands/preview")
def preview_stand(
    payload: dict = Body(...),
    service: ZvirtService = Depends(require_service),
    _: User = Depends(require_role("viewer")),
) -> dict:
    """!
    @brief Предпросмотр применения спецификации: что будет создано.

    Ничего не изменяет в гипервизоре — только сопоставляет желаемое
    состояние с фактическим (аналог terraform plan).
    """
    spec = _parse_spec(payload)
    try:
        plan = []
        for vm in spec.resolved_vms():
            existing = service.find_vm_by_name(vm.name)
            plan.append(
                {
                    "name": vm.name,
                    "action": "skip (уже существует)" if existing else "create",
                    "memory_mib": vm.memory_mib,
                    "vcpu": vm.vcpu,
                    "disk_gib": vm.disk_gib,
                    "template": vm.template,
                    "iso": vm.iso,
                    "start": vm.start,
                    "current_status": existing["status"] if existing else None,
                }
            )
        return {"stand": spec.stand, "plan": plan}
    except ZvirtError as exc:
        raise_http(exc)


@router.post("/stands/apply")
def apply_stand(
    payload: dict = Body(...),
    service: ZvirtService = Depends(require_service),
    db: DbSession = Depends(get_db),
    user: User = Depends(require_role("operator")),
) -> dict:
    """!
    @brief Идемпотентное развёртывание стенда по спецификации.

    Применённая спецификация сохраняется в БД как новая версия
    (версионирование конфигураций, ТЗ 4.2.3).
    """
    spec = _parse_spec(payload)
    try:
        report = service.apply_stand(spec)
    except ZvirtError as exc:
        repository.record_audit(db, user.username, "stand.apply",
                                object_ref=spec.stand, result="error", detail=str(exc))
        raise_http(exc)
    version = repository.save_stand_version(
        db, spec.stand, _spec_source(payload), user.username)
    repository.record_audit(db, user.username, "stand.apply", object_ref=spec.stand,
                            detail=f"version={version} created={report['created']}")
    return {**report, "version": version}


@router.post("/stands/destroy")
def destroy_stand(
    payload: dict = Body(...),
    service: ZvirtService = Depends(require_service),
    db: DbSession = Depends(get_db),
    user: User = Depends(require_role("operator")),
) -> dict:
    """! Вывод стенда из эксплуатации: остановка и удаление ВМ спецификации."""
    spec = _parse_spec(payload)
    try:
        report = service.destroy_stand(spec)
    except ZvirtError as exc:
        repository.record_audit(db, user.username, "stand.destroy",
                                object_ref=spec.stand, result="error", detail=str(exc))
        raise_http(exc)
    repository.record_audit(db, user.username, "stand.destroy", object_ref=spec.stand,
                            detail=f"deleted={report['deleted']}")
    return report


def _spec_source(payload: dict) -> str:
    """! Исходный текст спецификации для хранения (YAML или сериализованный JSON)."""
    if isinstance(payload, dict) and "yaml" in payload:
        return str(payload["yaml"])
    import yaml as _yaml

    return _yaml.safe_dump(payload, allow_unicode=True, sort_keys=False)


# ---------- Реестр стендов, версии, откат, drift (ТЗ 4.2.3) ----------

@router.get("/stands")
def list_stands(
    db: DbSession = Depends(get_db),
    _: User = Depends(require_role("viewer")),
) -> list:
    """! Реестр известных платформе стендов (последние версии спецификаций)."""
    return [
        {"stand": row.stand, "version": row.version, "applied_by": row.applied_by,
         "created_at": row.created_at.isoformat() if row.created_at else None}
        for row in repository.list_stands(db)
    ]


@router.get("/stands/{stand}/versions")
def list_stand_versions(
    stand: str,
    db: DbSession = Depends(get_db),
    _: User = Depends(require_role("viewer")),
) -> list:
    """! История версий спецификации стенда (новые первыми)."""
    if repository.get_stand_version(db, stand) is None:
        raise HTTPException(status_code=404, detail=f"Стенд '{stand}' не найден в реестре")
    return _versions(db, stand)


def _versions(db: DbSession, stand: str) -> list:
    """! Все версии спецификации стенда, новые первыми."""
    from ..db.models import StandSpecVersion

    rows = (
        db.query(StandSpecVersion)
        .filter(StandSpecVersion.stand == stand)
        .order_by(StandSpecVersion.version.desc())
        .all()
    )
    return [
        {"stand": r.stand, "version": r.version, "applied_by": r.applied_by,
         "created_at": r.created_at.isoformat() if r.created_at else None, "yaml": r.yaml}
        for r in rows
    ]


@router.post("/stands/{stand}/rollback")
def rollback_stand(
    stand: str,
    service: ZvirtService = Depends(require_service),
    db: DbSession = Depends(get_db),
    user: User = Depends(require_role("operator")),
) -> dict:
    """!
    @brief Откат стенда на предыдущую версию спецификации (ТЗ 4.2.3).

    Применяет версию (latest-1) как новую: история остаётся линейной.
    """
    current = repository.get_stand_version(db, stand)
    if current is None:
        raise HTTPException(status_code=404, detail=f"Стенд '{stand}' не найден в реестре")
    if current.version < 2:
        raise HTTPException(status_code=409, detail="Нет предыдущей версии для отката")
    previous = repository.get_stand_version(db, stand, version=current.version - 1)
    spec = _parse_spec({"yaml": previous.yaml})
    try:
        report = service.apply_stand(spec)
    except ZvirtError as exc:
        repository.record_audit(db, user.username, "stand.rollback",
                                object_ref=stand, result="error", detail=str(exc))
        raise_http(exc)
    version = repository.save_stand_version(db, stand, previous.yaml, user.username)
    repository.record_audit(db, user.username, "stand.rollback", object_ref=stand,
                            detail=f"{current.version} -> {previous.version} (как v{version})")
    return {**report, "rolled_back_to": previous.version, "version": version}


@router.get("/stands/{stand}/drift")
def stand_drift(
    stand: str,
    service: ZvirtService = Depends(require_service),
    db: DbSession = Depends(get_db),
    _: User = Depends(require_role("viewer")),
) -> dict:
    """!
    @brief Проверка соответствия стенда сохранённой спецификации (drift).

    Сравнивает ВМ последней версии спецификации с фактическим состоянием
    гипервизора: отсутствующие и лишние ВМ (по префиксу имени стенда).
    """
    row = repository.get_stand_version(db, stand)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Стенд '{stand}' не найден в реестре")
    spec = _parse_spec({"yaml": row.yaml})
    expected = {vm.name for vm in spec.resolved_vms()}
    try:
        actual = {vm["name"] for vm in service.list_vms()
                  if vm["name"].startswith(f"{stand}-")}
    except ZvirtError as exc:
        raise_http(exc)
    return {
        "stand": stand,
        "version": row.version,
        "missing": sorted(expected - actual),
        "unexpected": sorted(actual - expected),
        "in_sync": expected == actual,
    }
