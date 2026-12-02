from __future__ import annotations

import copy

import pytest

from nl2sql.catalog import Catalog, CatalogError

MINIMAL = {
    "tables": {
        "a": {
            "description": "table a",
            "columns": {
                "id": {"type": "integer", "primary_key": True},
                "secret": {"type": "text", "expose": False, "reason": "private"},
            },
        },
        "b": {
            "description": "table b",
            "columns": {"a_id": {"type": "integer", "references": "a.id"}},
        },
    }
}


def test_minimal_catalog_loads() -> None:
    catalog = Catalog.from_dict(copy.deepcopy(MINIMAL))
    assert catalog.exposed_schema() == {"a": ["id"], "b": ["a_id"]}


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (
            lambda d: d["tables"]["a"]["columns"]["secret"].update(expos=False),
            "unknown key",
        ),  # typo
        (lambda d: d["tables"]["a"]["columns"]["secret"].update(expose="false"), "true or false"),
        (lambda d: d["tables"]["a"]["columns"]["secret"].pop("reason"), "need a 'reason'"),
        (lambda d: d["tables"]["b"]["columns"]["a_id"].update(references="a.nope"), "unknown"),
        (lambda d: d["tables"]["a"]["columns"]["id"].pop("type"), "missing 'type'"),
        (lambda d: d["tables"]["a"].update(columns={}), "no columns"),
        (lambda d: d.update(tabls={}), "unknown key"),
        (
            lambda d: d["tables"]["b"]["columns"]["a_id"].update(references="a.secret"),
            "references hidden",
        ),
    ],
)
def test_malformed_catalogs_are_rejected(mutate, message: str) -> None:
    raw = copy.deepcopy(MINIMAL)
    mutate(raw)
    with pytest.raises(CatalogError, match=message):
        Catalog.from_dict(raw)


def test_hidden_table_needs_a_reason() -> None:
    raw = copy.deepcopy(MINIMAL)
    raw["tables"]["b"]["expose"] = False
    with pytest.raises(CatalogError, match="hidden tables need a 'reason'"):
        Catalog.from_dict(raw)


# ---- the real catalog --------------------------------------------------------------------
def test_real_catalog_hides_what_the_policy_says(catalog: Catalog) -> None:
    exposed = catalog.exposed_schema()
    assert "payments" not in exposed
    assert not {
        "phone",
        "credit_limit",
        "contact_first_name",
        "contact_last_name",
        "postal_code",
    } & set(exposed["customers"])
    assert not {"email", "extension"} & set(exposed["employees"])
    assert "comments" not in exposed["orders"]
    assert catalog.grants() == exposed


def test_every_hidden_item_has_a_reason(catalog: Catalog) -> None:
    for table in catalog.tables:
        assert table.expose or table.reason
        for column in table.columns:
            assert column.expose or column.reason, f"{table.name}.{column.name}"


def test_prompt_text_contains_only_exposed_names(catalog: Catalog) -> None:
    text = catalog.schema_prompt()
    assert "customer_name" in text and "BUSINESS DEFINITIONS" in text and "revenue" in text

    hidden_tables = {t.name for t in catalog.tables if not t.expose}
    assert hidden_tables == {"payments"}
    assert not any(name in text for name in hidden_tables)

    exposed_names = {c.name for t in catalog.exposed_tables for c in t.exposed_columns}
    hidden_names = {
        c.name for t in catalog.tables for c in t.columns if not (t.expose and c.expose)
    }
    # Identifier-style names are unambiguous in free text. Plain words ("amount", "state") can
    # legitimately appear in the glossary, so only the listed ones are checked by name.
    identifiers = {n for n in hidden_names - exposed_names if "_" in n}
    assert {"credit_limit", "contact_last_name", "postal_code", "check_number"} <= identifiers
    assert not [n for n in identifiers if n in text]
    for plain in ("phone", "email", "comments", "extension"):
        assert plain in hidden_names and plain not in text
