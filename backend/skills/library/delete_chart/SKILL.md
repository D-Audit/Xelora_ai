---
name: delete_chart
category: dashboard
description: "Deletes one chart from a sheet by its chart name (see inspect_workbook for names). Use to replace a wrong chart; to change type, title or data prefer modify_chart."
source: new (gap closure)
---

# delete_chart

Deletes one chart from a sheet by its chart name (see inspect_workbook for names). Use to replace a wrong chart; to change type, title or data prefer modify_chart.

## Input schema

```json
{
  "type": "object",
  "properties": {
    "sheet_name": {
      "type": "string"
    },
    "chart_name": {
      "type": "string"
    }
  },
  "required": [
    "sheet_name",
    "chart_name"
  ]
}
```

## Implementation

See `impl.py` in this folder. It exposes a single function `run(**kwargs)`
matching the input schema above.
