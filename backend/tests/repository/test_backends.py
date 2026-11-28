"""Backend-specific behavior that is outside the shared contract."""

import logging
import uuid
from pathlib import Path

import httpx2
import pytest

from app.repository import DatastoreUnavailableError, create_datastore
from app.repository.couchdb_repository import CouchDBConnection, CouchDBRepository
from app.repository.tinydb_repository import TinyDBFile, TinyDBRepository
from app.settings import Settings

pytestmark = pytest.mark.anyio


async def test_tinydb_persists_across_instances(tmp_path: Path):
    """Section 8.3: TinyDB data survives a restart (same file)."""
    path = tmp_path / "db.json"
    first = TinyDBFile(path)
    created = await first.repository("configurations").create({"name": "persisted"})
    await first.close()

    second = TinyDBFile(path)
    assert await second.repository("configurations").get(created.id) == created
    await second.close()


async def test_tinydb_creates_missing_directories(tmp_path: Path):
    """Section 8.3: TINYDB_PATH may point into a directory that does not exist yet."""
    file = TinyDBFile(tmp_path / "nested" / "dir" / "db.json")
    await file.repository("configurations").check()
    assert (tmp_path / "nested" / "dir" / "db.json").is_file()
    await file.close()


def test_tinydb_unusable_path_fails_immediately(tmp_path: Path):
    """DS-004: a TINYDB_PATH that cannot be created fails at startup."""
    blocker = tmp_path / "file"
    blocker.write_text("not a directory")
    with pytest.raises(OSError):
        TinyDBFile(blocker / "db.json")


async def test_couchdb_creates_missing_database(couchdb_server):
    """DS-005: a missing CouchDB database is created by the startup/readiness check."""
    database = f"test_{uuid.uuid4().hex}"
    auth = (couchdb_server.user, couchdb_server.password)
    db_url = f"{couchdb_server.url}/{database}"
    assert httpx2.get(db_url, auth=auth).status_code == 404

    connection = CouchDBConnection(couchdb_server.url, couchdb_server.user, couchdb_server.password)
    repo = connection.repository(database)
    await repo.check()
    await repo.check()  # idempotent
    assert httpx2.get(db_url, auth=auth).status_code == 200
    await connection.close()
    httpx2.delete(db_url, auth=auth)


async def test_couchdb_wrong_credentials_fail_check(couchdb_server):
    """DS-006: wrong credentials make the readiness check fail."""
    connection = CouchDBConnection(couchdb_server.url, couchdb_server.user, "wrong")
    with pytest.raises(DatastoreUnavailableError):
        await connection.repository("cloudinit").check()
    await connection.close()


async def test_couchdb_unreachable_fails_check_without_leaking_secrets(caplog):
    """DS-006, NFR-007: an unreachable server fails the check; the password is not exposed."""
    caplog.set_level(logging.DEBUG)
    connection = CouchDBConnection("http://127.0.0.1:1", "admin", "s3cret-pw", timeout=1)
    with pytest.raises(DatastoreUnavailableError) as excinfo:
        await connection.repository("cloudinit").check()
    await connection.close()
    assert "s3cret-pw" not in str(excinfo.value)
    assert "s3cret-pw" not in caplog.text


async def test_factory_selects_tinydb_by_default(tmp_path: Path, monkeypatch):
    """Section 8.3: DATASTORE_BACKEND defaults to tinydb."""
    monkeypatch.delenv("DATASTORE_BACKEND", raising=False)
    store = create_datastore(Settings(tinydb_path=tmp_path / "db.json"))
    assert isinstance(store.configurations, TinyDBRepository)
    await store.close()


async def test_factory_selects_couchdb():
    """Section 8.3: DATASTORE_BACKEND=couchdb selects the CouchDB backend."""
    settings = Settings(
        datastore_backend="couchdb",
        couchdb_url="http://couchdb:5984",
        couchdb_user="admin",
        couchdb_password="pw",
    )
    store = create_datastore(settings)
    for repository in (store.configurations, store.users, store.sessions):
        assert isinstance(repository, CouchDBRepository)
    await store.close()


async def test_tinydb_collections_share_one_file(tmp_path: Path):
    """DS-009: all collections are tables of the same TinyDB file and survive a restart."""
    path = tmp_path / "db.json"
    store = create_datastore(Settings(tinydb_path=path))
    config = await store.configurations.create({"name": "c"})
    user = await store.users.create({"username": "alice"})
    await store.close()

    store = create_datastore(Settings(tinydb_path=path))
    assert await store.configurations.get(config.id) == config
    assert await store.users.get(user.id) == user
    await store.close()


async def test_couchdb_creates_one_database_per_collection(couchdb_server):
    """DS-009, DS-005: CouchDB uses <COUCHDB_DATABASE>, ..._users and ..._sessions."""
    database = f"test_{uuid.uuid4().hex}"
    auth = (couchdb_server.user, couchdb_server.password)
    settings = Settings(
        datastore_backend="couchdb",
        couchdb_url=couchdb_server.url,
        couchdb_user=couchdb_server.user,
        couchdb_password=couchdb_server.password,
        couchdb_database=database,
    )
    store = create_datastore(settings)
    await store.check()
    await store.close()
    for name in (database, f"{database}_users", f"{database}_sessions"):
        assert httpx2.get(f"{couchdb_server.url}/{name}", auth=auth).status_code == 200
        httpx2.delete(f"{couchdb_server.url}/{name}", auth=auth)
