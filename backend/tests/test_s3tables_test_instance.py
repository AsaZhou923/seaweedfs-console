from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts import s3tables_test_instance as helper


def owned_state(**overrides):
    state = {
        "name": "swc-test-catalog-1234abcd",
        "dir": "/tmp/swc-test-catalog-1234abcd-data",
        "ssh_host": "192.0.2.10",
        "ssh_pid": 4242,
        "ssh_tunnel_argv": ["ssh", "-N", "-L", "127.0.0.1:1000:127.0.0.1:2000", "192.0.2.10"],
        "ssh_tunnel_fingerprint": {
            "pid": 4242,
            "creation_date": "created-a",
            "command_line": "ssh -N -L 127.0.0.1:1000:127.0.0.1:2000 192.0.2.10",
        },
    }
    state.update(overrides)
    return state


def completed(cmd, returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)


def test_validate_owned_state_rejects_prefix_injection():
    with pytest.raises(SystemExit):
        helper.validate_owned_state(owned_state(name="swc-test-catalog-1234abcd-extra", dir="/tmp/swc-test-catalog-1234abcd-extra-data"))


def test_validate_owned_state_rejects_unsafe_ssh_host():
    with pytest.raises(SystemExit):
        helper.validate_owned_state(owned_state(ssh_host="-oProxyCommand=sh"))


def test_start_requires_explicit_host_before_operations(tmp_path, monkeypatch):
    def unexpected(*_args, **_kwargs):
        pytest.fail("missing host must not trigger any operation")

    monkeypatch.setattr(helper, "run_checked", unexpected)
    monkeypatch.setattr(helper, "popen_no_window", unexpected)
    monkeypatch.setattr(helper, "choose_local_port", unexpected)
    with pytest.raises(SystemExit) as error:
        helper.main(["start", "--output-dir", str(tmp_path / "new-output")])
    assert error.value.code == 2
    assert not (tmp_path / "new-output").exists()


@pytest.mark.parametrize("host", [None, "", 123, [], "-oProxyCommand=sh", "example.test remote-command", "example.test\nother"])
def test_start_rejects_invalid_host_before_operations(tmp_path, monkeypatch, host):
    def unexpected(*_args, **_kwargs):
        pytest.fail("invalid host must not trigger any operation")

    monkeypatch.setattr(helper, "run_checked", unexpected)
    monkeypatch.setattr(helper, "popen_no_window", unexpected)
    monkeypatch.setattr(helper, "choose_local_port", unexpected)
    args = helper.parse_args(["start", "--ssh-host", "lab.test", "--output-dir", str(tmp_path / "new-output")])
    args.ssh_host = host
    with pytest.raises(SystemExit):
        helper.start(args)
    assert not (tmp_path / "new-output").exists()


@pytest.mark.parametrize("command", ["status", "cleanup"])
@pytest.mark.parametrize("host", [None, "", 123, [], "-oProxyCommand=sh", "example.test remote-command"])
def test_state_commands_require_recorded_safe_host_before_operations(tmp_path, monkeypatch, command, host):
    state = owned_state(ssh_host=host)
    if host is None:
        state.pop("ssh_host")
    state_file = tmp_path / "owned-state.json"
    content = json.dumps(state)
    state_file.write_text(content, encoding="utf-8")

    def unexpected(*_args, **_kwargs):
        pytest.fail("invalid recorded host must not trigger any operation")

    monkeypatch.setattr(helper.subprocess, "run", unexpected)
    monkeypatch.setattr(helper, "process_fingerprint", unexpected)
    with pytest.raises(SystemExit):
        helper.main([command, "--state-file", str(state_file)])
    assert state_file.read_text(encoding="utf-8") == content
    assert list(tmp_path.iterdir()) == [state_file]


def test_status_uses_exact_recorded_ssh_alias(tmp_path, monkeypatch, capsys):
    state = owned_state(ssh_host="catalog-lab.test")
    state_file = tmp_path / "owned-state.json"
    state_file.write_text(json.dumps(state), encoding="utf-8")
    calls = []

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        return completed(cmd, stdout="true\n")

    monkeypatch.setattr(helper, "process_fingerprint", lambda _pid: None)
    monkeypatch.setattr(helper.subprocess, "run", fake_run)
    assert helper.main(["status", "--state-file", str(state_file)]) == 0
    assert len(calls) == 2
    assert all(command[:2] == ["ssh", "catalog-lab.test"] for command in calls)
    assert json.loads(capsys.readouterr().out)["remote_container_running"] is True


