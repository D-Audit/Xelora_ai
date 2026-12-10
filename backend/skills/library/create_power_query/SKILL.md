---
name: create_power_query
category: advanced
description: "Builds a real Power Query (M code) in the workbook and loads it to a sheet table: web pages and JSON/CSV from a URL, CSV/Excel files or whole folders of them, databases, or the workbook's own tables, with transformation steps (filter, rename, change types, merge, unpivot, group). The M code must be a lowercase 'let ... in ...' expression; it is checked first (brackets, case, the web addresses and folders it reaches) and refused with the reason if wrong. The query is added to Data > Queries & Connections, refreshed, and the table is read back (rows, columns, first rows) as proof. Re-using a query_name updates that query. load_to 'connection_only' adds the query without loading it (not run, so not proven). Needs desktop Excel 2016+/365 on Windows. Not for plain SQL connection strings (use import_from_database or create_power_query_connection)."
source: new - real Power Query through Excel's query objects
---

# create_power_query

Builds a real Power Query (M code) in the workbook and loads it to a sheet table, then reads the table back as proof.

## Input schema

```json
{
  "type": "object",
  "properties": {
    "query_name": {
      "type": "string",
      "description": "Name of the query, e.g. 'Sales Data': letters, digits, spaces, underscores, hyphens. Using the name of an existing query updates it."
    },
    "m_code": {
      "type": "string",
      "description": "Power Query M source: a 'let ... in ...' expression with lowercase let/in (M is case-sensitive). Example: let Source = Csv.Document(File.Contents(\"C:\\\\Data\\\\sales.csv\"), [Delimiter=\",\", Encoding=65001]), Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars=true]) in Promoted. Web sources must name their https:// address in the code."
    },
    "dest_sheet_name": {
      "type": "string",
      "description": "Sheet to load the table onto (created if missing; an existing sheet must be empty). Defaults to the query name."
    },
    "dest_cell": {
      "type": "string",
      "description": "Top-left cell of the table, default A1."
    },
    "load_to": {
      "type": "string",
      "enum": ["table", "connection_only"],
      "description": "'table' (default) loads and refreshes it onto a sheet; 'connection_only' only stores the query for other queries to use."
    }
  },
  "required": [
    "query_name",
    "m_code"
  ]
}
```

## Implementation

See `impl.py` in this folder. It exposes a single function `run(**kwargs)`
matching the input schema above.
