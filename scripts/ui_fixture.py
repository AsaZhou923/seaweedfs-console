"""Create a dedicated UI sample bucket using an explicitly selected approved registry."""
import argparse
from contextlib import closing
import io
import json
from pathlib import Path
import secrets
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from PIL import Image, ImageDraw
from console import core, db, jobs, management, storage
from console.config import Settings, load_secret_registry
from console.main import create_app
from console.signing_keys import _restrict_file


def _write_record(output, record):
    output.seek(0)
    json.dump(record, output)
    output.truncate()
    output.flush()


def _require_job_success(conn, job, expected_count):
    row = conn.execute("SELECT state,processed,errors FROM jobs WHERE id=? AND scope_id=? AND kind=?",
                       (job["id"], job["scope_id"], job["kind"])).fetchone()
    if not row or row["state"] != "succeeded" or row["errors"] or row["processed"] != expected_count:
        raise RuntimeError(job["kind"] + " fixture job did not successfully process all sample objects.")


def _sample_object_ids(conn, scope_id, expected_keys):
    objects = conn.execute("SELECT id,key FROM objects WHERE scope_id=? AND is_current=1 AND presence='present' ORDER BY key", (scope_id,)).fetchall()
    if [row["key"] for row in objects] != sorted(expected_keys):
        raise RuntimeError("The fixture scan did not index the expected sample objects.")
    return [row["id"] for row in objects]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--secrets-file", type=Path, required=True)
    parser.add_argument("--s3-secret-ref", required=True)
    parser.add_argument("--s3-endpoint", help="Defaults to the selected registry entry's approved endpoint.")
    parser.add_argument("--data-dir", type=Path, required=True, help="Fresh directory for isolated console state.")
    parser.add_argument("--fixture-file", type=Path, help="Fresh private record containing the generated console password. Defaults inside --data-dir.")
    parser.add_argument("--console-origin", default="http://127.0.0.1:18765")
    args = parser.parse_args(argv)
    directory = args.data_dir.resolve()
    registry = args.secrets_file.resolve()
    fixture_file = (args.fixture_file or directory / "ui-fixture.json").resolve()
    for source in ("backend", "frontend", "scripts", "docs"):
        payload = (ROOT / source).resolve()
        if directory.is_relative_to(payload) or fixture_file.is_relative_to(payload):
            parser.error("Keep private fixture state and records outside packaged source directories.")
    if directory.exists() or fixture_file.exists():
        parser.error("The data directory and fixture record must be new paths.")
    password = secrets.token_urlsafe(24)
    settings = Settings(data_dir=directory, database_path=directory / "console.db", admin_password=password,
                        secrets_file=registry, allowed_origins=[args.console_origin], dev_insecure_cookie=True)
    credentials = load_secret_registry(settings).get(args.s3_secret_ref)
    if not isinstance(credentials, dict):
        parser.error("The selected S3 credential reference is not registered.")
    endpoint = management._normalize_endpoint(args.s3_endpoint or credentials.get("allowed_endpoint_url") or "")
    connection_data = {"id": "ui-fixture-preflight", "display_name": "SeaweedFS UI fixture", "endpoint_url": endpoint,
                       "region": "us-east-1", "secret_ref": args.s3_secret_ref}
    # The normal storage adapter checks endpoint approval before constructing a client.
    with closing(storage.client(connection_data, settings)) as s3:
        directory.mkdir(parents=True, exist_ok=False)
        fixture_file.parent.mkdir(parents=True, exist_ok=True)
        bucket = "swc-integration-ui-" + secrets.token_hex(4)
        with fixture_file.open("x", encoding="utf-8") as output:
            _restrict_file(fixture_file)
            create_app(settings)
            with db.connect(settings) as conn:
                connection = core.create_connection(conn, connection_data)
                storage.secret_for_connection(settings, connection)
                project = core.create_project(conn, {"project_key": "ui-fixture", "display_name": "UI sample images"})
                scope = core.create_scope(conn, project["id"], {"connection_id": connection["id"], "display_name": "Sample images",
                        "bucket": bucket, "prefix": "gallery/", "scope_policy": {"allow_preview": True, "allow_original_download": True}})
            record = {"status": "preparing", "bucket": bucket, "bucket_created": False, "endpoint": endpoint, "project_id": project["id"], "scope_id": scope["id"],
                      "admin_password": password, "data_dir": str(directory), "secrets_file": str(registry)}
            _write_record(output, record)
            s3.create_bucket(Bucket=bucket)
            record["bucket_created"] = True
            _write_record(output, record)
            sample_keys = []
            for index, color in enumerate(("#243d35", "#eeaa55", "#929caa", "#cd754f", "#4a696e", "#c5b299")):
                image = Image.new("RGB", (640, 480), color)
                draw = ImageDraw.Draw(image)
                draw.rectangle((70 + index * 12, 80, 430, 400), fill="#f1eadc")
                draw.ellipse((210, 160, 520, 440), fill=color)
                buffer = io.BytesIO()
                image.save(buffer, format="JPEG")
                key = f"gallery/sample-{index + 1:02}.jpg"
                s3.put_object(Bucket=bucket, Key=key, Body=buffer.getvalue(), ContentType="image/jpeg")
                sample_keys.append(key)
            with db.connect(settings) as conn:
                scan = jobs.submit_job(conn, scope["id"], "scan", {"authz_epoch": scope["authz_epoch"], "max_objects": 100, "objects_per_second": 100})
            record["scan_job_id"] = scan["id"]
            _write_record(output, record)
            while jobs.run_once(settings):
                pass
            with db.connect(settings) as conn:
                _require_job_success(conn, scan, len(sample_keys))
                identifiers = _sample_object_ids(conn, scope["id"], sample_keys)
                preview = jobs.submit_job(conn, scope["id"], "preview", {"object_ids": identifiers, "authz_epoch": scope["authz_epoch"]})
            record["preview_job_id"] = preview["id"]
            _write_record(output, record)
            while jobs.run_once(settings):
                pass
            with db.connect(settings) as conn:
                _require_job_success(conn, preview, len(sample_keys))
                if _sample_object_ids(conn, scope["id"], sample_keys) != identifiers:
                    raise RuntimeError("The fixture objects changed while previews were being prepared.")
            record["status"] = "ready"
            _write_record(output, record)
    print("Isolated UI fixture prepared; bucket=" + bucket + "; private record=" + str(fixture_file))
    return record


if __name__ == "__main__":
    main()