@pytest.mark.parametrize("host", ["catalog-lab.test", "192.0.2.10"])
def test_start_records_explicit_host_for_remote_command_and_tunnel(tmp_path, monkeypatch, capsys, host):
    calls = []
    tunnel_commands = []

    def remote_start(cmd, *, input_text, **_kwargs):
        calls.append(cmd)
        name = next(line.removeprefix("NAME=") for line in input_text.splitlines() if line.startswith("NAME="))
        state = {"name": name, "dir": f"/tmp/{name}-data", "image": helper.IMAGE,
                 "image_id": "synthetic-image", "cmd_json_path": f"/tmp/{name}-data/cmd.json"}
        state.update({f"remote_{key}": index + 20000 for index, key in enumerate(helper.REMOTE_PORTS)})
        return completed(cmd, stdout=json.dumps(state))

    class Tunnel:
        pid = 4242

        def poll(self):
            return None

    def tunnel(cmd):
        tunnel_commands.append(cmd)
        return Tunnel()

    monkeypatch.setattr(helper, "run_checked", remote_start)
    monkeypatch.setattr(helper, "popen_no_window", tunnel)
    monkeypatch.setattr(helper, "choose_local_port", lambda: 10000)
    monkeypatch.setattr(helper, "process_fingerprint", lambda pid: {"pid": pid, "creation_date": "synthetic", "command_line": "synthetic"})
    monkeypatch.setattr(helper, "lock_down_file", lambda _path: "synthetic_acl")
    monkeypatch.setattr(helper.time, "sleep", lambda _seconds: None)
    output_dir = tmp_path / "nested-output"
    assert helper.main(["start", "--ssh-host", host, "--output-dir", str(output_dir)]) == 0
    result = json.loads(capsys.readouterr().out)
    state = json.loads(Path(result["state_file"]).read_text(encoding="utf-8"))
    assert state["ssh_host"] == host
    assert calls == [["ssh", "-o", "BatchMode=yes", host, "bash", "-s"]]
    assert tunnel_commands == [state["ssh_tunnel_argv"]]
    assert state["ssh_tunnel_argv"][-1] == host


def test_cleanup_does_not_kill_reused_pid(tmp_path, monkeypatch, capsys):
    state = owned_state()
    state_file = tmp_path / "swc-test-catalog-1234abcd-state.json"
    state_file.write_text(json.dumps(state), encoding="utf-8")
    killed: list[list[str]] = []

    monkeypatch.setattr(helper, "process_fingerprint", lambda pid: {"pid": pid, "creation_date": "new-process", "command_line": "ssh -N -L 127.0.0.1:1000:127.0.0.1:2000 192.0.2.10"})
    monkeypatch.setattr(helper.os, "name", "nt")

    def fake_run(cmd, **kwargs):
        if cmd and cmd[0] == "taskkill":
            killed.append(cmd)
            return completed(cmd)
        if cmd[:3] == ["ssh", "192.0.2.10", "docker"] and "ps" in cmd:
            return completed(cmd, stdout="")
        if cmd[:3] == ["ssh", "192.0.2.10", "docker"]:
            return completed(cmd, stdout="swc-test-catalog-1234abcd\n")
        if cmd[:3] == ["ssh", "192.0.2.10", "rm"]:
            return completed(cmd)
        if cmd[:3] == ["ssh", "192.0.2.10", "test"]:
            return completed(cmd)
        raise AssertionError(cmd)

    monkeypatch.setattr(helper.subprocess, "run", fake_run)

    assert helper.cleanup(type("Args", (), {"state_file": state_file, "keep_state": True})()) == 1
    output = json.loads(capsys.readouterr().out)
    assert killed == []
    assert output["status"] == "needs_review"
    assert output["ssh_tunnel_stop"]["needs_review"] is True
    assert output["ssh_tunnel_stop"]["match_status"] == "creation_date_mismatch"


def test_cleanup_does_not_report_container_absent_when_docker_ps_fails(tmp_path, monkeypatch, capsys):
    state = owned_state()
    state_file = tmp_path / "swc-test-catalog-1234abcd-state.json"
    state_file.write_text(json.dumps(state), encoding="utf-8")

    monkeypatch.setattr(helper, "process_fingerprint", lambda pid: None)

    def fake_run(cmd, **kwargs):
        if cmd[:3] == ["ssh", "192.0.2.10", "docker"] and "ps" in cmd:
            return completed(cmd, returncode=255, stdout="", stderr="permission denied")
        if cmd[:3] == ["ssh", "192.0.2.10", "docker"]:
            return completed(cmd, stdout="swc-test-catalog-1234abcd\n")
        if cmd[:3] == ["ssh", "192.0.2.10", "rm"]:
            return completed(cmd)
        if cmd[:3] == ["ssh", "192.0.2.10", "test"]:
            return completed(cmd)
        raise AssertionError(cmd)

    monkeypatch.setattr(helper.subprocess, "run", fake_run)

    assert helper.cleanup(type("Args", (), {"state_file": state_file, "keep_state": True})()) == 1
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "needs_review"
    assert output["container_absent"] is False
    assert output["docker_ps_returncode"] == 255
