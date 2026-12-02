# Dataset: ClassicModels

The system is evaluated on **ClassicModels**, a small retail database (a distributor of scale models of
classic cars, motorcycles, planes and so on) that is widely used for teaching SQL. It has the entities the
project plan calls for (customers, orders, products, order details) plus a billing table (`payments`) and
an HR-like table (`employees`), which makes it possible to test restricted access realistically.

## Provenance

| | |
|---|---|
| Source | "MySQL Sample Database", mysqltutorial.org |
| File | `https://www.mysqltutorial.org/wp-content/uploads/2023/10/mysqlsampledatabase.zip` |
| SHA-256 | `bfc5e2ef11d7d51b1b78211cd85df842bffd29f032f2484319b88188b3fcaff6` |
| Fetched by | `nl2sql data download` (verifies the checksum, refuses a changed file) |

The raw file is **not stored in this repository** (`data/raw/` is git-ignored). The capstone plan delivers
the database as a link to the public source plus the loader, which is what this repository does. Check the
source site's terms before redistributing the file.

## What the loader changes

`nl2sql data load` parses the MySQL `INSERT` statements with sqlglot and writes them to PostgreSQL using
[`db/schema.sql`](../db/schema.sql):

- camelCase identifiers become `snake_case` (`customerNumber` to `customer_number`, `MSRP` to `msrp`), so the
  model never has to quote identifiers.
- `productlines` becomes `product_lines`, `orderdetails` becomes `order_details`.
- `product_lines.html_description` and `.image` are dropped (always NULL in the source).
- Types, keys and foreign keys are kept. **No data values are changed.**

After loading, row counts are checked against the source and `config/catalog.yaml` is checked against the
live schema and the value lists it declares. A mismatch aborts the load and rolls back.

| Table | Rows |
|---|---:|
| product_lines | 7 |
| products | 110 |
| offices | 7 |
| employees | 23 |
| customers | 122 |
| orders | 326 |
| payments | 273 |
| order_details | 2,996 |

Orders run from 2003-01-06 to 2005-05-31. Relative dates ("last quarter") therefore count back from a
**reference date**, by default 2005-06-01 (the day after the last order). The agent is told to use explicit
date literals and the validator rejects `CURRENT_DATE` and `NOW()`.

## Schema

```mermaid
erDiagram
    product_lines ||--o{ products : "product_line"
    products ||--o{ order_details : "product_code"
    orders ||--|{ order_details : "order_number"
    customers ||--o{ orders : "customer_number"
    customers ||--o{ payments : "customer_number"
    employees ||--o{ customers : "sales_rep_employee_number"
    employees ||--o{ employees : "reports_to"
    offices ||--o{ employees : "office_code"
```

## Who may see what

The persona is a sales or marketing manager. Hidden items are not shown to the model, are rejected by the
validator, and are not granted to the database role. `nl2sql policy` regenerates this table from
[`config/catalog.yaml`](../config/catalog.yaml).

| Object | Hidden | Reason |
|---|---|---|
| `product_lines.text_description` | column | Long marketing copy; not needed for reporting. |
| `products.product_description` | column | Long free text; not needed for reporting. |
| `offices.phone`, `address_line1`, `address_line2`, `postal_code` | column | Contact detail. |
| `employees.email`, `extension` | column | Personal contact detail. |
| `customers.contact_first_name`, `contact_last_name` | column | Personal data (customer contact person). |
| `customers.phone`, `address_line1`, `address_line2`, `postal_code` | column | Personal contact detail. |
| `customers.credit_limit` | column | Confidential financial information. |
| `payments` | entire table | Billing records are not available for sales and marketing reporting. |
| `orders.comments` | column | Free text; low reporting value and an untrusted-text injection surface. |

## Business definitions

Natural language is ambiguous ("revenue" could include cancelled orders). The glossary in the catalog fixes
the definitions, the agent is given them, and the benchmark's gold SQL follows them:

- **revenue / sales**: `SUM(quantity_ordered * price_each)` over orders whose status is not `Cancelled`
- **profit**: `SUM(quantity_ordered * (price_each - buy_price))`, same filter
- **open orders**: status `In Process` or `On Hold`; **late shipment**: `shipped_date > required_date`
- quarters and years are calendar periods; time-based sales questions use `orders.order_date`

## Known quirks and threats to validity

- The source spells one job title `'Sale Manager (EMEA)'`. It is kept as stored and listed in the catalog.
- ClassicModels is public and may appear in language-model training data, which can flatter accuracy. The
  renamed columns and the added business rules reduce, but do not remove, that effect. State it as a limitation.
- 326 orders is tiny. Accuracy on 30 questions is a noisy estimate: an observed 80% (24 of 30) is
  compatible with a true accuracy anywhere from about 61% to 92% (95% exact binomial interval).
