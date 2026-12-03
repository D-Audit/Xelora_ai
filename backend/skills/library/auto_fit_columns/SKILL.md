---
name: auto_fit_columns
category: format
description: "Widens or narrows the columns in a range to fit their content so nothing shows as ### or is cut off. Use after writing or formatting data."
source: migrated from skills/excel_format.py
---

# auto_fit_columns

Widens or narrows the columns in a range to fit their content so nothing shows as ### or is cut off. Use after writing or formatting data.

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
