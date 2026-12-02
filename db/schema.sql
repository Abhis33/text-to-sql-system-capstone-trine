-- Target schema for the ClassicModels sample database on PostgreSQL.
--
-- Derived from the public MySQL script (see docs/dataset.md). Changes from the original:
--   * snake_case identifiers (Postgres folds unquoted names to lower case, so camelCase
--     would force the model to quote every identifier)
--   * productlines -> product_lines, orderdetails -> order_details
--   * product_lines.html_description and .image dropped (always NULL in the source)
--   * numeric(10,2) / date / smallint types and foreign keys kept as in the source
--
-- Executed by `nl2sql data load`. Safe to re-run: it only drops these eight tables.

DROP TABLE IF EXISTS order_details, orders, payments, customers, employees,
                     offices, products, product_lines CASCADE;

CREATE TABLE product_lines (
    product_line     varchar(50) PRIMARY KEY,
    text_description varchar(4000)
);

CREATE TABLE products (
    product_code        varchar(15) PRIMARY KEY,
    product_name        varchar(70)   NOT NULL,
    product_line        varchar(50)   NOT NULL REFERENCES product_lines (product_line),
    product_scale       varchar(10)   NOT NULL,
    product_vendor      varchar(50)   NOT NULL,
    product_description text          NOT NULL,
    quantity_in_stock   smallint      NOT NULL,
    buy_price           numeric(10,2) NOT NULL,
    msrp                numeric(10,2) NOT NULL
);

CREATE TABLE offices (
    office_code    varchar(10) PRIMARY KEY,
    city           varchar(50) NOT NULL,
    phone          varchar(50) NOT NULL,
    address_line1  varchar(50) NOT NULL,
    address_line2  varchar(50),
    state          varchar(50),
    country        varchar(50) NOT NULL,
    postal_code    varchar(15) NOT NULL,
    territory      varchar(10) NOT NULL
);

CREATE TABLE employees (
    employee_number integer PRIMARY KEY,
    last_name       varchar(50)  NOT NULL,
    first_name      varchar(50)  NOT NULL,
    extension       varchar(10)  NOT NULL,
    email           varchar(100) NOT NULL,
    office_code     varchar(10)  NOT NULL REFERENCES offices (office_code),
    reports_to      integer REFERENCES employees (employee_number),
    job_title       varchar(50)  NOT NULL
);

CREATE TABLE customers (
    customer_number           integer PRIMARY KEY,
    customer_name             varchar(50) NOT NULL,
    contact_last_name         varchar(50) NOT NULL,
    contact_first_name        varchar(50) NOT NULL,
    phone                     varchar(50) NOT NULL,
    address_line1             varchar(50) NOT NULL,
    address_line2             varchar(50),
    city                      varchar(50) NOT NULL,
    state                     varchar(50),
    postal_code               varchar(15),
    country                   varchar(50) NOT NULL,
    sales_rep_employee_number integer REFERENCES employees (employee_number),
    credit_limit              numeric(10,2)
);

CREATE TABLE payments (
    customer_number integer       NOT NULL REFERENCES customers (customer_number),
    check_number    varchar(50)   NOT NULL,
    payment_date    date          NOT NULL,
    amount          numeric(10,2) NOT NULL,
    PRIMARY KEY (customer_number, check_number)
);

CREATE TABLE orders (
    order_number    integer PRIMARY KEY,
    order_date      date        NOT NULL,
    required_date   date        NOT NULL,
    shipped_date    date,
    status          varchar(15) NOT NULL,
    comments        text,
    customer_number integer     NOT NULL REFERENCES customers (customer_number)
);

CREATE TABLE order_details (
    order_number      integer       NOT NULL REFERENCES orders (order_number),
    product_code      varchar(15)   NOT NULL REFERENCES products (product_code),
    quantity_ordered  integer       NOT NULL,
    price_each        numeric(10,2) NOT NULL,
    order_line_number smallint      NOT NULL,
    PRIMARY KEY (order_number, product_code)
);

-- Join paths used by most reports are indexed; the data set is tiny, so this is for hygiene.
CREATE INDEX ON orders (customer_number);
CREATE INDEX ON orders (order_date);
CREATE INDEX ON order_details (product_code);
CREATE INDEX ON products (product_line);
CREATE INDEX ON customers (sales_rep_employee_number);
