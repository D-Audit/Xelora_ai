---
name: read_range
category: read
description: "Returns the cell values of one range as rows (errors shown as text) so you can see real data before deciding. Use it to check headers, sample rows or results; read a bounded range (e.g. A1:H50), not whole columns. Read-only."
source: migrated from skills/excel_read.py
---

# read_range

Returns the cell values of one range as rows (errors shown as text) so you can see real data before deciding. Use it to check headers, sample rows or results; read a bounded range (e.g. A1:H50), not whole columns. Read-only.

## Input schema

```json
{
  "type": "object",
  "properties": {
    "sheet_name": {
      "type": "string"
    },
    "cell_range": {
      "type": "string"
    }
  },
  "required": [
    "sheet_name",
    "cell_range"
  ]
}
```

## Implementation

See `impl.py` in this folder. It exposes a single function `run(**kwargs)`
matching the input schema above.
