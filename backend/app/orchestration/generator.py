"""!
@file generator.py
@brief Генерация Terraform-конфигураций и Ansible-плейбуков из спецификации стенда.

Чистые функции рендеринга (без ввода-вывода и сети) — покрываются
модульными тестами. Генерируемые артефакты предназначены для применения
штатными CLI-инструментами (terraform, ansible-playbook) без модификации
их исходного кода (ТЗ 4.3.3).
"""
from typing import Dict

from ..schemas import StandSpec

#: Закреплённая версия провайдера oVirt для воспроизводимости (ТЗ 4.2.3).
OVIRT_PROVIDER_VERSION = "~> 2.1"


def _tf_name(vm_name: str) -> str:
    """! Имя ресурса Terraform: дефисы заменяются подчёркиваниями."""
    return vm_name.replace("-", "_")


def render_terraform(spec: StandSpec) -> str:
    """!
    @brief Рендерит main.tf стенда (провайдер oVirt).

    Конфигурация повторяет спецификацию: клонирование ВМ из шаблона,
    подключение к логической сети, параметры памяти/CPU. Параметры
    подключения к гипервизору передаются через переменные TF_VAR_*
    (секреты не попадают в файл).
    @param spec Валидированная спецификация стенда.
    @return Текст файла main.tf.
    """
    lines = [
        '# Сгенерировано IaC Platform из спецификации стенда. Не редактировать вручную:',
        '# повторное применение перезапишет файл (управляемый артефакт, ТЗ 4.2.3).',
        "terraform {",
        "  required_providers {",
        "    ovirt = {",
        '      source  = "oVirt/ovirt"',
        f'      version = "{OVIRT_PROVIDER_VERSION}"',
        "    }",
        "  }",
        "}",
        "",
        'variable "ovirt_url"      { type = string }',
        'variable "ovirt_username" { type = string }',
        'variable "ovirt_password" { type = string sensitive = true }',
        "",
        'provider "ovirt" {',
        "  url      = var.ovirt_url",
        "  username = var.ovirt_username",
        "  password = var.ovirt_password",
        "  tls      = false",
        "}",
        "",
    ]
    for vm in spec.resolved_vms():
        res = _tf_name(vm.name)
        lines += [
            f'resource "ovirt_vm" "{res}" {{',
            f'  name        = "{vm.name}"',
            f'  cluster_id  = var.ovirt_cluster_name  # "{spec.cluster}"',
            f'  template_id = var.ovirt_template_{res}  # "{vm.template}"',
            f"  memory      = {vm.memory_mib * 2 ** 20}",
            f"  cpu_cores   = {vm.vcpu}",
            f'  description = "{vm.description or f"ВМ стенда {spec.stand}"}"',
            "}",
            "",
            f'resource "ovirt_nic" "{res}_nic0" {{',
            f"  vm_id          = ovirt_vm.{res}.id",
            f'  name           = "nic0"',
            f'  vnic_profile_id = var.ovirt_vnic_profile  # "{spec.network}"',
            "}",
            "",
        ]
    lines += [
        'variable "ovirt_cluster_name" { type = string }',
        'variable "ovirt_vnic_profile" { type = string }',
        "",
    ]
    for vm in spec.resolved_vms():
        lines.append(f'variable "ovirt_template_{_tf_name(vm.name)}" {{ type = string }}')
    return "\n".join(lines) + "\n"


def render_ansible_playbook(spec: StandSpec) -> str:
    """!
    @brief Рендерит playbook.yml пост-конфигурации стенда.

    Плейбук ожидает доступности ВМ по SSH и задаёт hostname, соответствующий
    схеме именования платформы. Инвентарь формируется динамически плагином
    ovirt.ovirt.ovirt — список хостов не зашит в файл.
    @param spec Валидированная спецификация стенда.
    @return Текст файла playbook.yml.
    """
    lines = [
        "# Сгенерировано IaC Platform из спецификации стенда (управляемый артефакт).",
        f"# Стенд: {spec.stand}. Требуется коллекция ovirt.ovirt.",
        f'- name: "Пост-конфигурация стенда {spec.stand}"',
        '  hosts: "all"',
        "  gather_facts: false",
        "  tasks:",
    ]
    for vm in spec.resolved_vms():
        lines += [
            f'    - name: "Ожидание SSH на {vm.name}"',
            "      ansible.builtin.wait_for:",
            "        port: 22",
            '        host: "{{ ansible_host }}"',
            "        timeout: 600",
            "      delegate_to: localhost",
            f'    - name: "Hostname = {vm.name}"',
            "      ansible.builtin.hostname:",
            f'        name: "{vm.name}"',
        ]
    return "\n".join(lines) + "\n"


def render_inventory(spec: StandSpec) -> str:
    """!
    @brief Рендерит динамический инвентарь Ansible (ovirt.ovirt.ovirt).
    @return Текст файла inventory.ovirt.yml.
    """
    return (
        "# Динамический инвентарь Ansible по гипервизору (коллекция ovirt.ovirt).\n"
        "plugin: ovirt.ovirt.ovirt\n"
        f'ovirt_query: "name={spec.stand}-*"\n'
        "compose:\n"
        "  ansible_host: guest_ipv4\n"
        "keyed_groups: []\n"
    )


def render_all(spec: StandSpec) -> Dict[str, str]:
    """!
    @brief Полный комплект артефактов стенда: имя файла -> содержимое.
    @return Словарь с main.tf, playbook.yml, inventory.ovirt.yml.
    """
    return {
        "main.tf": render_terraform(spec),
        "playbook.yml": render_ansible_playbook(spec),
        "inventory.ovirt.yml": render_inventory(spec),
    }
