# MSSQL → MySQL Migration

A small, dependency-light pair of Python scripts that migrate an entire **Microsoft SQL Server** database (schema + data) into **MySQL 5.7+**, then verify that every table's row counts match.

It reads the schema straight from `INFORMATION_SCHEMA` / `sys.*` catalog views, maps SQL Server column types to sensible MySQL equivalents, recreates tables (with primary keys, `AUTO_INCREMENT` identity columns, and secondary indexes), copies the data in batches, and keeps going even when individual rows or tables fail — printing a summary of everything at the end.

## Features

- **Full schema copy** — tables, columns, primary keys, and secondary/unique indexes.
- **Type mapping** — covers the common SQL Server types (`bit`, `money`, `uniqueidentifier`, `datetime2`, `varbinary`, `nvarchar(max)`, `xml`, etc.) with reasonable MySQL fallbacks.
- **Identity → AUTO_INCREMENT** for single-column integer primary keys.
- **Batched inserts** (`executemany`, 2000 rows/batch) with automatic row-by-row retry when a batch fails, so one bad row doesn't stop the table.
- **Resilient** — a failed table doesn't abort the run; every failure is collected and reported in a final summary.
- **Row-size fallback** — automatically converts oversized `VARCHAR` columns to `TEXT` when MySQL rejects the row size (errors 1118 / 1074).
- **Verification script** — compares source vs. destination row counts table-by-table and lists any mismatches.

## Requirements

- Python 3
- [`pymssql`](https://pypi.org/project/pymssql/) — source (SQL Server) driver
- [`pymysql`](https://pypi.org/project/pymysql/) — destination (MySQL) driver

```bash
pip install pymssql pymysql
```

## Configuration

Both scripts have the connection settings at the top. Edit them to point at your servers before running.

In `mssql_to_mysql.py`:

```python
SRC = dict(server='MSSQL HOST', port=1433, user='MSSQL_USER', password='MSSQL_Pass',
           database='MSSQL_DB_NAME', tds_version='7.4')
DST = dict(host='MYSQL HOST', port=3306, user='MYSQL_USER', password='MYSQL_Pass',
           database='MYSQL_DB_NAME', charset='utf8mb4', local_infile=True)
```

Update the matching values in `verify.py` too.

> **Note:** the target MySQL database must already exist. Create it first, e.g. `CREATE DATABASE mydb CHARACTER SET utf8mb4;`

## Usage

**1. Run the migration:**

```bash
python3 mssql_to_mysql.py
```

This drops and recreates each table in the target database, so make sure the destination is empty or safe to overwrite. Output looks like:

```
Connecting to MSSQL...
Tables: 42  PKs: 40  Indexes: 78
Connecting to MySQL...
Created 42 tables. Create failures: 0
  Customers: 15230 rows
  Orders: 88112 rows
  ...
===== SUMMARY =====
Tables created : 42 / 42
Tables w/ data : 42
Total rows     : 1204551
Indexes made   : 78
Failures       : 0
```

**2. Verify the migration:**

```bash
python3 verify.py
```

```
Tables compared : 42
MSSQL total rows: 1204551
MySQL total rows: 1204551
Mismatches      : 0
```

## How it works?

1. **Read metadata** — queries `INFORMATION_SCHEMA.COLUMNS`, primary-key constraints, and `sys.indexes` to learn every table's structure.
2. **Create tables** — builds `CREATE TABLE` DDL with mapped types, primary keys, and `AUTO_INCREMENT`; retries with a `TEXT` fallback if MySQL rejects the row size.
3. **Copy data** — streams each source table with `fetchmany` and bulk-inserts into MySQL, falling back to per-row inserts on batch errors.
4. **Build indexes** — recreates non-primary secondary and unique indexes.

During the load, foreign-key checks, unique checks, and strict mode are disabled for speed and to tolerate legacy data; foreign-key checks are re-enabled at the end.

## Caveats & limitations

- **Foreign keys are not migrated** — only tables, PKs, and indexes. Add FK constraints manually afterwards if you need them.
- **Views, stored procedures, triggers, and functions are not migrated** — data and table structure only.
- Unmapped/exotic types (`sql_variant`, `hierarchyid`, `geography`, …) fall back to `LONGTEXT`.
- `datetimeoffset` is stored as `VARCHAR(40)` (no native MySQL 5.7 equivalent).
- Table names are recreated **without** the source schema prefix (`dbo.Foo` → `Foo`). Two tables with the same name in different schemas would collide.
- Targets MySQL 5.7 conventions (`ROW_FORMAT=DYNAMIC`, `utf8mb4`). Works on MySQL 8 too.

## License

MIT — do whatever you like. Provided as-is, with no warranty. **Always back up your data before running a migration.**
