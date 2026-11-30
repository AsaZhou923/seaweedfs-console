"""Convert an operator-supplied credential export into a private test registry."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from console.management import _normalize_endpoint
from console.management_grpc import _is_loopback_target, _validate_target
from console.security import AppError
from console.signing_keys import _restrict_file


def endpoint(value):
    try:
        _normalize_endpoint(value)
    except (AppError, ValueError):
        raise argparse.ArgumentTypeError("expected a credential-free HTTP(S) endpoint") from None
    return value.strip().rstrip("/")


def build_registry(source, args):
    if not isinstance(source, dict):
        raise ValueError("Expected a credential export object.")
    if "identities" in source:
        identities = source["identities"]
        if not isinstance(identities, list):
            raise ValueError("Expected an identities list.")
        if args.identity is not None:
            identities = [item for item in identities if isinstance(item, dict) and item.get("name") == args.identity]
        if len(identities) != 1 or not isinstance(identities[0], dict):
            raise ValueError("Select one exported S3 identity with --identity.")
        pairs = identities[0].get("credentials")
        if not isinstance(pairs, list) or not pairs or not isinstance(pairs[0], dict):
            raise ValueError("Missing credentials for selected identity.")
        access, secret = pairs[0].get("accessKey"), pairs[0].get("secretKey")
    else:
        if args.identity is not None:
            raise ValueError("--identity requires an identities export.")
        access, secret = source.get("s3_access_key_id"), source.get("s3_secret_access_key")
    if not all(isinstance(value, str) and value for value in (access, secret)):
        raise ValueError("Incomplete exported S3 credentials.")
    registry = {"server-test": {"access_key_id": access, "secret_access_key": secret,
                                "allowed_endpoint_url": args.s3_endpoint}}
    native = {role: getattr(args, role + "_url") for role in ("filer", "master", "volume") if getattr(args, role + "_url")}
    if args.admin_url:
        user, password = source.get("admin_user"), source.get("admin_password")
        if not all(isinstance(value, str) and value for value in (user, password)):
            raise ValueError("The export must contain Admin credentials for --admin-url.")
        admin = {"kind": "seaweed_admin", "username": user, "password": password,
                 "allowed_endpoint_url": args.admin_url, "allowed_endpoints": {"s3": args.s3_endpoint, **native}}
        if args.filer_grpc_target:
            target = _validate_target(args.filer_grpc_target)
            if not _is_loopback_target(target):
                raise ValueError("The plaintext Filer gRPC tunnel must use a loopback address.")
            admin["allowed_grpc_endpoints"] = {"filer": {"target": target, "transport": "plaintext"}}
        registry["server-admin"] = admin
    elif native or args.filer_grpc_target:
        raise ValueError("Native endpoint approvals require --admin-url.")
    return registry


def write_registry(path, registry, *, replace):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".test-registry-", suffix=".key", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            try:
                _restrict_file(Path(temporary))
            except (subprocess.SubprocessError, IndexError) as exc:
                raise OSError("Could not restrict access to the private registry.") from exc
            json.dump(registry, output, indent=2)
        if replace:
            os.replace(temporary, path)
        else:
            try:
                os.link(temporary, path)
            except FileExistsError:
                raise FileExistsError("Registry already exists. Use --force to replace it.") from None
    finally:
        Path(temporary).unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, help="Approved local JSON export, or - for standard input")
    parser.add_argument("--identity", help="S3 identity name when the export contains several identities")
    parser.add_argument("--output", type=Path, default=ROOT / "output" / "server-secrets.json")
    parser.add_argument("--force", action="store_true", help="Replace an existing output registry")
    parser.add_argument("--s3-endpoint", type=endpoint, required=True)
    parser.add_argument("--admin-url", type=endpoint, help="Include an Admin credential bound to this URL")
    for role in ("filer", "master", "volume"):
        parser.add_argument(f"--{role}-url", type=endpoint)
    parser.add_argument("--filer-grpc-target", help="Approved loopback host:port for a plaintext Filer tunnel")
    args = parser.parse_args(argv)
    if any(args.output.resolve().is_relative_to(ROOT / folder) for folder in ("backend", "frontend", "scripts", "docs")):
        parser.error("Write the private registry outside packaged source directories.")
    try:
        if args.source == "-":
            source = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        else:
            path = Path(args.source)
            if path.resolve() == args.output.resolve():
                parser.error("Use different paths for the export and the output registry.")
            source = json.loads(path.read_text(encoding="utf-8-sig"))
        registry = build_registry(source, args)
        write_registry(args.output, registry, replace=args.force)
    except (ValueError, OSError, AppError) as exc:
        parser.exit(1, f"Could not prepare test registry: {exc}\n")
    print("Test registry written.")


if __name__ == "__main__":
    main()
