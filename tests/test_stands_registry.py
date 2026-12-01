"""! Тесты реестра стендов: версионирование спецификаций, откат, drift (ТЗ 4.2.3)."""
import pytest
from fastapi.testclient import TestClient

from backend.app.api import deps
from backend.app.db.models import User
from backend.app.main import create_app

from test_service_inventory import CREATE_FLOWS, make_service

SPEC_V1 = "stand: lab9\nstorage_domain: zhost-Local\nnetwork: ovirtmgmt\nvms:\n  - name: lab9-vm1\n"
SPEC_V2 = ("stand: lab9\nstorage_domain: zhost-Local\nnetwork: ovirtmgmt\nvms:\n"
           "  - name: lab9-vm1\n  - name: lab9-vm2\n")


@pytest.fixture()
def client():
    app = create_app()
    deps.configure_database("sqlite://", seed_admin_password="adminpw")
    app.dependency_overrides[deps.require_service] = lambda: make_service(CREATE_FLOWS)
    app.dependency_overrides[deps.get_current_user] = \
        lambda: User(username="tester", role="admin")
    with TestClient(app) as test_client:
        yield test_client


def test_apply_saves_version_and_registry(client):
    response = client.post("/api/v1/stands/apply", json={"yaml": SPEC_V1})
    assert response.status_code == 200
    assert response.json()["version"] == 1
    stands = client.get("/api/v1/stands").json()
    assert stands == [{"stand": "lab9", "version": 1, "applied_by": "tester",
                       "created_at": stands[0]["created_at"]}]


def test_versions_history(client):
    client.post("/api/v1/stands/apply", json={"yaml": SPEC_V1})
    client.post("/api/v1/stands/apply", json={"yaml": SPEC_V2})
    versions = client.get("/api/v1/stands/lab9/versions").json()
    assert [v["version"] for v in versions] == [2, 1]
    assert "lab9-vm2" in versions[0]["yaml"]


def test_versions_unknown_stand_404(client):
    assert client.get("/api/v1/stands/ghost/versions").status_code == 404


def test_rollback_to_previous_version(client):
    client.post("/api/v1/stands/apply", json={"yaml": SPEC_V1})
    client.post("/api/v1/stands/apply", json={"yaml": SPEC_V2})
    response = client.post("/api/v1/stands/lab9/rollback")
    assert response.status_code == 200
    body = response.json()
    assert body["rolled_back_to"] == 1 and body["version"] == 3
    # История линейна: откат записан новой версией с содержимым v1
    versions = client.get("/api/v1/stands/lab9/versions").json()
    assert [v["version"] for v in versions] == [3, 2, 1]
    assert "lab9-vm2" not in versions[0]["yaml"]


def test_rollback_without_previous_version_409(client):
    client.post("/api/v1/stands/apply", json={"yaml": SPEC_V1})
    assert client.post("/api/v1/stands/lab9/rollback").status_code == 409
    assert client.post("/api/v1/stands/ghost/rollback").status_code == 404


def test_drift_detection(client):
    client.post("/api/v1/stands/apply", json={"yaml": SPEC_V1})
    drift = client.get("/api/v1/stands/lab9/drift").json()
    # ВМ lab9-vm1 есть в спецификации, но не в моковом гипервизоре
    assert drift["missing"] == ["lab9-vm1"]
    assert drift["unexpected"] == []
    assert not drift["in_sync"]
    assert client.get("/api/v1/stands/ghost/drift").status_code == 404


def test_destroy_is_audited(client):
    client.post("/api/v1/stands/apply", json={"yaml": SPEC_V1})
    client.post("/api/v1/stands/destroy", json={"yaml": SPEC_V1})
    events = client.get("/api/v1/audit/events").json()
    assert {e["action"] for e in events} >= {"stand.apply", "stand.destroy"}
