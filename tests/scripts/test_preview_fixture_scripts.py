from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[2]


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SyntheticS3:
    def __init__(self):
        self.calls = []
        self.closed = False
        self.fail_create = False

    def create_bucket(self, **kwargs):
        self.calls.append(("create_bucket", kwargs))
        if self.fail_create:
            raise RuntimeError("synthetic create failure")

    def put_object(self, **kwargs):
        self.calls.append(("put_object", kwargs))

    def close(self):
        self.closed = True


@pytest.fixture()
def preview(tmp_path, monkeypatch):
    ui = load_script("ui_fixture")
    seed = load_script("seed_management_preview")
    registry = tmp_path / "synthetic-secrets.json"
    registry.write_text(json.dumps({
        "synthetic-s3": {"access_key_id": "synthetic-public", "secret_access_key": "synthetic-secret",
                         "allowed_endpoint_url": "https://s3.example.invalid:9443"},
        "synthetic-admin": {"kind": "seaweed_admin", "username": "admin", "password": "synthetic-admin-secret",
                            "allowed_endpoint_url": "https://admin.example.invalid:9444/control",
                            "allowed_endpoints": {"filer": "https://filer.example.invalid:9445", "s3": "https://s3.example.invalid:9443"}},
    }), encoding="utf-8")
    s3 = SyntheticS3()
    constructions = []

    def synthetic_client(connection, settings):
        ui.storage.secret_for_connection(settings, connection)
        constructions.append(dict(connection))
        return s3

    worker = SimpleNamespace(scan_state="succeeded", preview_state="succeeded", object_count=6,
                             scan_processed=6, preview_processed=6, wrong_keys=False)

    def synthetic_worker(settings):
        with ui.db.connect(settings) as conn:
            row = conn.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY created_at,id LIMIT 1").fetchone()
            if row is None:
                return False
            state = worker.scan_state if row["kind"] == "scan" else worker.preview_state
            if state == "queued":
                return False
            processed = worker.scan_processed if row["kind"] == "scan" else worker.preview_processed
            if row["kind"] == "scan" and state == "succeeded":
                for index in range(worker.object_count):
                    name = "unrelated" if worker.wrong_keys else "sample"
                    ui.core.upsert_object(conn, row["scope_id"], {"key": f"gallery/{name}-{index + 1:02}.jpg", "size": 100, "etag": f"synthetic-{index}"})
            conn.execute("UPDATE jobs SET state=?,processed=?,errors=? WHERE id=?",
                         (state, processed, int(state in {"failed", "partially_failed"}), row["id"]))
            return state in {"succeeded", "failed", "partially_failed", "cancelled"}

    monkeypatch.setattr(ui.storage, "client", synthetic_client)
    monkeypatch.setattr(ui.jobs, "run_once", synthetic_worker)
    monkeypatch.setattr(seed.management, "admin_client", lambda *_args, **_kwargs: pytest.fail("seed contacted Admin"))
    data = tmp_path / "isolated-data"
    return SimpleNamespace(ui=ui, seed=seed, registry=registry, s3=s3, constructions=constructions, worker=worker,
                           data=data, record=data / "ui-fixture.json",
                           args=["--secrets-file", str(registry), "--s3-secret-ref", "synthetic-s3", "--data-dir", str(data)])


def seed_args(preview):
    return ["--fixture-file", str(preview.record), "--admin-secret-ref", "synthetic-admin"]


def test_fixture_requires_explicit_registry_and_fresh_data_directory(preview):
    with pytest.raises(SystemExit) as missing:
        preview.ui.main([])
    assert missing.value.code == 2
    assert preview.constructions == [] and not preview.data.exists()
    record = preview.ui.main(preview.args)
    before = preview.record.read_bytes()
    calls = len(preview.s3.calls)
    with pytest.raises(SystemExit):
        preview.ui.main(preview.args)
    assert preview.record.read_bytes() == before
    assert len(preview.s3.calls) == calls
    assert record["status"] == "ready" and preview.s3.closed


def test_fixture_uses_selected_approved_endpoint_and_neutral_names(preview, capsys):
    record = preview.ui.main(preview.args)
    assert record["endpoint"] == "https://s3.example.invalid:9443"
    assert record["bucket_created"] is True
    assert record["bucket"].startswith("swc-integration-ui-")
    assert len(record["bucket"].removeprefix("swc-integration-ui-")) == 8
    assert preview.s3.calls[0] == ("create_bucket", {"Bucket": record["bucket"]})
    puts = [params for method, params in preview.s3.calls if method == "put_object"]
    assert len(puts) == 6 and all(item["Bucket"] == record["bucket"] for item in puts)
    assert all(item["Body"].startswith(b"\xff\xd8") for item in puts)
    settings = preview.ui.Settings(data_dir=preview.data, database_path=preview.data / "console.db")
    with preview.ui.db.connect(settings) as conn:
        assert conn.execute("SELECT display_name FROM storage_connections").fetchone()[0] == "SeaweedFS UI fixture"
        assert conn.execute("SELECT display_name FROM projects").fetchone()[0] == "UI sample images"
        states = {row["id"]: row["state"] for row in conn.execute("SELECT id,state FROM jobs")}
        assert states == {record["scan_job_id"]: "succeeded", record["preview_job_id"]: "succeeded"}
    output = capsys.readouterr().out
    assert record["admin_password"] not in output
    assert "synthetic-secret" not in output and "synthetic-admin-secret" not in output


