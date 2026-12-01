"""!
@file orchestration/__init__.py
@brief Подсистема оркестрации IaC (ТЗ 4.2.3).

Автоматически генерирует Terraform-конфигурации (провайдер oVirt) и
Ansible-плейбуки из декларативной спецификации стенда, хранит их
версионированно (ТЗ 4.3.1) и применяет внешние инструменты без
модификации их исходного кода (ТЗ 4.3.3). Если CLI-инструменты
недоступны на сервере, применение выполняет нативный драйвер API
подсистемы интеграции с гипервизором (режим фиксируется в аудите).
"""
from .generator import render_all, render_ansible_playbook, render_terraform  # noqa: F401
from .runner import ExecutionResult, Toolchain, detect_tools, terraform_apply  # noqa: F401
from .store import ArtifactStore  # noqa: F401
