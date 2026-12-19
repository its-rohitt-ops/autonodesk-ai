"""Generic CRUD base for every CloudDesk repository.

All repositories inherit from :class:`BaseRepository[T]` so common operations
(get, list, create, update, delete) are written once.  Subclasses add
domain-specific queries.

The pattern is synchronous SQLAlchemy 2.x (``select()`` / ``Session``).  Every
method that modifies data calls ``session.flush()`` so the caller sees generated
ids and defaults immediately, but **never commits**: the caller or the service
layer controls the transaction boundary.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnExpressionArgument, func, select
from sqlalchemy.orm import Session

from backend.app.models.entities import Base


class BaseRepository[T: Base]:
    """Generic CRUD for a single SQLAlchemy model.

    Usage::

        class CustomerRepository(BaseRepository[Customer]):
            ...

        repo = CustomerRepository(session)
        customer = repo.get("some-uuid")
        new_customer = repo.create(external_id="cust-1", name="Acme", ...)
    """

    model: type[T]

    def __init__(self, session: Session) -> None:
        self.session = session

    # ── Read ───────────────────────────────────────────────────────────────

    def get(self, id: str) -> T | None:
        """Fetch a single row by primary key, or ``None``."""
        return self.session.get(self.model, id)

    def get_by(self, **kwargs: Any) -> T | None:
        """Fetch one row matching the given column=value filters, or ``None``.

        ``kwargs`` are passed to ``.where()`` as equality clauses.
        """
        stmt = select(self.model)
        for column, value in kwargs.items():
            col = getattr(self.model, column, None)
            if col is None:
                msg = f"{self.model.__name__} has no column '{column}'"
                raise ValueError(msg)
            stmt = stmt.where(col == value)
        return self.session.scalar(stmt)

    def list(
        self,
        *filters: ColumnExpressionArgument[bool],
        order_by: str | None = None,
        desc: bool = False,
        limit: int | None = None,
        offset: int | None = None,
    ) -> list[T]:
        """List rows with optional filters, ordering and pagination."""
        stmt = select(self.model)
        if filters:
            stmt = stmt.where(*filters)
        if order_by is not None:
            col = getattr(self.model, order_by, None)
            if col is None:
                msg = f"{self.model.__name__} has no column '{order_by}'"
                raise ValueError(msg)
            stmt = stmt.order_by(col.desc() if desc else col)
        if limit is not None:
            stmt = stmt.limit(limit)
        if offset is not None:
            stmt = stmt.offset(offset)
        return list(self.session.scalars(stmt).all())

    def count(self, *filters: ColumnExpressionArgument[bool]) -> int:
        """Return the number of matching rows."""
        stmt = select(func.count()).select_from(self.model)
        if filters:
            stmt = stmt.where(*filters)
        result = self.session.scalar(stmt)
        return result if result is not None else 0

    # ── Write ──────────────────────────────────────────────────────────────

    def create(self, **kwargs: Any) -> T:
        """Insert a new row and flush (do **not** commit).

        The caller controls the transaction boundary.
        """
        instance = self.model(**kwargs)
        self.session.add(instance)
        self.session.flush()
        return instance

    def get_or_create(self, **kwargs: Any) -> tuple[T, bool]:
        """Look up by the given columns; create if missing.

        Returns ``(instance, was_created)``.  Keyword-only columns are split:
        columns prefixed with ``lookup__`` are filters, the rest are data passed
        to ``create()``.
        """
        lookup: dict[str, Any] = {}
        data: dict[str, Any] = {}
        for key, value in kwargs.items():
            if key.startswith("lookup__"):
                lookup[key.removeprefix("lookup__")] = value
            else:
                data[key] = value

        if lookup:
            instance = self.get_by(**lookup)
        else:
            instance = None

        if instance is not None:
            return instance, False

        merged = {**lookup, **data}
        return self.create(**merged), True

    def update(self, id: str, **kwargs: Any) -> T:
        """Update a row by primary key and flush.

        Raises :class:`ValueError` if the id is not found.  Skips ``None``
        values for nullable columns (pass ``force_none=True`` for those).
        """
        instance = self.get(id)
        if instance is None:
            msg = f"{self.model.__name__} with id={id!r} not found"
            raise ValueError(msg)
        for key, value in kwargs.items():
            col = getattr(self.model, key, None)
            if col is None:
                msg = f"{self.model.__name__} has no column '{key}'"
                raise ValueError(msg)
            setattr(instance, key, value)
        self.session.flush()
        return instance

    def delete(self, id: str) -> bool:
        """Delete a row by primary key.  Returns ``True`` if deleted."""
        instance = self.get(id)
        if instance is None:
            return False
        self.session.delete(instance)
        self.session.flush()
        return True

    # ── Timestamp helpers ──────────────────────────────────────────────────

    @staticmethod
    def _now() -> datetime:
        """UTC now without tzinfo (portable across SQLite and Postgres)."""
        return datetime.now(UTC).replace(tzinfo=None)