def test_fixture_rejects_unapproved_endpoint_before_storage_side_effects(preview):
    with pytest.raises(preview.ui.storage.StorageError) as denied:
        preview.ui.main(preview.args + ["--s3-endpoint", "https://other.example.invalid"])
    assert denied.value.code == "SECRET_ENDPOINT_FORBIDDEN"
    assert preview.s3.calls == [] and preview.constructions == []
    assert not preview.data.exists()


def test_fixture_preserves_existing_record_and_does_not_construct_client(preview, tmp_path):
    record = tmp_path / "existing-record.json"
    record.write_text("preserved", encoding="utf-8")
    with pytest.raises(SystemExit):
        preview.ui.main(preview.args + ["--fixture-file", str(record)])
    assert record.read_text(encoding="utf-8") == "preserved"
    assert not preview.data.exists() and preview.constructions == []


@pytest.mark.parametrize("source", ["backend", "frontend", "scripts", "docs"])
@pytest.mark.parametrize("location", ["data", "record"])
def test_fixture_keeps_private_outputs_outside_packaged_sources(preview, tmp_path, monkeypatch, source, location):
    root = tmp_path / "source-repository"
    root.mkdir()
    monkeypatch.setattr(preview.ui, "ROOT", root)
    extra = ["--data-dir", str(root / source / "fixture-state")] if location == "data" else ["--fixture-file", str(root / source / "private-fixture.json")]
    with pytest.raises(SystemExit):
        preview.ui.main(preview.args + extra)
    assert preview.constructions == [] and preview.s3.calls == []
    assert not preview.data.exists() and not (root / source).exists()


def test_partial_fixture_retains_attempted_bucket_without_ownership_and_seed_refuses_it(preview):
    preview.s3.fail_create = True
    with pytest.raises(RuntimeError, match="synthetic create failure"):
        preview.ui.main(preview.args)
    record = json.loads(preview.record.read_text(encoding="utf-8"))
    assert record["status"] == "preparing"
    assert record["bucket_created"] is False
    assert record["bucket"] == preview.s3.calls[0][1]["Bucket"]
    assert preview.s3.closed
    with pytest.raises(SystemExit):
        preview.seed.main(seed_args(preview))


def test_fixture_restricts_record_before_writing_password(preview, monkeypatch):
    original = preview.ui._restrict_file
    calls = []

    def restrict(path):
        assert path.read_bytes() == b""
        calls.append(path)
        original(path)

    monkeypatch.setattr(preview.ui, "_restrict_file", restrict)
    preview.ui.main(preview.args)
    assert calls == [preview.record]


def test_fixture_permission_failure_writes_no_secret_or_remote_object(preview, monkeypatch):
    def denied(_path):
        raise PermissionError("synthetic permission denial")

    monkeypatch.setattr(preview.ui, "_restrict_file", denied)
    with pytest.raises(PermissionError):
        preview.ui.main(preview.args)
    assert preview.record.read_bytes() == b""
    assert not (preview.data / "console.db").exists()
    assert preview.s3.calls == [] and preview.s3.closed


@pytest.mark.parametrize("state", ["queued", "running", "paused", "failed", "partially_failed", "cancelled"])
def test_fixture_scan_must_succeed_before_preview_is_submitted(preview, state):
    preview.worker.scan_state = state
    with pytest.raises(RuntimeError, match="scan fixture job"):
        preview.ui.main(preview.args)
    record = json.loads(preview.record.read_text(encoding="utf-8"))
    assert record["status"] == "preparing" and record["bucket_created"] is True
    assert "scan_job_id" in record and "preview_job_id" not in record
    cfg = preview.ui.Settings(data_dir=preview.data, database_path=preview.data / "console.db")
    with preview.ui.db.connect(cfg) as conn:
        jobs = conn.execute("SELECT id,kind FROM jobs").fetchall()
        assert [(row["id"], row["kind"]) for row in jobs] == [(record["scan_job_id"], "scan")]
    assert preview.s3.closed


