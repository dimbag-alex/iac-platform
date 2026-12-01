"""! Модульные тесты подсистемы оркестрации IaC: генератор, хранилище, runner."""
import pytest

from backend.app.orchestration import (
    ArtifactStore,
    render_all,
    render_ansible_playbook,
    render_terraform,
)
from backend.app.orchestration.runner import detect_tools
from backend.app.schemas import load_stand_spec

SPEC_YAML = """
stand: lab9
cluster: Default
storage_domain: data1
network: ovirtmgmt
defaults:
  memory_mib: 2048
  vcpu: 2
  disk_gib: 10
vms:
  - name: lab9-web
    template: redos8.0.3-base
    start: true
  - name: lab9-db
    template: Blank
    iso: redos8.0.3
    memory_mib: 4096
"""


@pytest.fixture
def spec():
    return load_stand_spec(SPEC_YAML)


# --- Генератор Terraform -----------------------------------------------------

def test_terraform_contains_provider_and_resources(spec):
    tf = render_terraform(spec)
    assert 'source  = "oVirt/ovirt"' in tf
    assert 'resource "ovirt_vm" "lab9_web"' in tf
    assert 'resource "ovirt_vm" "lab9_db"' in tf
    assert 'resource "ovirt_nic" "lab9_web_nic0"' in tf
    assert "memory      = 2147483648" in tf  # 2048 MiB в байтах
    assert "cpu_cores   = 2" in tf
    assert 'variable "ovirt_password" { type = string sensitive = true }' in tf


def test_terraform_no_plaintext_secrets(spec):
    tf = render_terraform(spec)
    assert "admin@" not in tf
    assert 'password = "' not in tf  # только ссылка на sensitive-переменную


# --- Генератор Ansible ---------------------------------------------------------

def test_ansible_playbook_tasks_per_vm(spec):
    pb = render_ansible_playbook(spec)
    assert pb.count("Ожидание SSH") == 2
    assert 'name: "lab9-web"' in pb
    assert "ansible.builtin.hostname" in pb


def test_render_all_returns_three_artifacts(spec):
    files = render_all(spec)
    assert set(files) == {"main.tf", "playbook.yml", "inventory.ovirt.yml"}
    assert "plugin: ovirt.ovirt.ovirt" in files["inventory.ovirt.yml"]
    assert "name=lab9-*" in files["inventory.ovirt.yml"]


# --- Хранилище артефактов -------------------------------------------------------

def test_store_save_list_read_roundtrip(tmp_path, spec):
    store = ArtifactStore(tmp_path)
    store.save("lab9", 1, render_all(spec))
    store.save("lab9", 2, render_all(spec))
    assert store.list_versions("lab9") == [1, 2]
    assert set(store.list_files("lab9", 2)) == {"main.tf", "playbook.yml", "inventory.ovirt.yml"}
    assert "ovirt_vm" in store.read("lab9", 1, "main.tf")
    assert store.read("lab9", 3, "main.tf") is None
    assert store.list_versions("unknown") == []


def test_store_rejects_path_traversal(tmp_path):
    store = ArtifactStore(tmp_path)
    with pytest.raises(ValueError):
        store.save("../escape", 1, {"main.tf": "x"})
    with pytest.raises(ValueError):
        store.save("lab9", 1, {"../../etc/passwd": "x"})
    assert store.read("lab9", 1, "../secret") is None


# --- Обнаружение инструментов ----------------------------------------------------

def test_detect_tools_returns_toolchain():
    chain = detect_tools()
    # Не зависим от окружения: важен лишь контракт возвращаемого значения.
    assert chain.terraform_available == (chain.terraform is not None)
