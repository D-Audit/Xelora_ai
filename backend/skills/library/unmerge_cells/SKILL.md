---
name: unmerge_cells
category: structure
description: "Unmerges any merged cells in a range; the value stays in the top-left cell. Do this before sorting, filtering or writing into merged areas."
source: new (gap closure)
---

# unmerge_cells

Unmerges any merged cells in a range; the value stays in the top-left cell. Do this before sorting, filtering or writing into merged areas.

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
