---
name: protect_sheet
category: advanced
description: "Locks a sheet against edits, optionally with a password. Do this last: protected sheets reject further changes until unprotected."
source: migrated from skills/excel_advanced.py
---

# protect_sheet

Locks a sheet against edits, optionally with a password. Do this last: protected sheets reject further changes until unprotected.

## Input schema

```json
{
  "type": "object",
  "properties": {
    "sheet_name": {
      "type": "string"
    },
    "password": {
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
