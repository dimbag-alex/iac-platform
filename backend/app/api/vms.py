"""!
@file vms.py
@brief Эндпоинты централизованного управления виртуальными машинами (п. 2.1 ТЗ).

Мутирующие операции требуют роли operator и фиксируются в журнале аудита
(ТЗ 4.1.10); чтение доступно роли viewer.
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session as DbSession

from ..db import repository
from ..db.models import User
from ..schemas import VM_ACTIONS, VmCreateRequest
from ..zvirt import ZvirtError, ZvirtNotFoundError, ZvirtService
from .deps import get_db, raise_http, require_role, require_service

router = APIRouter(tags=["virtual-machines"])


@router.get("/vms")
def list_vms(
    search: Optional[str] = Query(None, description="Критерии поиска zVirt, напр. name=lab1-*"),
    service: ZvirtService = Depends(require_service),
    _: User = Depends(require_role("viewer")),
) -> List[dict]:
    """! Список виртуальных машин с состоянием."""
    try:
        return service.list_vms(search=search)
    except ZvirtError as exc:
        raise_http(exc)


@router.post("/vms", status_code=201)
def create_vm(
    request: VmCreateRequest,
    service: ZvirtService = Depends(require_service),
    db: DbSession = Depends(get_db),
    user: User = Depends(require_role("operator")),
) -> dict:
    """! Создание ВМ из шаблона с диском, vNIC и опциональным ISO."""
    try:
        existing = service.find_vm_by_name(request.name)
        if existing:
            return service.get_vm(existing["id"])
        result = service.create_vm(request)
    except ZvirtError as exc:
        repository.record_audit(db, user.username, "vm.create",
                                object_ref=request.name, result="error", detail=str(exc))
        raise_http(exc)
    repository.record_audit(db, user.username, "vm.create", object_ref=request.name)
    return result


@router.get("/vms/{vm_id}")
def get_vm(vm_id: str, service: ZvirtService = Depends(require_service),
           _: User = Depends(require_role("viewer"))) -> dict:
    """! Детальная информация о ВМ."""
    try:
        return service.get_vm(vm_id)
    except ZvirtError as exc:
        raise_http(exc)


@router.get("/vms/{vm_id}/console")
def vm_console(
    vm_id: str,
    service: ZvirtService = Depends(require_service),
    db: DbSession = Depends(get_db),
    user: User = Depends(require_role("viewer")),
):
    """!
    @brief Файл подключения к графической консоли ВМ (.vv, virt-viewer).

    Платформа запрашивает одноразовый билет у гипервизора и отдаёт
    готовый файл: пользователь получает консоль своего стенда, не имея
    учётной записи zVirt (ТЗ 4.3.4 — VNC/SPICE; доступ фиксируется в аудите).
    """
    from fastapi.responses import Response

    from ..zvirt import mappers as _mappers

    try:
        console = service.create_console_ticket(vm_id)
    except ZvirtError as exc:
        repository.record_audit(db, user.username, "vm.console",
                                object_ref=vm_id, result="error", detail=str(exc))
        raise_http(exc)
    repository.record_audit(db, user.username, "vm.console",
                            object_ref=console["vm_name"], detail=console["type"])
    body = _mappers.render_vv_file(console)
    return Response(
        content=body,
        media_type="application/x-virt-viewer",
        headers={
            "Content-Disposition": f'attachment; filename="{console["vm_name"]}.vv"',
            "X-Console-Type": console["type"],
            "X-Console-Expiry": str(console["expiry_seconds"]),
        },
    )


@router.post("/vms/{vm_id}/actions/{action}")
def vm_action(
    vm_id: str,
    action: str,
    service: ZvirtService = Depends(require_service),
    db: DbSession = Depends(get_db),
    user: User = Depends(require_role("operator")),
) -> dict:
    """!
    @brief Действие жизненного цикла ВМ.
    Допустимые действия: start, stop, shutdown, reboot, suspend, reset.
    """
    if action not in VM_ACTIONS:
        raise_http(ZvirtNotFoundError(f"действие '{action}' (допустимы: {', '.join(VM_ACTIONS)})"))
    try:
        result = service.vm_action(vm_id, action)
    except ZvirtError as exc:
        repository.record_audit(db, user.username, f"vm.{action}",
                                object_ref=vm_id, result="error", detail=str(exc))
        raise_http(exc)
    repository.record_audit(db, user.username, f"vm.{action}", object_ref=vm_id)
    return result


@router.delete("/vms/{vm_id}")
def delete_vm(vm_id: str, service: ZvirtService = Depends(require_service),
              db: DbSession = Depends(get_db),
              user: User = Depends(require_role("operator"))) -> dict:
    """! Удаление ВМ (вывод из эксплуатации)."""
    try:
        service.delete_vm(vm_id)
    except ZvirtError as exc:
        repository.record_audit(db, user.username, "vm.delete",
                                object_ref=vm_id, result="error", detail=str(exc))
        raise_http(exc)
    repository.record_audit(db, user.username, "vm.delete", object_ref=vm_id)
    return {"status": "deleted", "id": vm_id}
