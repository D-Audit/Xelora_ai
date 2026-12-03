---
name: find_replace
category: data
description: "Replaces every occurrence of find_text with replace_text, inside cell_range or the whole used area of the sheet if omitted. Matches parts of cells too (e.g. 'Kigali ' inside longer text). Use for consistent spelling fixes; not for formulas."
source: migrated from skills/excel_data.py
---

# find_replace

Replaces every occurrence of find_text with replace_text, inside cell_range or the whole used area of the sheet if omitted. Matches parts of cells too (e.g. 'Kigali ' inside longer text). Use for consistent spelling fixes; not for formulas.

## Input schema

```json
{
  "type": "object",
  "properties": {
    "sheet_name": {
      "type": "string"
    },
    "find_text": {
      "type": "string"
    },
    "replace_text": {
      "type": "string"
    },
    "cell_range": {
      "type": "string"
    }
  },
  "required": [
    "sheet_name",
    "find_text",
    "replace_text"
  ]
}
```

## Implementation

See `impl.py` in this folder. It exposes a single function `run(**kwargs)`
matching the input schema above.
