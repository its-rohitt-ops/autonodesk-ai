"""Generate ``database/seed.sql`` from ``sample_data/`` (P2-4).

The demo bootstrap loads the same records through SQLAlchemy; this script
emits the equivalent Postgres ``INSERT`` statements so a Supabase/psql setup
can seed without running Python. ``backend/tests/unit/test_seed_sql.py``
fails when the generated file is stale — regenerate with:

    python scripts/generate_seed_sql.py
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from backend.app.services.seed_service import (
    DATA_FILES,
    build_rows,
    load_json,
    load_knowledge_base,
)

# Table name and column order per JSON file, matching database/schema.sql.
TABLE_FOR_FILE: dict[str, tuple[str, tuple[str, ...]]] = {
    "profiles.json": (
        "profiles",
        ("id", "email", "full_name", "role", "is_active", "created_at", "updated_at"),
    ),
    "customers.json": (
        "customers",
        (
            "id",
            "external_id",
            "name",
            "email",
            "company",
            "plan_tier",
            "is_enterprise",
            "created_at",
            "updated_at",
        ),
    ),
    "subscriptions.json": (
        "subscriptions",
        (
            "id",
            "customer_id",
            "plan_tier",
            "seats",
            "monthly_price",
            "status",
            "started_at",
            "expires_at",
            "created_at",
            "updated_at",
        ),
    ),
    "workspaces.json": (
        "workspaces",
        (
            "id",
            "customer_id",
            "name",
            "region",
            "storage_used_bytes",
            "storage_quota_bytes",
            "is_active",
            "created_at",
            "updated_at",
        ),
    ),
    "products.json": (
        "products",
        ("id", "name", "slug", "description", "created_at", "updated_at"),
    ),
    "incidents.json": (
        "incidents",
        (
            "id",
            "title",
            "description",
            "severity",
            "status",
            "affected_products",
            "started_at",
            "resolved_at",
            "created_at",
            "updated_at",
        ),
    ),
    "tickets.json": (
        "tickets",
        (
            "id",
            "reference",
            "customer_id",
            "subject",
            "body",
            "category",
            "status",
            "severity",
            "channel",
            "created_at",
            "updated_at",
        ),
    ),
    "ticket_messages.json": (
        "ticket_messages",
        ("id", "ticket_id", "author_type", "body", "is_internal", "created_at"),
    ),
}

KNOWLEDGE_TABLE = (
    "support_articles",
    ("id", "slug", "title", "body", "category", "tags", "is_published", "created_at", "updated_at"),
)

HEADER = """-- CloudDesk demo seed data — GENERATED FILE, do not edit by hand.
-- Source: sample_data/*.json and sample_data/knowledge_base/*.md
-- Regenerate:  python scripts/generate_seed_sql.py
--
-- Ids are deterministic UUID5 of stable keys, so re-running this script on a
-- seeded database updates rows instead of duplicating them (ON CONFLICT DO NOTHING).
-- Tickets insert with NULL category/severity: the workflow classifies them (F2/F3).

BEGIN;
"""

FOOTER = """
COMMIT;
"""


def sql_literal(value: Any) -> str:
    """Render a Python value as a Postgres SQL literal."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, datetime):
        return f"'{value.isoformat()}'"
    if isinstance(value, list):
        inner = ", ".join(sql_literal(v) for v in value)
        return (
            f"'{inner}'::json"
            if all(isinstance(v, str) for v in value)
            else f"'{json.dumps(value)}'::json"
        )
    if isinstance(value, dict):
        return f"'{json.dumps(value)}'::json"
    text = str(value).replace("'", "''")
    return f"'{text}'"


def _split_sql_values(values: str) -> list[str]:
    """Split the comma-separated VALUES clause, respecting single-quoted strings.

    Postgres escapes a literal quote by doubling it (``''``), which a plain
    ``split(", ")`` would break on. Returns one raw literal per column.
    """
    parts: list[str] = []
    buf: list[str] = []
    in_string = False
    i = 0
    while i < len(values):
        ch = values[i]
        if ch == "'":
            if in_string and i + 1 < len(values) and values[i + 1] == "'":
                buf.append("''")
                i += 2
                continue
            in_string = not in_string
            buf.append(ch)
        elif ch == "," and not in_string:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
        i += 1
    if buf:
        parts.append("".join(buf).strip())
    return parts


def emit_insert(table: str, columns: tuple[str, ...], row: dict[str, Any]) -> str:
    """One ``INSERT ... ON CONFLICT (id) DO NOTHING`` statement."""
    cols = ", ".join(columns)
    values = ", ".join(sql_literal(row.get(col)) for col in columns)
    return f"INSERT INTO {table} ({cols}) VALUES ({values}) ON CONFLICT (id) DO NOTHING;"


def generate(data_dir: Path) -> str:
    """Build the full seed.sql text from the sample data directory."""
    parts = [HEADER]
    for name in DATA_FILES:
        table, columns = TABLE_FOR_FILE[name]
        rows = build_rows(name, load_json(data_dir, name))
        parts.append(f"\n-- {table} ({len(rows)} rows)\n")
        parts.extend(emit_insert(table, columns, row) for row in rows)

    table, columns = KNOWLEDGE_TABLE
    now = datetime.now().isoformat(timespec="seconds")
    parts.append(f"\n-- {table} ({len(columns)} columns)\n")
    for row in load_knowledge_base(data_dir):
        row.setdefault("created_at", now)
        row.setdefault("updated_at", now)
        parts.append(emit_insert(table, columns, row))

    parts.append(FOOTER)
    return "\n".join(parts)


def main() -> None:
    """CLI entry point: regenerate database/seed.sql."""
    parser = argparse.ArgumentParser(description="Generate database/seed.sql from sample_data/")
    parser.add_argument("--data-dir", type=Path, default=REPO_ROOT / "sample_data")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "database" / "seed.sql")
    args = parser.parse_args()

    sql = generate(args.data_dir)
    args.out.write_text(sql, encoding="utf-8")
    print(f"Wrote {args.out} ({len(sql.splitlines())} lines)")


if __name__ == "__main__":
    main()
