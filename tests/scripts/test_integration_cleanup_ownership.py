"""Exercise actual integration entrypoints and their shared ownership cleanup."""

import importlib
import json
from types import SimpleNamespace

import pytest

from scripts.lib.integration_cleanup import cleanup_created_buckets


SCRIPTS = (
    "integration_conditional_delete", "integration_object_delete",
    "integration_table_preview", "integration_management_write",
)


@pytest.mark.parametrize("script,failure_stage", [
    (script, stage) for script in SCRIPTS for stage in ("create_rejected", "after_create")
] + [("integration_management_write", "unconfirmed_receipt")])
def test_run_cleans_only_buckets_created_before_failure(script, failure_stage, tmp_path, monkeypatch):
    module = importlib.import_module(f"scripts.{script}")
    created, cleaned = [], []
    local_state = tmp_path / "local-state"
    local_state.mkdir()

    def failure(*_args, **_kwargs):
        raise RuntimeError("synthetic integration failure")

    def create(bucket):
        if failure_stage == "create_rejected":
            failure()
        created.append(bucket)

    def cleanup(_s3, bucket, *_holds):
        cleaned.append(bucket)
        return "404"

    def response(body):
        return SimpleNamespace(status_code=200, json=lambda: body)

    class Client:
        def post(self, url, *, json, **_kwargs):
            if url.endswith("/auth/login"):
                return response({"csrf_token": "synthetic"})
            if url == "/api/v1/connections":
                return response({"id": "s3"})
            if url == "/api/v1/management/connections":
                return response({"id": "manager", "management_write_enabled": False})
            if url == "/api/v1/management/manager/buckets":
                create(json["name"])
                if failure_stage == "unconfirmed_receipt":
                    return response({"status": "needs_review", "result": {"confirmed": False}})
                return response({"status": "confirmed", "operation_id": "synthetic", "result": {"confirmed": True}})
            raise AssertionError(f"Unexpected test request {url}")

        def put(self, _url, *, json, **_kwargs):
            return response({"management_write_enabled": True, "permissions": json["permissions"]})

        get = staticmethod(failure)

    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(module, "load_secret", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(module, "s3_client", lambda *_args: SimpleNamespace(
        create_bucket=lambda **kwargs: create(kwargs["Bucket"]), put_bucket_versioning=failure, put_object=failure))
    monkeypatch.setattr(module.tempfile, "mkdtemp", lambda **_kwargs: str(local_state))
    if script == "integration_management_write":
        monkeypatch.setattr(module, "create_app", lambda _settings: object())
        monkeypatch.setattr(module, "TestClient", lambda _app: Client())
    else:
        monkeypatch.setattr(module, "create_app", failure)
    if script == "integration_table_preview":
        monkeypatch.setattr(module, "fixture_objects", lambda _bucket: {"fixture": (b"synthetic", "text/plain")})
    monkeypatch.setattr(module, "bucket_head_state", lambda *_args: "404")
    for name in ("cleanup_bucket", "delete_bucket_contents", "delete_owned_bucket_contents"):
        if hasattr(module, name):
            monkeypatch.setattr(module, name, cleanup)
    assert module.run(["--admin-url", "https://admin.example.test", "--s3-endpoint", "https://s3.example.test",
                       "--secrets-file", str(tmp_path / "unused-registry.json")]) == 1
    assert len(created) == (0 if failure_stage == "create_rejected" else 1)
    assert cleaned == (created if failure_stage == "after_create" else [])
    evidence = json.loads(next((tmp_path / "output").glob("*.json")).read_text(encoding="utf-8"))
    assert evidence["failure"]["type"] == ("AssertionError" if failure_stage == "unconfirmed_receipt" else "RuntimeError")
    if not cleaned:
        assert "skipped_creation_unconfirmed" in json.dumps(evidence["cleanup"])


@pytest.mark.parametrize("first_created,second_created", [(False, False), (True, False), (False, True), (True, True)])
@pytest.mark.parametrize("first_cleanup_fails", [False, True])
def test_shared_cleanup_preserves_each_buckets_ownership_and_attempts_other_owned_bucket(first_created, second_created, first_cleanup_fails):
    calls, evidence = [], {}

    def cleanup(bucket):
        calls.append(bucket)
        if bucket == "first" and first_cleanup_fails:
            raise RuntimeError("synthetic cleanup failure")
        return "404"

    cleanup_created_buckets(((first_created, "first", "first_result"), (second_created, "second", "second_result")),
                            cleanup, evidence)
    assert calls == [name for name, owned in (("first", first_created), ("second", second_created)) if owned]
    assert evidence["first_result"] == (
        {"status": "failed", "error_type": "RuntimeError"} if first_created and first_cleanup_fails
        else "404" if first_created else "skipped_creation_unconfirmed")
    assert evidence["second_result"] == ("404" if second_created else "skipped_creation_unconfirmed")
