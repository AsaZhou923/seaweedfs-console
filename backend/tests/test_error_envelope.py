"""Every API error handler returns the same JSON envelope."""
import sqlite3

import pytest
from fastapi.testclient import TestClient

from console import core, enhancements, storage
from console.config import Settings
from console.main import create_app
from console.security import AppError


@pytest.fixture
def client(tmp_path):
    settings = Settings(data_dir=tmp_path, database_path=tmp_path / "errors.sqlite", admin_password="password",
                        csrf_signing_key="test-csrf", cursor_signing_key="test-cursor", dev_insecure_cookie=True,
                        allowed_origins=["http://testserver"])
    with TestClient(create_app(settings)) as value:
        login = value.post("/api/v1/auth/login", json={"username": "admin", "password": "password"},
                           headers={"Origin": "http://testserver"})
        assert login.status_code == 200, login.text
        yield value


def assert_envelope(response, status, code, message):
    assert response.status_code == status, response.text
    assert response.json() == {"error": {
        "code": code,
        "message": message,
        "request_id": response.headers["X-Request-ID"],
        "field": None,
        "retryable": False,
        "detail": {},
    }}
    assert response.headers["X-Request-ID"]


@pytest.mark.parametrize(
    ("error", "status", "code", "message"),
    [
        (AppError("SAMPLE", "sample", 418), 418, "SAMPLE", "sample"),
        (storage.StorageError("SECRET_ENDPOINT_FORBIDDEN", "not approved", 403), 403, "SECRET_ENDPOINT_FORBIDDEN", "not approved"),
        (enhancements.ValidationError("bad input"), 400, "VALIDATION_ERROR", "bad input"),
        (sqlite3.IntegrityError("UNIQUE constraint failed: private.column"), 409, "RESOURCE_CONFLICT", "资源重复或关联约束冲突"),
    ],
    ids=["app", "storage", "enhancement", "integrity"],
)
def test_raised_errors_share_the_standard_envelope(client, monkeypatch, error, status, code, message):
    def fail(_conn):
        raise error

    monkeypatch.setattr(core, "list_connections", fail)
    assert_envelope(client.get("/api/v1/connections"), status, code, message)


def test_request_validation_uses_the_standard_envelope_without_echoing_input(client):
    response = client.post("/api/v1/auth/login", json=["private-input"], headers={"Origin": "http://testserver"})
    assert_envelope(response, 422, "INVALID_REQUEST", "参数不符合接口约定")
    assert "private-input" not in response.text
