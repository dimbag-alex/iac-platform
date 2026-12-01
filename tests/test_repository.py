"""! Тесты репозиториев подсистемы хранения данных (in-memory SQLite)."""
import pytest

from backend.app.db import repository
from backend.app.db.database import init_schema, make_engine, make_session_factory
from backend.app.security import hash_password


@pytest.fixture()
def db():
    """! Сессия чистой in-memory БД на каждый тест."""
    engine = make_engine("sqlite://")
    init_schema(engine)
    factory = make_session_factory(engine)
    session = factory()
    yield session
    session.close()


class TestUsers:
    def test_create_and_get(self, db):
        repository.create_user(db, "ivan", hash_password("pw"), "operator")
        user = repository.get_user(db, "ivan")
        assert user.role == "operator" and not user.locked
        assert repository.get_user(db, "nobody") is None

    def test_list_sorted(self, db):
        for name in ("b-user", "a-user"):
            repository.create_user(db, name, hash_password("pw"), "viewer")
        assert [u.username for u in repository.list_users(db)] == ["a-user", "b-user"]

    def test_update_only_passed_fields(self, db):
        user = repository.create_user(db, "ivan", hash_password("pw"), "viewer")
        repository.update_user(db, user, role="operator")
        assert user.role == "operator" and user.password_hash is not None
        repository.update_user(db, user, locked=True)
        assert user.locked
        user.failed_attempts = 4
        repository.update_user(db, user, locked=False)
        assert not user.locked and user.failed_attempts == 0

    def test_delete_removes_sessions(self, db):
        repository.create_user(db, "ivan", hash_password("pw"), "viewer")
        repository.create_session(db, "ivan", ttl_hours=1)
        repository.delete_user(db, repository.get_user(db, "ivan"))
        assert repository.list_users(db) == []

    def test_count_admins(self, db):
        assert repository.count_admins(db) == 0
        repository.create_user(db, "root", hash_password("pw"), "admin")
        assert repository.count_admins(db) == 1


class TestSessions:
    def test_create_and_validate(self, db):
        repository.create_user(db, "ivan", hash_password("pw"), "viewer")
        session = repository.create_session(db, "ivan", ttl_hours=1)
        assert repository.get_valid_session(db, session.token).username == "ivan"
        assert repository.get_valid_session(db, "no-such-token") is None

    def test_expired_session_is_deleted(self, db):
        repository.create_user(db, "ivan", hash_password("pw"), "viewer")
        session = repository.create_session(db, "ivan", ttl_hours=-1)  # уже истекла
        assert repository.get_valid_session(db, session.token) is None

    def test_logout(self, db):
        session = repository.create_session(db, "ivan", ttl_hours=1)
        repository.delete_session(db, session.token)
        assert repository.get_valid_session(db, session.token) is None


class TestStandVersions:
    def test_versions_increment(self, db):
        assert repository.save_stand_version(db, "lab1", "stand: lab1\n", "op") == 1
        assert repository.save_stand_version(db, "lab1", "stand: lab1 # v2\n", "op") == 2
        assert repository.save_stand_version(db, "lab2", "stand: lab2\n", "op") == 1

    def test_latest_and_specific_version(self, db):
        repository.save_stand_version(db, "lab1", "v1", "op")
        repository.save_stand_version(db, "lab1", "v2", "op")
        assert repository.get_stand_version(db, "lab1").yaml == "v2"
        assert repository.get_stand_version(db, "lab1", version=1).yaml == "v1"
        assert repository.get_stand_version(db, "lab1", version=9) is None
        assert repository.get_stand_version(db, "nope") is None

    def test_list_stands_returns_latest_only(self, db):
        repository.save_stand_version(db, "lab1", "v1", "op")
        repository.save_stand_version(db, "lab1", "v2", "op")
        repository.save_stand_version(db, "lab2", "v1", "op")
        stands = {s.stand: s.version for s in repository.list_stands(db)}
        assert stands == {"lab1": 2, "lab2": 1}


class TestAudit:
    def test_record_and_list_newest_first(self, db):
        repository.record_audit(db, "op", "vm.create", object_ref="vm1")
        repository.record_audit(db, "op", "vm.delete", object_ref="vm1", result="error")
        events = repository.list_audit(db)
        assert [e.action for e in events] == ["vm.delete", "vm.create"]
        assert events[0].result == "error"

    def test_filters(self, db):
        repository.record_audit(db, "op", "vm.create")
        repository.record_audit(db, "admin", "user.create")
        assert len(repository.list_audit(db, username="admin")) == 1
        assert len(repository.list_audit(db, action="vm.create")) == 1
        assert len(repository.list_audit(db, limit=1)) == 1

    def test_detail_is_truncated(self, db):
        repository.record_audit(db, "op", "x", detail="d" * 5000)
        assert len(repository.list_audit(db)[0].detail) == 2000
