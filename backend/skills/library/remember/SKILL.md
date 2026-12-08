---
name: remember
category: knowledge
description: "Saves one short note about this user that should carry over to future conversations: a preference (how they like things done), a fact about their PC, folders or workbooks, or a lesson from a mistake or a correction. Use it when you learn something that would make future work better, and the user is likely to need it again. Do not save secrets, passwords, one-off details of a single task, or anything the user did not want kept."
source: Xelora learning memory
---

# remember

Saves one short note (one sentence) about this user for future conversations.

## Input schema

```json
{
  "type": "object",
  "properties": {
    "note": {
      "type": "string",
      "description": "One clear sentence, written so it makes sense on its own later."
    },
    "kind": {
      "type": "string",
      "enum": ["preference", "environment", "lesson"],
      "description": "preference: how the user likes things done. environment: a fact about their PC, folders, files or workbooks. lesson: what went wrong or right, and what to do next time."
    }
  },
  "required": [
    "note"
  ]
}
```

## Implementation

See `impl.py` in this folder. It exposes a single function `run(**kwargs)`
matching the input schema above.
