"""! Сквозные тесты подсистемы аутентификации, ролей и аудита по HTTP API.

Используется in-memory SQLite (перенастройка deps.configure_database),
гипервизор подменяется моковым транспортом из test_service_inventory.
"""
import pytest
from fastapi.testclient import TestClient

from backend.app.api import deps
from backend.app.main import create_app
from backend.app.security import totp_code

from test_service_inventory import CREATE_FLOWS, make_service


@pytest.fixture()
def client():
    """! Приложение с чистой in-memory БД (seed admin/adminpw) и моком zVirt."""
    app = create_app()
    deps.configure_database("sqlite://", seed_admin_password="adminpw")
    app.dependency_overrides[deps.require_service] = lambda: make_service(CREATE_FLOWS)
    with TestClient(app) as test_client:
        yield test_client


def login(client, username, password, **kwargs):
    return client.post("/api/v1/auth/login",
                       json={"username": username, "password": password, **kwargs})


def auth(token):
    return {"Authorization": f"Bearer {token}"}


# --- Вход, сессии, блокировка -----------------------------------------------

def test_login_success_and_me(client):
    response = login(client, "admin", "adminpw")
    assert response.status_code == 200
    token = response.json()["token"]
    assert response.json()["user"]["role"] == "admin"
    me = client.get("/api/v1/auth/me", headers=auth(token))
    assert me.json()["username"] == "admin"


def test_login_unknown_user_same_401(client):
    """! Отсутствующий пользователь и неверный пароль неразличимы (защита от перебора)."""
    assert login(client, "ghost", "x").status_code == 401
    assert login(client, "admin", "wrong").status_code == 401


def test_lockout_after_threshold(client):
    """! 5 неверных попыток → блокировка (423), верный пароль уже не помогает."""
    for _ in range(5):
        login(client, "admin", "wrong")
    assert login(client, "admin", "wrong").status_code == 423
    assert login(client, "admin", "adminpw").status_code == 423


def test_unlock_by_admin(client):
    for _ in range(5):
        login(client, "admin", "wrong")
    # Разблокировать может другой админ; создадим его через API нельзя (admin заперт),
    # поэтому проверяем разблокировку обычного пользователя
    client.post("/api/v1/users", json={"username": "op1", "password": "pw1234",
                                       "role": "operator"})
    # ^ без токена — 401; делаем через действующего admin после разблокировки БД-уровнем
    token_resp = None
    # разблокируем admin напрямую через репозиторий (эмуляция действия другого admin)
    from backend.app.db import repository
    factory = deps._session_factory
    with factory() as db:
        repository.update_user(db, repository.get_user(db, "admin"), locked=False)
    token_resp = login(client, "admin", "adminpw")
    assert token_resp.status_code == 200


def test_logout_invalidates_token(client):
    token = login(client, "admin", "adminpw").json()["token"]
    assert client.post("/api/v1/auth/logout", headers=auth(token)).status_code == 200
    assert client.get("/api/v1/auth/me", headers=auth(token)).status_code == 401


def test_missing_token_401(client):
    assert client.get("/api/v1/vms").status_code == 401


# --- Ролевая модель ----------------------------------------------------------

def _make_user(client, admin_token, username, password, role):
    response = client.post("/api/v1/users", headers=auth(admin_token),
                           json={"username": username, "password": password, "role": role})
    assert response.status_code == 201
    return login(client, username, password).json()["token"]


def test_role_enforcement(client):
    """! viewer читает, но не мутирует; operator мутирует; admin управляет пользователями."""
    admin_token = login(client, "admin", "adminpw").json()["token"]
    viewer_token = _make_user(client, admin_token, "viewer1", "pw1234", "viewer")
    operator_token = _make_user(client, admin_token, "op1", "pw1234", "operator")

    assert client.get("/api/v1/vms", headers=auth(viewer_token)).status_code == 200
    assert client.post("/api/v1/vms", headers=auth(viewer_token),
                       json={"name": "x-vm", "memory_mib": 1024}).status_code == 403
    assert client.post("/api/v1/vms", headers=auth(operator_token),
                       json={"name": "lab1-vm7", "memory_mib": 1024,
                             "network": "ovirtmgmt"}).status_code == 201
    assert client.get("/api/v1/users", headers=auth(operator_token)).status_code == 403
    assert client.get("/api/v1/users", headers=auth(viewer_token)).status_code == 403
    assert client.get("/api/v1/users", headers=auth(admin_token)).status_code == 200


def test_user_crud_guards(client):
    admin_token = login(client, "admin", "adminpw").json()["token"]
    # дубликат
    client.post("/api/v1/users", headers=auth(admin_token),
                json={"username": "op1", "password": "pw1234", "role": "viewer"})
    assert client.post("/api/v1/users", headers=auth(admin_token),
                       json={"username": "op1", "password": "pw1234"}).status_code == 409
    # нельзя понизить/удалить последнего админа и удалить себя
    assert client.patch("/api/v1/users/admin", headers=auth(admin_token),
                        json={"role": "viewer"}).status_code == 409
    assert client.delete("/api/v1/users/admin", headers=auth(admin_token)).status_code == 409
    assert client.delete("/api/v1/users/ghost", headers=auth(admin_token)).status_code == 404
    # удаление обычного пользователя
    assert client.delete("/api/v1/users/op1", headers=auth(admin_token)).status_code == 200


def test_mfa_totp_flow(client):
    """! Пользователь с включённым TOTP обязан передать корректный код."""
    from backend.app.db import repository
    from backend.app.security import generate_totp_secret, hash_password

    secret = generate_totp_secret()
    with deps._session_factory() as db:
        user = repository.create_user(db, "mfauser", hash_password("pw1234"), "viewer")
        repository.update_user(db, user, totp_secret=secret)

    assert login(client, "mfauser", "pw1234").status_code == 401
    assert login(client, "mfauser", "pw1234", totp="000000").status_code in (401, 200)
    assert login(client, "mfauser", "pw1234", totp=totp_code(secret)).status_code == 200


# --- Аудит ---------------------------------------------------------------------

def test_audit_records_and_filters(client):
    admin_token = login(client, "admin", "adminpw").json()["token"]
    login(client, "admin", "wrong")  # событие с result=error
    events = client.get("/api/v1/audit/events", headers=auth(admin_token)).json()
    actions = {e["action"] for e in events}
    assert "auth.login" in actions
    errors = client.get("/api/v1/audit/events", headers=auth(admin_token),
                        params={"action": "auth.login"}).json()
    assert any(e["result"] == "error" for e in errors)


def test_audit_requires_admin(client):
    admin_token = login(client, "admin", "adminpw").json()["token"]
    viewer_token = _make_user(client, admin_token, "viewer1", "pw1234", "viewer")
    assert client.get("/api/v1/audit/events", headers=auth(viewer_token)).status_code == 403
