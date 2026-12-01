"""! Модульные тесты IP-адресов ВМ (гостевой агент) и консольного билета (.vv)."""
import httpx
import pytest

from backend.app.zvirt.client import ZvirtClient
from backend.app.zvirt.errors import ZvirtNotFoundError
from backend.app.zvirt.mappers import ip_addresses, render_vv_file
from backend.app.zvirt.service import ZvirtService

ENGINE = "https://engine.test"


class StubTokens:
    def get_token(self) -> str:
        return "t"

    def invalidate(self) -> None:
        pass


def make_service(handler) -> ZvirtService:
    client = ZvirtClient(engine_url=ENGINE, token_provider=StubTokens(),
                         transport=httpx.MockTransport(handler))
    return ZvirtService(client)


VM_UP = {
    "id": "vm-1", "name": "lab1-vm1", "status": "up", "memory": "2147483648",
    "cpu": {"topology": {"sockets": "1", "cores": "2"}},
    "fqdn": "lab1-vm1.lab.local",
    "guest_operating_system": {
        "distribution": "RED OS", "architecture": "x86_64",
        "kernel": {"version": {"full_version": "5.15.x"}},
    },
    "display": {"type": "vnc", "address": "192.168.31.10", "port": "5901", "secure_port": "5902"},
}
NICS = {"nic": [{"id": "nic-1", "name": "nic0", "mac": {"address": "00:1a:4a:16:01:54"}}]}
REPORTED = {"reported_device": [
    {"ips": {"ip": [{"address": "192.168.31.50", "version": "4"},
                    {"address": "fe80::1", "version": "6"}]}},
]}


def handler(request):
    path = request.url.path
    if path.endswith("/vms/vm-1/nics"):
        return httpx.Response(200, json=NICS)
    if path.endswith("/nics/nic-1/reporteddevices"):
        return httpx.Response(200, json=REPORTED)
    if path.endswith("/vms/vm-1/ticket"):
        return httpx.Response(200, json={"ticket": {"value": "secret-ticket", "expiry": "120"}})
    if path.endswith("/vms/vm-1"):
        return httpx.Response(200, json=VM_UP)
    if path.endswith("/vms"):
        return httpx.Response(200, json={"vm": [VM_UP]})
    return httpx.Response(404, json={"fault": {"detail": "not found"}})


def test_ip_addresses_filters_ipv4():
    ips = ip_addresses(REPORTED["reported_device"][0])
    assert ips == ["192.168.31.50"]  # IPv6 link-local не включается


def test_get_vm_enriched_with_ips_and_guest_os():
    service = make_service(handler)
    vm = service.get_vm("vm-1")
    assert vm["ips"] == ["192.168.31.50"]
    assert vm["nics"][0]["mac"] == "00:1a:4a:16:01:54"
    assert vm["nics"][0]["ips"] == ["192.168.31.50"]
    assert vm["fqdn"] == "lab1-vm1.lab.local"
    assert vm["guest_os"]["distribution"] == "RED OS"
    assert vm["display"]["secure_port"] == 5902


def test_list_vms_includes_ips_for_running():
    service = make_service(handler)
    vms = service.list_vms()
    assert vms[0]["ips"] == ["192.168.31.50"]


def test_list_vms_down_vm_has_no_ips():
    def down_handler(request):
        vm = dict(VM_UP, status="down")
        if request.url.path.endswith("/vms"):
            return httpx.Response(200, json={"vm": [vm]})
        return httpx.Response(404, json={})
    service = make_service(down_handler)
    assert service.list_vms()[0]["ips"] == []


def test_console_ticket_and_vv_file():
    service = make_service(handler)
    console = service.create_console_ticket("vm-1")
    assert console["ticket"] == "secret-ticket"
    assert console["type"] == "vnc"
    vv = render_vv_file(console)
    assert vv.startswith("[virt-viewer]")
    assert "type=vnc" in vv and "host=192.168.31.10" in vv
    assert "port=5901" in vv and "tls-port=5902" in vv
    assert "password=secret-ticket" in vv
    assert "delete-this-file=1" in vv


def test_console_ticket_requires_running_vm():
    def down_handler(request):
        if request.url.path.endswith("/vms/vm-1"):
            return httpx.Response(200, json=dict(VM_UP, status="down", display={}))
        return httpx.Response(404, json={})
    service = make_service(down_handler)
    with pytest.raises(ZvirtNotFoundError, match="консоль"):
        service.create_console_ticket("vm-1")
