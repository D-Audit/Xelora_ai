---
name: refresh_power_query
category: advanced
description: "Refreshes the sheet tables loaded from Power Queries - one query by name, or all of them - waiting for each to finish, and reports the row counts before and after. A connection-only query has no table to refresh. Use it when the user asks to update, reload or refresh query data."
source: new - Power Query refresh with read-back
---

# refresh_power_query

Refreshes the tables loaded from Power Queries and reports row counts before and after.

## Input schema

```json
{
  "type": "object",
  "properties": {
    "query_name": {
      "type": "string",
      "description": "Name of one query to refresh. Leave out to refresh every query-loaded table in the workbook."
    }
  }
}
```

## Implementation

See `impl.py` in this folder. It exposes a single function `run(**kwargs)`
matching the input schema above.
