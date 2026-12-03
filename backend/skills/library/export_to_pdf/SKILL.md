---
name: export_to_pdf
category: advanced
description: "Saves one sheet as a PDF at output_path (a full file path ending in .pdf). Set up print area and orientation first if the layout matters."
source: migrated from skills/excel_advanced.py
---

# export_to_pdf

Saves one sheet as a PDF at output_path (a full file path ending in .pdf). Set up print area and orientation first if the layout matters.

## Input schema

```json
{
  "type": "object",
  "properties": {
    "sheet_name": {
      "type": "string"
    },
    "output_path": {
      "type": "string"
    }
  },
  "required": [
    "sheet_name",
    "output_path"
  ]
}
```

## Implementation

See `impl.py` in this folder. It exposes a single function `run(**kwargs)`
matching the input schema above.
