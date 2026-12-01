"""!
@file runner.py
@brief Исполнитель IaC-инструментов (ТЗ 4.3.3: terraform/ansible без модификации).

Инструменты вызываются штатным CLI поверх сгенерированных артефактов.
Доступность инструментов определяется в runtime; при отсутствии terraform
применение делегируется нативному драйверу API гипервизора (на уровень
выше — см. api/stands.py).
"""
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional

#: Ограничение времени применения terraform (защита от зависших операций).
TERRAFORM_TIMEOUT_SEC = 900


@dataclass(frozen=True)
class Toolchain:
    """! Обнаруженные на сервере CLI-инструменты оркестрации."""

    terraform: Optional[str]
    ansible_playbook: Optional[str]

    @property
    def terraform_available(self) -> bool:
        """! Terraform CLI доступен."""
        return self.terraform is not None


@dataclass(frozen=True)
class ExecutionResult:
    """! Итог исполнения IaC-инструмента."""

    engine: str
    ok: bool
    returncode: int = 0
    log: str = field(default="")


def detect_tools() -> Toolchain:
    """! Поиск terraform и ansible-playbook в PATH сервера."""
    return Toolchain(
        terraform=shutil.which("terraform"),
        ansible_playbook=shutil.which("ansible-playbook"),
    )


def terraform_apply(
    workdir: Path,
    env_vars: Dict[str, str],
    toolchain: Optional[Toolchain] = None,
) -> ExecutionResult:
    """!
    @brief Применение Terraform-конфигурации: init + apply -auto-approve.
    @param workdir Каталог версии стенда с main.tf.
    @param env_vars Переменные TF_VAR_* (url/username/password и id объектов).
    @param toolchain Результат detect_tools() (None — определить заново).
    @return ExecutionResult с объединённым журналом команд.
    """
    chain = toolchain or detect_tools()
    if not chain.terraform_available:
        raise FileNotFoundError("terraform CLI не найден в PATH сервера")
    log_parts = []
    for args in (["init", "-input=false", "-no-color"],
                 ["apply", "-auto-approve", "-input=false", "-no-color"]):
        proc = subprocess.run(
            [chain.terraform, *args],
            cwd=str(workdir),
            env={**_safe_env(), **env_vars},
            capture_output=True,
            text=True,
            timeout=TERRAFORM_TIMEOUT_SEC,
        )
        log_parts.append(f"$ terraform {' '.join(args)}\n{proc.stdout}{proc.stderr}")
        if proc.returncode != 0:
            return ExecutionResult(engine="terraform", ok=False,
                                   returncode=proc.returncode, log="\n".join(log_parts))
    return ExecutionResult(engine="terraform", ok=True, log="\n".join(log_parts))


def _safe_env() -> Dict[str, str]:
    """! Минимальное окружение для дочернего процесса (PATH, HOME)."""
    import os

    return {k: os.environ.get(k, "") for k in ("PATH", "HOME", "LANG")}
