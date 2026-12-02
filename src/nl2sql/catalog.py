"""The semantic catalog: which tables and columns exist, which are exposed, and what they mean.

`config/catalog.yaml` is parsed strictly. An unknown key or a non-boolean `expose` is an
error, because a typo such as `expos: false` would otherwise leave a column exposed.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


class CatalogError(ValueError):
    """The catalog file is malformed."""


@dataclass(frozen=True)
class Column:
    name: str
    type: str
    description: str = ""
    primary_key: bool = False
    references: str | None = None  # "table.column"
    values: tuple[str, ...] = ()  # known values of a low-cardinality column
    expose: bool = True
    reason: str = ""  # why it is hidden


@dataclass(frozen=True)
class Table:
    name: str
    description: str
    columns: tuple[Column, ...]
    expose: bool = True
    reason: str = ""

    @property
    def exposed_columns(self) -> tuple[Column, ...]:
        return tuple(c for c in self.columns if self.expose and c.expose)

    @property
    def fully_exposed(self) -> bool:
        return self.expose and all(c.expose for c in self.columns)


@dataclass(frozen=True)
class GlossaryEntry:
    term: str
    definition: str


@dataclass(frozen=True)
class Catalog:
    dialect: str
    schema: str
    tables: tuple[Table, ...]
    glossary: tuple[GlossaryEntry, ...]

    # ---- lookup -------------------------------------------------------------------------
    def table(self, name: str) -> Table | None:
        wanted = name.lower()
        return next((t for t in self.tables if t.name == wanted), None)

    @property
    def exposed_tables(self) -> tuple[Table, ...]:
        return tuple(t for t in self.tables if t.exposed_columns)

    def exposed_schema(self) -> dict[str, list[str]]:
        """{table: [exposed columns]} for every table with at least one exposed column."""
        return {t.name: [c.name for c in t.exposed_columns] for t in self.exposed_tables}

    def grants(self) -> dict[str, list[str]]:
        """Column-level SELECT grants for the read-only role. Identical to the exposed schema."""
        return self.exposed_schema()

    # ---- prompt text --------------------------------------------------------------------
    def schema_prompt(self) -> str:
        """Schema and business definitions as shown to the model. Hidden items never appear."""
        lines = [f'DATABASE SCHEMA ({self.dialect}, schema "{self.schema}")']
        for table in self.exposed_tables:
            lines += ["", f"{table.name}: {table.description}"]
            for col in table.exposed_columns:
                notes = [col.type]
                if col.primary_key:
                    notes.append("primary key")
                if col.references:
                    notes.append(f"foreign key -> {col.references}")
                line = f"  - {col.name} ({', '.join(notes)})"
                if col.description:
                    line += f": {col.description}"
                if col.values:
                    line += " Values: " + ", ".join(f"'{v}'" for v in col.values) + "."
                lines.append(line)
        if self.glossary:
            lines += ["", "BUSINESS DEFINITIONS"]
            lines += [f"- {g.term}: {g.definition}" for g in self.glossary]
        return "\n".join(lines)

    # ---- loading ------------------------------------------------------------------------
    @classmethod
    def load(cls, path: Path | str) -> Catalog:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(raw)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Catalog:
        _check_keys(raw, {"database", "glossary", "tables"}, "catalog")
        db = raw.get("database") or {}
        _check_keys(db, {"dialect", "schema"}, "database")
        glossary = tuple(_glossary(g) for g in raw.get("glossary") or [])
        tables = tuple(_table(name, body) for name, body in (raw.get("tables") or {}).items())
        catalog = cls(db.get("dialect", "postgres"), db.get("schema", "public"), tables, glossary)
        catalog._check_references()
        return catalog

    def _check_references(self) -> None:
        for table in self.tables:
            for col in table.columns:
                if col.references is None:
                    continue
                target_table, _, target_col = col.references.partition(".")
                found = self.table(target_table)
                target = (
                    next((c for c in found.columns if c.name == target_col), None)
                    if found
                    else None
                )
                if found is None or target is None:
                    raise CatalogError(
                        f"{table.name}.{col.name} references unknown {col.references}"
                    )
                # The schema prompt prints "foreign key -> target"; that must not name a hidden object.
                if (
                    col in table.exposed_columns
                    and col.expose
                    and not (found.expose and target.expose)
                ):
                    raise CatalogError(
                        f"{table.name}.{col.name} is exposed but references hidden {col.references}"
                    )


def _check_keys(obj: Any, allowed: set[str], where: str) -> None:
    if not isinstance(obj, dict):
        raise CatalogError(f"{where}: expected a mapping, got {type(obj).__name__}")
    unknown = set(obj) - allowed
    if unknown:
        raise CatalogError(f"{where}: unknown key(s) {sorted(unknown)}; allowed: {sorted(allowed)}")


def _bool(obj: dict[str, Any], key: str, default: bool, where: str) -> bool:
    value = obj.get(key, default)
    if not isinstance(value, bool):
        raise CatalogError(f"{where}: '{key}' must be true or false, got {value!r}")
    return value


def _glossary(entry: Any) -> GlossaryEntry:
    _check_keys(entry, {"term", "definition"}, "glossary entry")
    return GlossaryEntry(str(entry["term"]), " ".join(str(entry["definition"]).split()))


def _table(name: str, body: dict[str, Any]) -> Table:
    where = f"table {name}"
    _check_keys(body, {"description", "columns", "expose", "reason"}, where)
    expose = _bool(body, "expose", True, where)
    if not expose and not body.get("reason"):
        raise CatalogError(f"{where}: hidden tables need a 'reason'")
    columns = tuple(_column(name, c, spec or {}) for c, spec in (body.get("columns") or {}).items())
    if not columns:
        raise CatalogError(f"{where}: no columns listed")
    return Table(
        name.lower(), str(body.get("description", "")), columns, expose, body.get("reason", "")
    )


def _column(table: str, name: str, spec: dict[str, Any]) -> Column:
    where = f"column {table}.{name}"
    _check_keys(
        spec,
        {"type", "description", "primary_key", "references", "values", "expose", "reason"},
        where,
    )
    if "type" not in spec:
        raise CatalogError(f"{where}: missing 'type'")
    expose = _bool(spec, "expose", True, where)
    if not expose and not spec.get("reason"):
        raise CatalogError(f"{where}: hidden columns need a 'reason'")
    return Column(
        name=name.lower(),
        type=str(spec["type"]),
        description=str(spec.get("description", "")),
        primary_key=_bool(spec, "primary_key", False, where),
        references=spec.get("references"),
        values=tuple(str(v) for v in spec.get("values", ())),
        expose=expose,
        reason=str(spec.get("reason", "")),
    )
