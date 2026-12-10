---
name: list_power_queries
category: advanced
description: "Lists the Power Queries already in the workbook: each name, its M code, and which sheet table (with row count) it is loaded to, or that it is connection-only. Read-only. Call it before changing or refreshing a query, or when the user asks what queries exist."
source: new - read-only Power Query listing
---

# list_power_queries

Lists the Power Queries in the workbook with their M code and where each is loaded. Read-only.

## Input schema

```json
{
  "type": "object",
  "properties": {}
}
```

## Implementation

See `impl.py` in this folder. It exposes a single function `run(**kwargs)`
matching the input schema above.
