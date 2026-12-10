---
name: create_vba_macro
category: vba
description: "Writes a real VBA macro into the workbook's VBA project, after checking it: the code must compile (balanced Sub/If/For/With blocks) and may not run programs, delete files or reach the network, or it is refused with the reason. Creates a standard module named module_name (replacing only a module Xelora made earlier, never one the user wrote), or - with event_target 'ThisWorkbook' or a sheet name - puts event handlers such as Workbook_Open or Worksheet_Change in that object's own code module. Reads the code back from the workbook as proof. Requires check_vba_access to return trusted: true first; the workbook must be saved as .xlsm/.xlsb (save_as_macro_enabled) or the macro is silently stripped on the next save."
source: migrated from skills/excel_vba.py, extended with source checks and read-back
---

# create_vba_macro

Writes a real VBA macro into the workbook's VBA project, after checking it. The code must compile and may not run programs, delete files or reach the network. Reads the code back from the workbook as proof. Requires check_vba_access to return trusted: true first, and the workbook must be saved as .xlsm/.xlsb (save_as_macro_enabled).

## Input schema

```json
{
  "type": "object",
  "properties": {
    "module_name": {
      "type": "string",
      "description": "Name for the new standard module: letters, digits and underscores, starting with a letter, at most 31 characters, e.g. 'Report_Macros'. Pick a distinct name; an existing module that Xelora did not create is never overwritten. Ignored when event_target is given."
    },
    "vba_code": {
      "type": "string",
      "description": "Full VBA source with at least one Sub or Function, e.g. 'Sub MyMacro()\\n ... \\nEnd Sub'. Do not use Shell, Kill, SendKeys, web requests or Declare."
    },
    "event_target": {
      "type": "string",
      "description": "Optional. 'ThisWorkbook' or a sheet name: put the code (event handlers such as Workbook_Open, Worksheet_Change, Worksheet_SelectionChange) in that object's own code module instead of a new standard module. A handler with the same name there is replaced."
    }
  },
  "required": [
    "module_name",
    "vba_code"
  ]
}
```

## Implementation

See `impl.py` in this folder. It exposes a single function `run(**kwargs)`
matching the input schema above.
