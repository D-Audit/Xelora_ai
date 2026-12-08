"""Notes the agent chooses to keep about a user: preferences, facts about their
PC and files, and lessons from mistakes.

Task history and chat memory record *what happened*. Notes record *what was
learned*: "prefers headers in dark blue", "their invoices live in D:\\Billing",
"a request to tidy a folder should list it and ask before moving". The model
decides what is worth keeping (the ``remember`` tool); this module only stores,
finds and forgets them. Notes are shown to the model as context, never as
instructions, and the user can see and delete every one (see main.py).
"""
from __future__ import annotations

import time
from uuid import uuid4

from memory._store import keywords, read_records, update_records

KIND = "notes"
NOTE_KINDS = ("preference", "environment", "lesson")
MAX_NOTE_CHARS = 300
MAX_NOTES = 100


def _normal(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def add_note(user_id, text: str, kind: str = "lesson") -> dict:
    """Keep one note. A near-identical note is refreshed instead of duplicated."""
    clean = " ".join(str(text or "").split())[:MAX_NOTE_CHARS]
    if len(clean) < 8:
        return {"stored": False, "reason": "The note is too short to be useful."}
    kind = kind if kind in NOTE_KINDS else "lesson"
    now = time.time()

    def mutate(notes):
        wanted = _normal(clean)
        for note in notes:
            if _normal(note.get("text")) == wanted:
                note.update({"updated_at": now, "kind": kind, "uses": int(note.get("uses") or 0) + 1})
                return {"stored": True, "id": note["id"], "duplicate": True}
        entry = {"id": f"note_{uuid4().hex[:12]}", "text": clean, "kind": kind,
                 "created_at": now, "updated_at": now, "uses": 0}
        notes.append(entry)
        if len(notes) > MAX_NOTES:
            # Drop the least recently refreshed, so the list stays small and current.
            notes.sort(key=lambda item: item.get("updated_at") or 0)
            del notes[: len(notes) - MAX_NOTES]
        return {"stored": True, "id": entry["id"], "duplicate": False}

    return update_records(KIND, user_id, mutate)


def list_notes(user_id) -> list[dict]:
    return sorted(read_records(KIND, user_id), key=lambda note: note.get("updated_at") or 0, reverse=True)


def delete_note(user_id, note_id: str) -> bool:
    def mutate(notes):
        before = len(notes)
        notes[:] = [note for note in notes if note.get("id") != note_id]
        return len(notes) != before
    return bool(update_records(KIND, user_id, mutate))


def relevant_notes(user_id, instruction: str, limit: int = 6) -> list[dict]:
    """The notes most useful for a new request.

    Preferences and facts about the user's PC apply broadly, so the newest of
    those are always in; lessons come in when they share words with the request.
    """
    notes = list_notes(user_id)
    if not notes or limit <= 0:
        return []
    words = keywords(instruction)
    chosen: list[dict] = []
    lessons = []
    for note in notes:
        if note.get("kind") in ("preference", "environment"):
            chosen.append(note)
        else:
            lessons.append((len(words & keywords(note.get("text"))), note.get("updated_at") or 0, note))
    lessons.sort(key=lambda item: (item[0], item[1]), reverse=True)
    broad = chosen[: max(1, limit // 2)]
    matched = [note for score, _, note in lessons if score][: limit - len(broad)]
    return (broad + matched)[:limit]
