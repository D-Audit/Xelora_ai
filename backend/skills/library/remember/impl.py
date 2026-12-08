"""skills/library/remember/impl.py - keep a note about this user for later."""

from knowledge.rag import current_user_id
from memory.notes import add_note


def run(note: str, kind: str = "lesson"):
    user_id = current_user_id()
    if not user_id:
        return {"status": "no_user_context", "verified": False,
                "verification_note": "No user is signed in for this task, so there is nowhere to keep a note."}
    result = add_note(user_id, note, kind)
    if not result.get("stored"):
        return {"status": "not_stored", "verified": False, "error": result.get("reason") or "The note was not stored."}
    return {"status": "remembered", "verified": True, "note_id": result["id"],
            "already_known": bool(result.get("duplicate")),
            "verification_note": "Saved. It will be shown to the agent in this user's future conversations."}
