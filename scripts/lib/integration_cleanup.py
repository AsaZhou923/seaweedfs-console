"""Clean only resources whose creation this integration run confirmed."""

from collections.abc import Callable, Iterable
from typing import Any


def cleanup_created_buckets(targets: Iterable[tuple[bool, str, str]], cleanup: Callable[[str], str], evidence: dict[str, Any]) -> None:
    for created, bucket, field in targets:
        if not created:
            evidence[field] = "skipped_creation_unconfirmed"
            continue
        try:
            evidence[field] = cleanup(bucket)
        except Exception as exc:
            evidence[field] = {"status": "failed", "error_type": type(exc).__name__}
            print(f"WARN cleanup failed for owned bucket {bucket}: {type(exc).__name__}: {exc}")
