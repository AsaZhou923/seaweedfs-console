"""Add a read-only official management connection to the existing UI fixture."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from console import db, management
from console.config import Settings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture-file", type=Path, required=True)
    parser.add_argument("--admin-secret-ref", required=True)
    parser.add_argument("--secrets-file", type=Path, help="Defaults to the explicitly selected fixture record's registry.")
    parser.add_argument("--admin-url", help="Defaults to the selected admin registry entry's approved URL.")
    parser.add_argument("--s3-endpoint", help="Optional assertion of the fixture's existing S3 endpoint.")
    parser.add_argument("--management-name", default="SeaweedFS management preview")
    args = parser.parse_args(argv)
    record = json.loads(args.fixture_file.read_text(encoding="utf-8"))
    if record.get("status", "ready") != "ready":
        parser.error("The selected fixture is incomplete.")
    directory = Path(record["data_dir"]).resolve()
    if not (directory / "console.db").is_file():
        parser.error("The selected fixture database does not exist.")
    registry = (args.secrets_file or Path(record["secrets_file"])).resolve()
    cfg = Settings(data_dir=directory, database_path=directory / "console.db", secrets_file=registry)
    secret = management._admin_secret(cfg, args.admin_secret_ref)
    admin_url = management._normalize_endpoint(args.admin_url or secret["allowed_endpoint_url"])
    if admin_url != management._normalize_endpoint(secret["allowed_endpoint_url"]):
        parser.error("The Admin URL does not match the selected registry entry's approval.")
    endpoints = management._validate_endpoints(secret.get("allowed_endpoints") or {}, secret)
    with db.connect(cfg) as conn:
        conn.execute("BEGIN IMMEDIATE")
        scope = conn.execute("SELECT s.project_id,s.bucket,s.connection_id,c.endpoint_url FROM scopes s JOIN storage_connections c ON c.id=s.connection_id WHERE s.id=?", (record["scope_id"],)).fetchone()
        if not scope or scope["project_id"] != record["project_id"] or scope["bucket"] != record["bucket"] or scope["endpoint_url"] != record["endpoint"]:
            parser.error("The selected record does not match its fixture Scope and storage connection.")
        if args.s3_endpoint and management._normalize_endpoint(args.s3_endpoint) != management._normalize_endpoint(scope["endpoint_url"]):
            parser.error("The S3 endpoint does not match the fixture's storage connection.")
        rows = conn.execute("SELECT * FROM management_connections WHERE name=?", (args.management_name,)).fetchall()
        if rows:
            row = rows[0]
            if len(rows) != 1 or row["admin_url"] != admin_url or row["admin_secret_ref"] != args.admin_secret_ref or row["s3_connection_id"] != scope["connection_id"] or json.loads(row["endpoints_json"]) != endpoints or row["management_write_enabled"]:
                parser.error("An existing management connection has a different identity or configuration. Choose another name.")
            identifier = row["id"]
        else:
            created = management.create_connection(conn, cfg, {"name": args.management_name, "admin_url": admin_url,
                        "admin_secret_ref": args.admin_secret_ref, "s3_connection_id": scope["connection_id"], "endpoints": endpoints})
            identifier = created["id"]
    print("Read-only management preview prepared; connection=" + identifier)
    return identifier


if __name__ == "__main__":
    main()
