---
name: insert_row
category: structure
description: "Inserts `count` blank rows above row_number, shifting existing rows down. Formulas referring to moved cells adjust automatically."
source: migrated from skills/excel_structure.py
---

# insert_row

Inserts `count` blank rows above row_number, shifting existing rows down. Formulas referring to moved cells adjust automatically.

## Input schema

```json
{
  "type": "object",
  "properties": {
    "sheet_name": {
      "type": "string"
    },
    "row_number": {
      "type": "integer"
    },
    "count": {
      "type": "integer",
      "default": 1
    }
  },
  "required": [
    "sheet_name",
    "row_number"
  ]
}
```

## Implementation

See `impl.py` in this folder. It exposes a single function `run(**kwargs)`
matching the input schema above.
