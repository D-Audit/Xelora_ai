---
name: run_macro
category: advanced
description: "Runs a VBA macro that already exists in the workbook, by name (e.g. 'Report_Macros.BuildSummary' or just 'BuildSummary'), with optional positional arguments. Looks the name up first and returns the list of real macros if it is wrong. If the macro's module uses risky calls (running programs, deleting files, network) it is NOT run until the user has confirmed: ask with ask_user, then call again with confirmed_by_user true. A macro that runs without error is not proof it did the right thing - read the result cells afterwards. Cannot write new VBA (use create_vba_macro)."
source: migrated from skills/excel_extended.py, extended with lookup and confirmation
---

# run_macro

Runs a VBA macro that already exists in the workbook, by name, with optional positional arguments. Looks the name up first, and asks for the user's confirmation before running a macro whose module uses risky calls. Cannot write new VBA - use create_vba_macro.

## Input schema

```json
{
  "type": "object",
  "properties": {
    "macro_name": {
      "type": "string",
      "description": "Macro to run: 'MacroName' or 'ModuleName.MacroName'."
    },
    "args": {
      "type": "array",
      "items": {
        "type": "string"
      },
      "description": "Optional positional arguments, passed in order."
    },
    "confirmed_by_user": {
      "type": "boolean",
      "description": "Set true ONLY after the user has said, in this conversation, that this macro may run (needed when the result was status needs_confirmation). Never set it on your own."
    }
  },
  "required": [
    "macro_name"
  ]
}
```

## Implementation

See `impl.py` in this folder. It exposes a single function `run(**kwargs)`
matching the input schema above.
