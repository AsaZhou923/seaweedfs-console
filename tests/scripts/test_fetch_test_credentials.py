import json
import os
import subprocess
import sys

import pytest

from scripts import fetch_test_credentials as importer


def test_build_registry_from_local_export(tmp_path, capsys):
    source = tmp_path / "export.json"
    source.write_text(json.dumps({
        "s3_access_key_id": "fixture-id", "s3_secret_access_key": "fixture-secret",
        "admin_user": "fixture-admin", "admin_password": "fixture-password",
    }), encoding="utf-8")
    destination = tmp_path / "out" / "server-secrets.json"
    importer.main(["--source", str(source), "--output", str(destination), "--s3-endpoint", "https://s3.example.test",
                   "--admin-url", "https://admin.example.test", "--master-url", "https://master.example.test",
                   "--filer-grpc-target", "localhost:18888"])
    registry = json.loads(destination.read_text(encoding="utf-8"))
    assert registry["server-test"]["allowed_endpoint_url"] == "https://s3.example.test"
    assert registry["server-admin"]["allowed_endpoints"] == {
        "s3": "https://s3.example.test", "master": "https://master.example.test",
    }
    assert registry["server-admin"]["allowed_grpc_endpoints"] == {
        "filer": {"target": "localhost:18888", "transport": "plaintext"},
    }
    if os.name != "nt":
        assert destination.stat().st_mode & 0o777 == 0o600
    output = capsys.readouterr()
    assert "fixture-" not in output.out + output.err


def test_select_identity_and_preserve_existing_output_on_failure(tmp_path):
    content = json.dumps({"identities": [
        {"name": name, "credentials": [{"accessKey": name, "secretKey": "fixture-secret"}]} for name in ("a", "b")
    ]})
    destination = tmp_path / "registry.json"
    source = tmp_path / "export.json"
    source.write_text(content, encoding="utf-8-sig")
    args = ["--source", str(source), "--s3-endpoint", "https://s3.example.test", "--output", str(destination)]
    importer.main([*args, "--identity", "b"])
    before = destination.read_bytes()
    assert json.loads(before) == {"server-test": {
        "access_key_id": "b", "secret_access_key": "fixture-secret", "allowed_endpoint_url": "https://s3.example.test",
    }}
    with pytest.raises(SystemExit):
        importer.main(args)
    assert destination.read_bytes() == before
    with pytest.raises(SystemExit):
        importer.main([*args, "--identity", "a"])
    assert destination.read_bytes() == before
    importer.main([*args, "--identity", "a", "--force"])
    assert json.loads(destination.read_bytes())["server-test"]["access_key_id"] == "a"


def test_acl_failure_keeps_previous_registry(tmp_path, monkeypatch, capsys):
    def deny_acl(_path):
        raise subprocess.CalledProcessError(1, "icacls")

    monkeypatch.setattr(importer, "_restrict_file", deny_acl)
    source = tmp_path / "source.json"
    source.write_text(json.dumps({
        "s3_access_key_id": "fixture-id", "s3_secret_access_key": "fixture-secret",
    }), encoding="utf-8")
    destination = tmp_path / "registry.json"
    destination.write_bytes(b"previous")
    with pytest.raises(SystemExit):
        importer.main(["--source", str(source), "--s3-endpoint", "https://s3.example.test",
                       "--output", str(destination), "--force"])
    assert destination.read_bytes() == b"previous"
    assert set(tmp_path.iterdir()) == {source, destination}
    assert "Could not restrict access" in capsys.readouterr().err


def test_stdin_reads_utf8_bytes_independently_of_console_encoding(tmp_path):
    destination = tmp_path / "registry.json"
    secret = "合成测试凭据"
    source = json.dumps({"s3_access_key_id": "fixture-id", "s3_secret_access_key": secret}, ensure_ascii=False)
    result = subprocess.run(
        [sys.executable, importer.__file__, "--source", "-", "--s3-endpoint", "https://s3.example.test",
         "--output", str(destination)], cwd=tmp_path, input=source.encode("utf-8-sig"),
        env={**os.environ, "PYTHONIOENCODING": "cp1252"}, capture_output=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(destination.read_bytes())["server-test"]["secret_access_key"] == secret
    assert secret.encode() not in result.stdout + result.stderr
