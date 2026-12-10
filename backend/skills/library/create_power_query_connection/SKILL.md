---
name: create_power_query_connection
category: advanced
description: "Adds a classic OLEDB/ODBC database connection with a SQL command and loads the result to a sheet as a refreshable table. Database connection strings only: for web pages, files, folders or any transformation steps use create_power_query (real Power Query / M code) instead. Best-effort - the connection string may need adjusting or a driver installed."
source: migrated from skills/excel_extended.py
---

# create_power_query_connection

Adds a classic OLEDB/ODBC database connection with a SQL command and loads the result to a sheet as a refreshable table. For web pages, files, folders or transformation steps use create_power_query.

## Input schema

```json
{
  "type": "object",
  "properties": {
    "connection_name": {
      "type": "string"
    },
    "connection_string": {
      "type": "string",
      "description": "OLEDB/ODBC connection string"
    },
    "command_text": {
      "type": "string",
      "description": "SQL query or source command"
    },
    "dest_sheet_name": {
      "type": "string"
    },
    "dest_cell": {
      "type": "string",
      "default": "A1"
    }
  },
  "required": [
    "connection_name",
    "connection_string",
    "command_text",
    "dest_sheet_name"
  ]
}
```

## Implementation

See `impl.py` in this folder. It exposes a single function `run(**kwargs)`
matching the input schema above.
