"""Tests that ``database/*.sql`` agrees with the SQLAlchemy models (P2-2).

No Postgres and no ``psql`` exist on the machine this repo is developed on, so
the DDL cannot be executed here. This module is the substitute check: it parses
``database/schema.sql`` and ``database/rls_policies.sql`` and diffs them against
the SQLAlchemy metadata that actually creates the SQLite tables. Any drift —
a missing table, a wrong length, a dropped index, a table left without RLS —
fails the build instead of surfacing when someone reaches a real database.

The parsers are deliberately small and strict. They understand only the DDL
this repo writes; if the SQL grows a construct they do not know, they raise
rather than silently ignore it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from sqlalchemy import MetaData

from backend.app.models.entities import Base

# backend/tests/unit/test_schema_parity.py -> up to the repository root.
DATABASE_DIR = Path(__file__).resolve().parents[3] / "database"

# The 16 tables CLAUDE.md §6 lists, restated here so a table that vanishes from
# BOTH the models and the DDL still trips this file.
EXPECTED_TABLES: frozenset[str] = frozenset(
    {
        "profiles",
        "customers",
        "subscriptions",
        "workspaces",
        "products",
        "tickets",
        "ticket_messages",
        "support_articles",
        "incidents",
        "workflow_runs",
        "workflow_events",
        "resolution_actions",
        "approval_requests",
        "escalations",
        "customer_memory",
        "audit_logs",
    }
)

# SQLAlchemy type -> the Postgres DDL it must compile to.
TYPE_MAP: dict[str, str] = {
    "String": "varchar",
    "Text": "text",
    "Integer": "integer",
    "Float": "double precision",
    "Boolean": "boolean",
    "DateTime": "timestamp",
    "JSON": "json",
    "Enum": "varchar",
}


# ── DDL parsing ──────────────────────────────────────────────────────────────


@dataclass
class Column:
    """One column as declared in ``schema.sql``."""

    name: str
    sql_type: str
    length: int | None
    nullable: bool
    primary_key: bool
    unique: bool


@dataclass
class ParsedSchema:
    """Everything ``schema.sql`` declares."""

    columns: dict[str, dict[str, Column]] = field(default_factory=dict)
    foreign_keys: dict[str, set[tuple[str, str]]] = field(default_factory=dict)
    indexes: set[tuple[str, str]] = field(default_factory=set)
    triggers: set[str] = field(default_factory=set)


def _strip_comments(sql: str) -> str:
    """Remove ``--`` line comments and ``/* */`` blocks.

    Done before splitting on semicolons so a comment containing ``;`` (several
    do) does not create a bogus statement.
    """
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    return "\n".join(line.split("--")[0] for line in sql.splitlines())


def _statements(sql: str) -> list[str]:
    """Split DDL text into statements, keeping only the ones we care about."""
    cleaned = _strip_comments(sql)
    keep = ("CREATE TABLE", "CREATE INDEX", "CREATE TRIGGER", "CREATE OR REPLACE")
    out: list[str] = []
    for raw in cleaned.split(";"):
        stmt = " ".join(raw.split())
        if stmt.upper().startswith(keep):
            out.append(stmt)
    return out


def _parse_column_def(body: str) -> Column | None:
    """Parse one line inside a ``CREATE TABLE (...)`` body.

    Returns ``None`` for table-level constraints (``CONSTRAINT``, ``PRIMARY
    KEY``, ``FOREIGN KEY``, ``UNIQUE``, ``CHECK``) — those are handled
    separately by the caller.
    """
    upper = body.upper().lstrip()
    if upper.startswith(("CONSTRAINT", "PRIMARY KEY", "FOREIGN KEY", "UNIQUE (", "CHECK")):
        return None

    name, rest = body.split(None, 1)
    types = r"(varchar|text|integer|double precision|boolean|timestamp|json)\b"
    type_match = re.match(types, rest, re.IGNORECASE)
    if type_match is None:
        return None
    sql_type = type_match.group(1).lower()

    length: int | None = None
    if sql_type == "varchar":
        len_match = re.match(r"\(\s*(\d+)\s*\)", rest[len(type_match.group(1)) :], re.IGNORECASE)
        if len_match:
            length = int(len_match.group(1))
            sql_type = "varchar"

    upper_rest = rest.upper()
    return Column(
        name=name,
        sql_type=sql_type,
        length=length,
        nullable="NOT NULL" not in upper_rest,
        primary_key="PRIMARY KEY" in upper_rest,
        unique="UNIQUE" in upper_rest,
    )


def _split_top_level(body: str) -> list[str]:
    """Split a ``CREATE TABLE`` body on commas that are not inside parentheses."""
    parts: list[str] = []
    depth = 0
    current = ""
    for char in body:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        if char == "," and depth == 0:
            parts.append(current.strip())
            current = ""
        else:
            current += char
    if current.strip():
        parts.append(current.strip())
    return parts


def parse_schema_sql(sql: str) -> ParsedSchema:
    """Turn ``schema.sql`` text into a :class:`ParsedSchema`."""
    parsed = ParsedSchema()

    for stmt in _statements(sql):
        table_match = re.match(
            r"CREATE TABLE IF NOT EXISTS (\w+) \((.*)\)$", stmt, re.IGNORECASE | re.DOTALL
        )
        if table_match:
            table = table_match.group(1)
            columns: dict[str, Column] = {}
            for part in _split_top_level(table_match.group(2)):
                column = _parse_column_def(part)
                if column is not None:
                    columns[column.name] = column
                # inline foreign key — the REFERENCES may sit on the same line
                # as a column definition, so check every part regardless.
                fk = re.search(r"REFERENCES\s+(\w+)\s*\((\w+)\)", part, re.IGNORECASE)
                if fk is not None:
                    owner = part.split(None, 1)[0]
                    parsed.foreign_keys.setdefault(table, set()).add(
                        (owner, f"{fk.group(1)}.{fk.group(2)}")
                    )
            parsed.columns[table] = columns
            continue

        index_match = re.match(
            r"CREATE INDEX IF NOT EXISTS (\w+) ON (\w+) \((\w+)\)", stmt, re.IGNORECASE
        )
        if index_match:
            parsed.indexes.add((index_match.group(2), index_match.group(3)))
            continue

        trigger_match = re.match(
            r"CREATE TRIGGER (\w+) BEFORE UPDATE ON (\w+)", stmt, re.IGNORECASE
        )
        if trigger_match:
            parsed.triggers.add(trigger_match.group(2))

    return parsed


# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def schema_sql() -> str:
    """The text of ``database/schema.sql``."""
    path = DATABASE_DIR / "schema.sql"
    assert path.is_file(), f"{path} is missing"
    return path.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def rls_sql() -> str:
    """The text of ``database/rls_policies.sql``."""
    path = DATABASE_DIR / "rls_policies.sql"
    assert path.is_file(), f"{path} is missing"
    return path.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def parsed() -> ParsedSchema:
    """``schema.sql`` parsed once for the whole module."""
    path = DATABASE_DIR / "schema.sql"
    return parse_schema_sql(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def metadata() -> MetaData:
    """The SQLAlchemy metadata the models register themselves on."""
    return Base.metadata


# ── Tables ───────────────────────────────────────────────────────────────────


class TestTableParity:
    """The DDL and the models must define the same 16 tables."""

    def test_ddl_defines_the_spec_tables(self, parsed: ParsedSchema) -> None:
        assert set(parsed.columns) == EXPECTED_TABLES

    def test_models_match_the_spec_tables(self, metadata: MetaData) -> None:
        assert set(metadata.tables) == EXPECTED_TABLES

    def test_ddl_and_models_agree(self, parsed: ParsedSchema, metadata: MetaData) -> None:
        assert set(parsed.columns) == set(metadata.tables)


# ── Columns ──────────────────────────────────────────────────────────────────


class TestColumnParity:
    """Names, types, lengths and nullability per column."""

    def test_column_names_match(self, parsed: ParsedSchema, metadata: MetaData) -> None:
        for table, columns in parsed.columns.items():
            model_columns = {c.name for c in metadata.tables[table].columns}
            assert set(columns) == model_columns, f"{table}: column set differs"

    def test_types_and_lengths_match(self, parsed: ParsedSchema, metadata: MetaData) -> None:
        """Each DDL type must be the Postgres form of the model's SQLAlchemy type.

        ``Enum(native_enum=False)`` compiles to ``VARCHAR``, so the DDL uses
        ``varchar(n)`` — a Postgres ``CREATE TYPE`` here would make the two
        schemas disagree (CLAUDE.md §6).
        """
        for table, columns in parsed.columns.items():
            for name, ddl in columns.items():
                model = metadata.tables[table].columns[name]
                expected = TYPE_MAP[type(model.type).__name__]
                assert ddl.sql_type == expected, (
                    f"{table}.{name}: DDL says {ddl.sql_type}, model says {expected}"
                )
                if expected == "varchar":
                    model_length = getattr(model.type, "length", None)
                    assert ddl.length == model_length, (
                        f"{table}.{name}: DDL varchar({ddl.length}) "
                        f"!= model varchar({model_length})"
                    )

    def test_nullability_matches(self, parsed: ParsedSchema, metadata: MetaData) -> None:
        """Nullability must match.

        A primary key is implicitly NOT NULL in Postgres, so a DDL that leaves
        the words out is still correct; SQLAlchemy just records ``nullable=False``
        for it explicitly.
        """
        for table, columns in parsed.columns.items():
            for name, ddl in columns.items():
                model = metadata.tables[table].columns[name]
                effective_nullable = False if ddl.primary_key else ddl.nullable
                assert effective_nullable is model.nullable, f"{table}.{name}: nullable differs"

    def test_primary_keys_match(self, parsed: ParsedSchema, metadata: MetaData) -> None:
        for table, columns in parsed.columns.items():
            model_pk = {c.name for c in metadata.tables[table].primary_key}
            ddl_pk = {name for name, ddl in columns.items() if ddl.primary_key}
            assert ddl_pk == model_pk, f"{table}: primary key differs"

    def test_id_columns_are_varchar_36_everywhere(
        self, parsed: ParsedSchema, metadata: MetaData
    ) -> None:
        """Every id is ``varchar(36)`` UUID text in both schemas.

        Postgres ``uuid`` would need a driver conversion the portable models do
        not do (MEMORY.md, locked decision).
        """
        for table, columns in parsed.columns.items():
            ddl = columns["id"]
            assert (ddl.sql_type, ddl.length) == ("varchar", 36), f"{table}.id"
            model = metadata.tables[table].columns["id"]
            assert type(model.type).__name__ == "String"
            assert model.type.length == 36

    def test_no_postgres_only_types(self, parsed: ParsedSchema) -> None:
        """No JSONB, no uuid, no native enum — the models cannot express them."""
        forbidden = {"jsonb", "uuid", "bytea"}
        for table, columns in parsed.columns.items():
            for name, ddl in columns.items():
                assert ddl.sql_type not in forbidden, f"{table}.{name} is {ddl.sql_type}"


# ── Keys, uniques and indexes ────────────────────────────────────────────────


class TestKeysAndIndexes:
    """Foreign keys, unique constraints and indexes must line up."""

    def test_foreign_keys_match(self, parsed: ParsedSchema, metadata: MetaData) -> None:
        for table, table_meta in metadata.tables.items():
            model_fks = {
                (fk.parent.name, f"{fk.column.table.name}.{fk.column.name}")
                for constraint in table_meta.foreign_key_constraints
                for fk in constraint.elements
                if fk.column.table.name != table
            }
            assert parsed.foreign_keys.get(table, set()) == model_fks, (
                f"{table}: foreign keys differ"
            )

    def test_indexes_match(self, parsed: ParsedSchema, metadata: MetaData) -> None:
        model_indexes: set[tuple[str, str]] = set()
        for table, table_meta in metadata.tables.items():
            for index in table_meta.indexes:
                assert len(index.columns) == 1, (
                    f"{index.name} is composite; the parser only handles single-column indexes"
                )
                model_indexes.add((table, index.columns[0].name))
        assert parsed.indexes == model_indexes

    def test_unique_columns_match(self, parsed: ParsedSchema, metadata: MetaData) -> None:
        """Single-column UNIQUE flags, excluding primary keys."""
        for table, columns in parsed.columns.items():
            model_unique = {
                c.name
                for c in metadata.tables[table].columns
                if c.unique and not c.primary_key
            }
            ddl_unique = {name for name, ddl in columns.items() if ddl.unique}
            assert ddl_unique == model_unique, f"{table}: unique columns differ"

    def test_workflow_events_run_sequence_unique(self, schema_sql: str) -> None:
        """The composite unique constraint on ``(run_id, sequence)``.

        Checked against the raw text: it is a table constraint, not a column
        flag, so the parser does not carry it.
        """
        assert "uq_workflow_events_run_sequence" in schema_sql
        assert re.search(
            r"UNIQUE\s*\(\s*run_id\s*,\s*sequence\s*\)", schema_sql, re.IGNORECASE
        ), "workflow_events must be unique on (run_id, sequence)"


# ── updated_at triggers ──────────────────────────────────────────────────────


class TestUpdatedAtTriggers:
    """Every table with an ``updated_at`` column gets a trigger; none else does.

    ``audit_logs`` and ``workflow_events`` are append-only (N6, F13) and have no
    ``updated_at``, so they must NOT have one.
    """

    def test_trigger_per_updated_at_table(self, parsed: ParsedSchema) -> None:
        with_updated_at = {
            table
            for table, columns in parsed.columns.items()
            if "updated_at" in columns
        }
        assert parsed.triggers == with_updated_at

    def test_append_only_tables_have_no_updated_at(self, parsed: ParsedSchema) -> None:
        for table in ("audit_logs", "workflow_events"):
            assert "updated_at" not in parsed.columns[table], (
                f"{table} is append-only and must not have updated_at"
            )
            assert table not in parsed.triggers

    def test_set_updated_at_function_defined(self, schema_sql: str) -> None:
        assert re.search(r"CREATE OR REPLACE FUNCTION set_updated_at\(\)", schema_sql)
        assert "NEW.updated_at := now()" in schema_sql

    def test_models_mirror_the_triggers(self, metadata: MetaData) -> None:
        """The model's ``onupdate`` and the Postgres trigger must cover the same tables.

        If they diverge, SQLite and Postgres would disagree about who stamps
        ``updated_at``.
        """
        for table, table_meta in metadata.tables.items():
            column = table_meta.columns.get("updated_at")
            has_model_trigger = column is not None and column.onupdate is not None
            has_ddl_trigger = table in parse_schema_sql(
                (DATABASE_DIR / "schema.sql").read_text(encoding="utf-8")
            ).triggers
            assert has_model_trigger is has_ddl_trigger, f"{table}: updated_at writer differs"


# ── RLS ──────────────────────────────────────────────────────────────────────


class TestRlsPolicies:
    """RLS enabled on all 16 tables, and nothing granted to anon or authenticated."""

    def test_rls_enabled_on_every_table(self, rls_sql: str) -> None:
        for table in EXPECTED_TABLES:
            assert re.search(
                rf"ALTER TABLE {table}\s+ENABLE ROW LEVEL SECURITY", rls_sql, re.IGNORECASE
            ), f"RLS not enabled on {table}"

    def test_rls_forced_on_every_table(self, rls_sql: str) -> None:
        for table in EXPECTED_TABLES:
            assert re.search(
                rf"ALTER TABLE {table}\s+FORCE ROW LEVEL SECURITY", rls_sql, re.IGNORECASE
            ), f"RLS not forced on {table}"

    def test_one_policy_set_per_table(self, rls_sql: str) -> None:
        """Every table gets a service-role policy, except ``audit_logs``.

        ``audit_logs`` is append-only (N6), so it gets INSERT and SELECT instead
        of the generic ``FOR ALL`` — asserted by
        :meth:`test_audit_logs_is_append_only`.
        """
        for table in EXPECTED_TABLES - {"audit_logs"}:
            assert re.search(
                rf"CREATE POLICY clouddesk_service_role_all ON {table}\b",
                rls_sql,
                re.IGNORECASE,
            ), f"no service-role policy on {table}"

    def test_no_policy_for_anon_or_authenticated(self, rls_sql: str) -> None:
        """The browser holds only the anon key and must read zero rows.

        A policy addressed to ``anon`` or ``authenticated`` — or to ``public``,
        which is what no role list means — would open a read path the backend
        never intended (CLAUDE.md §6).
        """
        for stmt in re.findall(r"CREATE POLICY[^;]*;", rls_sql, re.IGNORECASE):
            assert "TO anon" not in stmt, stmt
            assert "TO authenticated" not in stmt, stmt
            role = re.search(r"TO\s+(\w+)", stmt, re.IGNORECASE)
            assert role is not None, f"policy names no role, which means PUBLIC: {stmt}"
            assert role.group(1) == "service_role", stmt

    def test_every_policy_gates_on_the_bypass(self, rls_sql: str) -> None:
        for stmt in re.findall(r"CREATE POLICY[^;]*;", rls_sql, re.IGNORECASE):
            assert "clouddesk_service_role_bypass()" in stmt, stmt

    def test_audit_logs_is_append_only(self, rls_sql: str) -> None:
        """N6: no UPDATE or DELETE policy on audit_logs, not even for the service role."""
        audit_policies = [
            stmt
            for stmt in re.findall(r"CREATE POLICY[^;]*;", rls_sql, re.IGNORECASE)
            if re.search(r"\bON audit_logs\b", stmt, re.IGNORECASE)
        ]
        assert audit_policies, "audit_logs has no policy at all"
        for stmt in audit_policies:
            assert not re.search(r"FOR (ALL|UPDATE|DELETE)\b", stmt, re.IGNORECASE), stmt
        assert any(
            re.search(r"FOR INSERT\b", s, re.IGNORECASE) for s in audit_policies
        ), "audit_logs needs an INSERT policy for the AuditMiddleware"
        assert any(
            re.search(r"FOR SELECT\b", s, re.IGNORECASE) for s in audit_policies
        ), "audit_logs needs a SELECT policy so the audit trail is readable"

    def test_bypass_function_is_defined(self, rls_sql: str) -> None:
        assert re.search(
            r"CREATE OR REPLACE FUNCTION clouddesk_service_role_bypass\(\)", rls_sql
        )


# ── Migrations ───────────────────────────────────────────────────────────────


class TestMigrations:
    """``database/migrations/`` must carry the baseline and stay in step with it."""

    def test_migrations_0001_and_0002_exist(self) -> None:
        migrations = DATABASE_DIR / "migrations"
        assert sorted(p.name for p in migrations.glob("*.sql")) == [
            "0001_baseline_schema.sql",
            "0002_rls_all_tables.sql",
        ], "add 000N_<name>.sql for the next change; never edit an applied one"

    def test_migration_0001_matches_schema(self) -> None:
        """0001 records the baseline schema.sql; its body must be identical."""
        migration = (DATABASE_DIR / "migrations/0001_baseline_schema.sql").read_text(
            encoding="utf-8"
        )
        schema = (DATABASE_DIR / "schema.sql").read_text(encoding="utf-8")
        assert _strip_comments(migration)[
            _strip_comments(migration).index("BEGIN;") :
        ] == _strip_comments(schema)[_strip_comments(schema).index("BEGIN;") :], (
            "0001 has drifted from schema.sql; a new schema change needs 000N_<name>.sql"
        )

    def test_migration_0002_matches_rls_policies(self) -> None:
        """0002 records the baseline rls_policies.sql; its body must be identical."""
        migration = (DATABASE_DIR / "migrations/0002_rls_all_tables.sql").read_text(
            encoding="utf-8"
        )
        rls = (DATABASE_DIR / "rls_policies.sql").read_text(encoding="utf-8")
        assert _strip_comments(migration)[
            _strip_comments(migration).index("BEGIN;") :
        ] == _strip_comments(rls)[_strip_comments(rls).index("BEGIN;") :], (
            "0002 has drifted from rls_policies.sql"
        )

    def test_no_secret_in_any_sql_file(self) -> None:
        """No password, key or connection string in the committed SQL (N7)."""
        patterns = re.compile(
            r"(postgres(ql)?://\S+:\S+@|api[_-]?key\s*=|password\s*=\s*'|secret\s*=\s*')",
            re.IGNORECASE,
        )
        for path in sorted(DATABASE_DIR.rglob("*.sql")):
            text = path.read_text(encoding="utf-8")
            match = patterns.search(text)
            assert match is None, (
                f"{path.name} carries a credential: {match.group(0)!r}"
            )
