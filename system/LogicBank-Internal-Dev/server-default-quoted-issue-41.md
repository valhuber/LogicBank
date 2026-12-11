---
title: "Quoted Server Defaults Applied With Their Quotes" — GitHub Issue #41 (Fixed, 1.34.12)
Description: LogicBank applies a column's server_default to a new row before its rules run; a default written as SQL text with quotes, text("'Started'"), was applied as the 9-character "'Started'"
Source: logic_bank/exec_row_logic/logic_row.py (LogicRow.get_default_for_type, LogicRow.unquote_sql_literal; called from the server-defaults pass on insert)
Usage: Read before touching how LogicBank reads server_default, or assuming a default's SQL text is its value.
version: 1.0
changelog:
  - 1.0 (Dec 2026) - Initial writeup. Fixed by unquoting a SQL string literal before converting it to the column's type. Regression suite examples/server_default_quoted/.
---

# Quoted Server Defaults Applied With Their Quotes

## TL;DR

[GitHub issue #41](https://github.com/valhuber/LogicBank/issues/41). On insert, LogicBank fills in each column the client left `None` from the column's `server_default`, so rules see the
value the database would assign. The default arrives as **SQL text**. For a string default that text includes the SQL
quotes: sqlacodegen (GenAI-Logic's `rebuild-from-database`) turns

```sql
fulfillment_status TEXT DEFAULT 'Started'
```

into

```python
fulfillment_status = Column(Text, server_default=text("'Started'"))
```

`get_default_for_type` converted that text with the column's Python type, `str("'Started'")`, which keeps the quotes.
So every new row had status `'Started'` (with quotes): a rule testing `status == 'Started'` failed on every insert,
and the stored value carried the quotes. A quoted number (`text("'5'")` on an Integer) failed `int()` and was
skipped silently.

## Found

A GenAI-Logic build of an Order with states (`basic_demo_states`, Dec 2026): new Orders were rejected by the
allowed-moves constraint. The build worked around it by setting the state in an insert event, and reported it as a
LogicBank bug in its ad-libs. Other TEXT defaults in the same project (`Product.green DEFAULT 'no'`) were still wrong
on API inserts.

## Fix

`LogicRow.unquote_sql_literal(default_str)`: if the text starts and ends with a single quote, return what is between
them, with `''` read as one quote (SQL escaping). `get_default_for_type` calls it first, so the type conversion that
follows sees the value. Unchanged: unquoted text (`0.25`, `CURRENT_TIMESTAMP`), and a `server_default` given as a
plain Python string (`server_default="Plain"`), which never had quotes.

## Test

`examples/server_default_quoted/`: a quoted string default, an escaped quote inside (`'O''Brien'`), a Python string
default, a quoted and an unquoted number, and a client value that must win over the default. Before the fix, 4 of 5
failed with the constraint seeing `'Started'`.