@pytest.mark.parametrize("count,wrong_keys", [(0, False), (5, False), (7, False), (6, True)])
def test_fixture_scan_requires_exact_expected_samples_before_preview(preview, count, wrong_keys):
    preview.worker.object_count = count
    preview.worker.wrong_keys = wrong_keys
    with pytest.raises(RuntimeError, match="expected sample objects"):
        preview.ui.main(preview.args)
    record = json.loads(preview.record.read_text(encoding="utf-8"))
    assert record["status"] == "preparing" and "preview_job_id" not in record


@pytest.mark.parametrize("state", ["queued", "running", "paused", "failed", "partially_failed", "cancelled"])
def test_fixture_preview_must_succeed_before_ready(preview, state):
    preview.worker.preview_state = state
    with pytest.raises(RuntimeError, match="preview fixture job"):
        preview.ui.main(preview.args)
    record = json.loads(preview.record.read_text(encoding="utf-8"))
    assert record["status"] == "preparing" and record["bucket_created"] is True
    assert "scan_job_id" in record and "preview_job_id" in record
    assert preview.s3.closed


@pytest.mark.parametrize("kind", ["scan", "preview"])
def test_fixture_success_receipt_requires_all_samples_processed(preview, kind):
    setattr(preview.worker, f"{kind}_processed", 5)
    with pytest.raises(RuntimeError, match=f"{kind} fixture job"):
        preview.ui.main(preview.args)
    record = json.loads(preview.record.read_text(encoding="utf-8"))
    assert record["status"] == "preparing"


def test_seed_uses_explicit_fixture_and_named_approvals_without_live_calls(preview):
    preview.ui.main(preview.args)
    before = list(preview.s3.calls)
    first = preview.seed.main(seed_args(preview))
    assert preview.seed.main(seed_args(preview)) == first
    assert preview.s3.calls == before
    cfg = preview.seed.Settings(data_dir=preview.data, database_path=preview.data / "console.db")
    with preview.seed.db.connect(cfg) as conn:
        rows = conn.execute("SELECT * FROM management_connections").fetchall()
    assert len(rows) == 1
    row = dict(rows[0])
    assert row["admin_url"] == "https://admin.example.invalid:9444/control"
    assert row["management_write_enabled"] == 0
    assert json.loads(row["endpoints_json"]) == {"filer": "https://filer.example.invalid:9445", "s3": "https://s3.example.invalid:9443"}


@pytest.mark.parametrize("field,value", [("admin_url", "https://different.example.invalid"),
    ("admin_secret_ref", "another-reference"), ("s3_connection_id", None),
    ("endpoints_json", "{}"), ("management_write_enabled", 1)])
def test_seed_never_overwrites_conflicting_existing_management_row(preview, field, value):
    preview.ui.main(preview.args)
    preview.seed.main(seed_args(preview))
    cfg = preview.seed.Settings(data_dir=preview.data, database_path=preview.data / "console.db")
    with preview.seed.db.connect(cfg) as conn:
        conn.execute(f"UPDATE management_connections SET {field}=?", (value,))
        before = dict(conn.execute("SELECT * FROM management_connections").fetchone())
    with pytest.raises(SystemExit):
        preview.seed.main(seed_args(preview))
    with preview.seed.db.connect(cfg) as conn:
        assert dict(conn.execute("SELECT * FROM management_connections").fetchone()) == before
        assert conn.execute("SELECT count(*) FROM management_connections").fetchone()[0] == 1


def test_seed_accepts_compatible_legacy_record_without_reinitializing_admin(preview):
    preview.ui.main(preview.args)
    record = json.loads(preview.record.read_text(encoding="utf-8"))
    record.pop("status")
    record.pop("admin_password")
    preview.record.write_text(json.dumps(record), encoding="utf-8")
    cfg = preview.seed.Settings(data_dir=preview.data, database_path=preview.data / "console.db")
    with preview.seed.db.connect(cfg) as conn:
        before = dict(conn.execute("SELECT * FROM users").fetchone())
    preview.seed.main(seed_args(preview))
    with preview.seed.db.connect(cfg) as conn:
        assert dict(conn.execute("SELECT * FROM users").fetchone()) == before


@pytest.mark.parametrize("extra", [["--admin-url", "https://other.example.invalid"],
                                    ["--s3-endpoint", "https://other.example.invalid"]])
def test_seed_rejects_mismatched_explicit_targets(preview, extra):
    preview.ui.main(preview.args)
    with pytest.raises(SystemExit):
        preview.seed.main(seed_args(preview) + extra)
    cfg = preview.seed.Settings(data_dir=preview.data, database_path=preview.data / "console.db")
    with preview.seed.db.connect(cfg) as conn:
        assert conn.execute("SELECT count(*) FROM management_connections").fetchone()[0] == 0


def test_seed_rejects_record_that_does_not_match_scope(preview):
    preview.ui.main(preview.args)
    record = json.loads(preview.record.read_text(encoding="utf-8"))
    record["bucket"] = "unrelated-bucket"
    preview.record.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(SystemExit):
        preview.seed.main(seed_args(preview))
