"""Datastore abstraction (NFR-009, section 8.3)."""

from app.repository.base import (
    ConflictError,
    Datastore,
    DatastoreUnavailableError,
    Document,
    NotFoundError,
    Repository,
    RepositoryError,
)
from app.settings import Settings

__all__ = [
    "ConflictError",
    "Datastore",
    "DatastoreUnavailableError",
    "Document",
    "NotFoundError",
    "Repository",
    "RepositoryError",
    "create_datastore",
]

# DS-009: collection names. TinyDB: tables; CouchDB: suffixes of COUCHDB_DATABASE.
CONFIGURATIONS = "configurations"
USERS = "users"
SESSIONS = "sessions"


def create_datastore(settings: Settings) -> Datastore:
    """Create the collections for the backend selected via `DATASTORE_BACKEND`."""
    if settings.datastore_backend == "couchdb":
        from app.repository.couchdb_repository import CouchDBConnection

        # Presence of these values is guaranteed by the settings validation (DS-004).
        assert settings.couchdb_url and settings.couchdb_user and settings.couchdb_password
        connection = CouchDBConnection(
            url=str(settings.couchdb_url),
            user=settings.couchdb_user,
            password=settings.couchdb_password.get_secret_value(),
        )
        database = settings.couchdb_database
        return Datastore(
            configurations=connection.repository(database),
            users=connection.repository(f"{database}_{USERS}"),
            sessions=connection.repository(f"{database}_{SESSIONS}"),
            close=connection.close,
        )

    from app.repository.tinydb_repository import TinyDBFile

    file = TinyDBFile(settings.tinydb_path)
    return Datastore(
        configurations=file.repository(CONFIGURATIONS),
        users=file.repository(USERS),
        sessions=file.repository(SESSIONS),
        close=file.close,
    )
