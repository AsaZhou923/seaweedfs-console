"""Exercise integration configuration without opening any real service."""

from contextlib import nullcontext
import importlib
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = sorted(path.stem for path in (ROOT / "scripts").glob("integration_*.py"))


def arguments(script):
    if script == "integration_smoke":
        return ["--endpoint", "https://s3.example.test", "--secrets-file", "chosen-registry.json"]
    args = ["--admin-url", "https://admin.example.test", "--s3-endpoint", "https://s3.example.test",
            "--secrets-file", "chosen-registry.json"]
    if script == "integration_management":
        args.extend(["--sample-bucket", "approved-samples"])
    return args


@pytest.mark.parametrize("script", SCRIPTS)
def test_endpoints_and_registry_require_explicit_arguments(script):
    module = importlib.import_module(f"scripts.{script}")
    with pytest.raises(SystemExit) as error:
        module.parse_args([])
    assert error.value.code == 2
    args = arguments(script)
    required = ["--secrets-file", "--endpoint"] if script == "integration_smoke" else ["--secrets-file", "--admin-url", "--s3-endpoint"]
    for flag in required:
        offset = args.index(flag)
        with pytest.raises(SystemExit) as error:
            module.parse_args(args[:offset] + args[offset + 2:])
        assert error.value.code == 2
    parsed = module.parse_args(args)
    assert Path(parsed.secrets_file).name == "chosen-registry.json"
    if script == "integration_smoke":
        assert parsed.endpoint == "https://s3.example.test"
    else:
        assert parsed.admin_url == "https://admin.example.test"
        assert parsed.s3_endpoint == "https://s3.example.test"
        selected = module.parse_args(args + ["--admin-secret-ref", "chosen-admin", "--s3-secret-ref", "chosen-s3"])
        assert selected.admin_secret_ref == "chosen-admin"
        assert selected.s3_secret_ref == "chosen-s3"


