---
name: create_sheet
category: structure
description: "Adds one new, empty worksheet with the given name. Safe to repeat: if the sheet already exists it is reused, not duplicated. For several sheets at once use create_sheets."
source: migrated from skills/excel_structure.py
---

# create_sheet

Adds one new, empty worksheet with the given name. Safe to repeat: if the sheet already exists it is reused, not duplicated. For several sheets at once use create_sheets.

## Input schema

```json
{
  "type": "object",
  "properties": {
    "sheet_name": {
      "type": "string"
    }
  },
  "required": [
    "sheet_name"
  ]
}
```

## Implementation

See `impl.py` in this folder. It exposes a single function `run(**kwargs)`
matching the input schema above.
