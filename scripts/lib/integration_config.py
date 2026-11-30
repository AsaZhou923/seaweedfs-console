"""Endpoint approvals for explicit integration-script credential selection."""

import json
from pathlib import Path
from typing import Any

def validate_bound_endpoint(endpoint: str, entry: dict[str, Any], *, kind: str = "s3") -> None:
    approved = entry.get("allowed_endpoint_url")
    if not isinstance(approved, str) or not approved.strip():
        raise AssertionError("Selected credential requires a nonempty allowed_endpoint_url.")
    if not isinstance(endpoint, str) or not endpoint:
        raise AssertionError("An explicit endpoint is required.")
    from console.management import _normalize_endpoint

    normalized = _normalize_endpoint(endpoint)
    normalized_approved = _normalize_endpoint(approved)
    if kind == "s3":
        matches = approved.strip().rstrip("/") == endpoint.rstrip("/")
    else:
        matches = normalized_approved == normalized
    if not matches:
        raise AssertionError("Selected credential is not approved for the requested endpoint.")


def load_bound_secret(path: Path, ref: str, endpoint: str, *, kind: str = "s3") -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    registry = raw["secrets"] if isinstance(raw, dict) and isinstance(raw.get("secrets"), dict) else raw
    entry = registry.get(ref) if isinstance(registry, dict) else None
    if not isinstance(entry, dict):
        raise AssertionError("Selected credential reference is missing from the registry.")
    validate_bound_endpoint(endpoint, entry, kind=kind)
    return dict(entry)


def validate_native_endpoint(endpoint: str, entry: dict[str, Any], name: str) -> None:
    approved = entry.get("allowed_endpoints", {})
    if not isinstance(approved, dict):
        raise AssertionError("Selected admin credential's allowed_endpoints must be an object.")
    validate_bound_endpoint(endpoint, {"allowed_endpoint_url": approved.get(name)}, kind="admin")