@pytest.mark.parametrize("script", SCRIPTS)
def test_help_returns_before_runtime_or_credentials_are_needed(script, tmp_path):
    result = subprocess.run([sys.executable, str(ROOT / "scripts" / f"{script}.py"), "--help"],
                            cwd=tmp_path, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert "--secrets-file" in result.stdout
    assert "--endpoint" in result.stdout or "--s3-endpoint" in result.stdout
    assert list(tmp_path.iterdir()) == []


def test_management_native_endpoints_use_only_named_approvals_or_explicit_inputs():
    from scripts.integration_management import management_endpoints, parse_args

    args = parse_args(arguments("integration_management"))
    assert args.sample_bucket == "approved-samples"
    assert management_endpoints(args, {"allowed_endpoints": {"s3": args.s3_endpoint}}) == {"s3": "https://s3.example.test"}
    approved = {"allowed_endpoints": {"s3": args.s3_endpoint, "filer": "https://filer.example.test", "master": "https://master.example.test",
                                     "volume": "https://volume.example.test", "unrelated": "https://unrelated.example.test"}}
    endpoints = management_endpoints(args, approved)
    assert endpoints == {"s3": "https://s3.example.test", "filer": "https://filer.example.test",
                         "master": "https://master.example.test", "volume": "https://volume.example.test"}
    override = parse_args(arguments("integration_management") + ["--filer-url", "https://other-filer.example.test"])
    with pytest.raises(AssertionError, match="not approved"):
        management_endpoints(override, approved)
    assert approved["allowed_endpoints"]["filer"] == "https://filer.example.test"
    with pytest.raises(ValueError, match="allowed_endpoints"):
        management_endpoints(args, {"allowed_endpoints": "invalid"})


@pytest.mark.parametrize(("script", "kind"), [(script, kind) for script in SCRIPTS for kind in ("s3", "admin")
                                             if script != "integration_smoke" or kind == "s3"])
@pytest.mark.parametrize("approval", [None, "", "   ", "https://different.example.test"])
def test_entry_points_reject_unbound_credentials_before_client_construction(script, kind, approval, tmp_path, monkeypatch):
    module = importlib.import_module(f"scripts.{script}")
    args = arguments(script)
    if script == "integration_smoke":
        args.append("--writable-scope")
    selected = module.parse_args(args)
    s3_ref = selected.secret_ref if script == "integration_smoke" else selected.s3_secret_ref
    registry = {s3_ref: {"access_key_id": "synthetic-access", "secret_access_key": "synthetic-secret",
                         "allowed_endpoint_url": "https://s3.example.test"}}
    if script != "integration_smoke":
        registry[selected.admin_secret_ref] = {"username": "synthetic-admin", "password": "synthetic-password",
                                               "allowed_endpoint_url": "https://admin.example.test"}
    rejected_ref = s3_ref if kind == "s3" else selected.admin_secret_ref
    registry[rejected_ref]["allowed_endpoint_url"] = approval
    path = tmp_path / "synthetic-registry.json"
    path.write_text(json.dumps({"secrets": registry}), encoding="utf-8")
    args[args.index("--secrets-file") + 1] = str(path)

    def forbidden(*_args, **_kwargs):
        pytest.fail("Rejected integration configuration reached a runtime or network client.")

    for name in ("s3_client", "_s3_client", "TestClient", "create_app", "s3tables_rest"):
        if hasattr(module, name):
            monkeypatch.setattr(module, name, forbidden)
    if script in {"integration_management", "integration_lance_preview"}:
        entry_point = module.main
    elif script == "integration_smoke":
        entry_point = module.main
    else:
        entry_point = module.run
    with pytest.raises(AssertionError, match="allowed_endpoint_url|not approved"):
        entry_point(args)


@pytest.mark.parametrize("wrapped", [True, False])
def test_bound_registry_selection_preserves_credential_aliases_and_url_semantics(tmp_path, wrapped):
    from scripts.integration_smoke import _load_secret
    from scripts.lib.integration_config import load_bound_secret, validate_bound_endpoint

    entry = {"aws_access_key_id": "synthetic-access", "aws_secret_access_key": "synthetic-secret",
             "aws_session_token": "synthetic-session", "allowed_endpoint_url": " https://s3.example.test/ "}
    raw = {"chosen": entry}
    path = tmp_path / "synthetic-registry.json"
    path.write_text(json.dumps({"secrets": raw} if wrapped else raw), encoding="utf-8")
    assert load_bound_secret(path, "chosen", "https://s3.example.test") == entry
    assert _load_secret(path, "chosen", "https://s3.example.test/") == {
        "aws_access_key_id": "synthetic-access", "aws_secret_access_key": "synthetic-secret", "aws_session_token": "synthetic-session",
        "allowed_endpoint_url": entry["allowed_endpoint_url"],
    }
    validate_bound_endpoint("https://ADMIN.example.test/", {"allowed_endpoint_url": "https://admin.example.test"}, kind="admin")
    with pytest.raises(AssertionError, match="not approved"):
        validate_bound_endpoint("https://S3.example.test", entry)


@pytest.mark.parametrize("script", ["integration_management_write", "integration_conditional_delete", "integration_object_delete", "integration_table_preview", "integration_table_catalog", "integration_smoke"])
def test_direct_s3_helpers_recheck_endpoint_binding_before_boto3_import(script):
    module = importlib.import_module(f"scripts.{script}")
    constructor = module._s3_client if script == "integration_smoke" else module.s3_client
    with pytest.raises(AssertionError, match="allowed_endpoint_url"):
        constructor("https://s3.example.test", {"access_key_id": "synthetic-access", "secret_access_key": "synthetic-secret"})


def test_s3tables_rest_and_optional_filer_reject_unapproved_direct_paths(tmp_path, monkeypatch):
    from scripts import integration_table_catalog as module

    with pytest.raises(AssertionError, match="not approved"):
        module.s3tables_rest("https://s3.example.test", {"allowed_endpoint_url": "https://different.example.test"}, "ListBuckets", "GET", "/buckets")
    with pytest.raises(AssertionError, match="allowed_endpoint_url"):
        module.s3tables_target("https://s3.example.test", {}, "ListBuckets", {})
    with pytest.raises(AssertionError, match="allowed_endpoint_url"):
        module.put_filer_object("https://filer.example.test", "owned-bucket", "object", b"body", "text/plain", admin_secret={})
    registry = {"server-admin": {"allowed_endpoint_url": "https://admin.example.test"},
                "server-test": {"allowed_endpoint_url": "https://s3.example.test"}}
    path = tmp_path / "synthetic-registry.json"
    path.write_text(json.dumps(registry), encoding="utf-8")
    args = arguments("integration_table_catalog") + ["--filer-url", "https://filer.example.test"]
    args[args.index("--secrets-file") + 1] = str(path)
    monkeypatch.setattr(module, "s3_client", lambda *_args: pytest.fail("Unapproved native endpoint reached S3 bootstrap."))
    with pytest.raises(AssertionError, match="allowed_endpoint_url"):
        module.run(args)


@pytest.mark.parametrize("script", ["integration_management_write", "integration_conditional_delete", "integration_object_delete", "integration_table_preview", "integration_table_catalog", "integration_smoke"])
def test_approved_s3_helpers_keep_aliases_and_do_not_forward_approval_metadata(script, monkeypatch):
    import boto3

    module = importlib.import_module(f"scripts.{script}")
    factory = Mock(return_value=object())
    monkeypatch.setattr(boto3, "client", factory)
    secret = {"aws_access_key_id": "synthetic-access", "aws_secret_access_key": "synthetic-secret",
              "aws_session_token": "synthetic-session", "allowed_endpoint_url": "https://s3.example.test/"}
    constructor = module._s3_client if script == "integration_smoke" else module.s3_client
    assert constructor("https://s3.example.test", secret) is factory.return_value
    assert factory.call_args.kwargs["endpoint_url"] == "https://s3.example.test"
    assert factory.call_args.kwargs["aws_secret_access_key"] == "synthetic-secret"
    assert "allowed_endpoint_url" not in factory.call_args.kwargs


def test_approved_s3tables_http_helpers_support_aliases_with_mock_transport(monkeypatch):
    import httpx
    from scripts import integration_table_catalog as module

    response = SimpleNamespace(status_code=200, headers={"content-type": "application/json"}, content=b"{}", json=lambda: {})
    client = Mock()
    client.post.return_value = response
    client.request.return_value = response
    monkeypatch.setattr(httpx, "Client", lambda **_: nullcontext(client))
    secret = {"aws_access_key_id": "synthetic-access", "aws_secret_access_key": "synthetic-secret",
              "allowed_endpoint_url": "https://s3.example.test"}
    assert module.s3tables_target("https://s3.example.test", secret, "ListTableBuckets", {}) == {}
    assert module.s3tables_rest("https://s3.example.test", secret, "ListTableBuckets", "GET", "/buckets") == {}
    assert client.post.call_args.args[0] == "https://s3.example.test/"
    assert client.request.call_args.args[:2] == ("GET", "https://s3.example.test/buckets")
