---
name: polish_layout
category: dashboard
description: "Repairs visible layout defects: widens columns showing ######## or clipped labels, moves charts that cover cells or other objects, and keeps '$' chart axes in dollars. Runs automatically before a task finishes."
source: presentation-quality layout guard
---

# polish_layout

Columns are only widened, and a chart is moved only when it collides with
cells or another floating object.

## Input schema

```json
{
  "type": "object",
  "properties": {
    "sheet_names": {
      "type": "array",
      "items": {"type": "string"},
      "description": "Worksheets to polish. Omit for every visible, unprotected sheet."
    }
  }
}
```

## Implementation

See `impl.py` in this folder. It exposes a single function `run(**kwargs)`.
