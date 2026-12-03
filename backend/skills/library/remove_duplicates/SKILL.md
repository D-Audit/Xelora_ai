---
name: remove_duplicates
category: data
description: "Removes rows that are exact duplicates across every column of the range, keeping the first occurrence, and reports how many were removed. Values are written back, so use it on raw data (formulas in the range become values). Values must match exactly: trim spaces and fix case first if needed."
source: migrated from skills/excel_data.py
---

# remove_duplicates

Removes rows that are exact duplicates across every column of the range, keeping the first occurrence, and reports how many were removed. Values are written back, so use it on raw data (formulas in the range become values). Values must match exactly: trim spaces and fix case first if needed.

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
