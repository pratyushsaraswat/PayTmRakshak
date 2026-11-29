"""Rules live in data, not code: versioned YAML loaded into the `policies` table, each with a source link."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from sqlalchemy.orm import Session

from ..models import Policy


def load_policies(db: Session, directory: Path) -> int:
    """Upsert every policy in *.yaml. Rows with a higher version overwrite; equal versions refresh values."""
    count = 0
    for path in sorted(directory.glob("*.yaml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for item in doc.get("policies", []):
            row = db.get(Policy, item["key"])
            if row is None:
                row = Policy(key=item["key"])
                db.add(row)
            row.version = int(item.get("version", 1))
            row.value = item["value"]
            row.source_url = item.get("source_url")
            row.note = item.get("note")
            count += 1
    db.flush()
    return count


class PolicyMissing(KeyError):
    pass


def get_policy(db: Session, key: str) -> dict[str, Any]:
    row = db.get(Policy, key)
    if row is None:
        raise PolicyMissing(key)
    return row.value


def get_policy_source(db: Session, key: str) -> str | None:
    row = db.get(Policy, key)
    return row.source_url if row else None
