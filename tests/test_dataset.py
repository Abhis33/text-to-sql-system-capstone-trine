"""Offline tests for the dataset module (no network, no database)."""

from __future__ import annotations

import zipfile
from decimal import Decimal

import pytest

from nl2sql.dataset import ZIP_NAME, DatasetError, ensure_source, parse_dump, snake

DUMP = r"""
/* header */
CREATE TABLE ignored (x int);

insert  into productlines(productLine,textDescription,htmlDescription,image) values
('Cars','It\'s a "car"\r\nline two',NULL,NULL);

insert  into orderdetails(orderNumber,productCode,quantityOrdered,priceEach,orderLineNumber) values
(10100,'S18_1749',30,'136.00',3),(10101,'S18_2325',-5,99.5,4);
"""


def test_snake_case() -> None:
    assert [snake(n) for n in ("customerNumber", "MSRP", "addressLine1", "orderLineNumber", "city")] == [
        "customer_number", "msrp", "address_line1", "order_line_number", "city",
    ]  # fmt: skip


def test_parse_dump_renames_drops_and_decodes() -> None:
    data = parse_dump(DUMP)
    assert set(data) == {"product_lines", "order_details"}

    lines = data["product_lines"]
    assert lines.columns == (
        "product_line",
        "text_description",
    )  # html_description and image dropped
    assert lines.rows == [("Cars", 'It\'s a "car"\r\nline two')]  # MySQL escapes decoded

    details = data["order_details"]
    assert details.columns == (
        "order_number",
        "product_code",
        "quantity_ordered",
        "price_each",
        "order_line_number",
    )
    assert details.rows == [
        (10100, "S18_1749", 30, "136.00", 3),
        (10101, "S18_2325", -5, Decimal("99.5"), 4),
    ]


def test_a_changed_download_is_refused(tmp_path) -> None:
    with zipfile.ZipFile(tmp_path / ZIP_NAME, "w") as archive:
        archive.writestr("mysqlsampledatabase.sql", "-- tampered")
    with pytest.raises(DatasetError, match="SHA-256"):
        ensure_source(tmp_path)
