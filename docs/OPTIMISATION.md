# Agent optimisation: cost, speed, reliability and key safety

How Xelora keeps its API-powered agent cheap, fast, reliable and safe, and the
settings that control it. All settings live in `backend/.env` (see
`backend/.env.example`).

## 1. Cost

| Measure | Where | Setting |
|---|---|---|
| Prompt caching: the tool catalogue and fixed instructions come first and never change between turns, so OpenAI bills them at the cached rate | `agent/openai_responses.py` `base_payload` | `OPENAI_PROMPT_CACHE_KEY` |
| Context trimming: tool results older than the last 8 are shortened (stable, so caching still hits) | `compact_old_tool_outputs` | `OPENAI_KEEP_RECENT_TOOL_OUTPUTS`, `OPENAI_OLD_TOOL_OUTPUT_CHARS` |
| Oversized single tool results are cut with a note | `function_call_output` | `OPENAI_MAX_TOOL_OUTPUT_CHARS` |
| Lighter setup for simple one-step requests (low reasoning effort, optional cheaper model); escalates to the full setup after the first failed step | `providers.openai_setup_for`, `core._is_simple_request` | `OPENAI_SIMPLE_TASK_MODEL`, `OPENAI_SIMPLE_TASK_REASONING_EFFORT` |
| Quick chat runs on low reasoning effort | `quick_chat.py` | `QUICK_CHAT_OPENAI_REASONING_EFFORT` |
| Response caching: repeated stand-alone questions (30 min), web searches and fetched pages (10 min) | `quick_chat.quick_answer`, `tools/web.py` | – |

## 2. Speed

- Independent read-only calls in one turn (web searches, page fetches, file reads) run in parallel. Excel actions always stay serial. (`core._prefetch_parallel_calls`)
- Live progress: the agent narrates each step, the desktop pushes progress every second, and quick chat streams its answer.
- Loop limits: `MAX_STEPS_PER_TASK`; a stop after several turns without a new step; and an identical call that has failed twice is refused, so the model has to change approach (`MAX_IDENTICAL_FAILURES`).

## 3. Accuracy and reliability

- The system prompt (`agent/prompts.py`) sets out when to act and when to ask, how to narrate while working, and the exact shape of the final hand-over.
- Tool descriptions say what each tool does, when to use it and what it will not do (`skills/library/*/SKILL.md`).
- Retries: rate limits, 5xx errors and dropped connections are retried on the same model with exponential backoff (honouring `Retry-After`), then the next model, then the next provider. Exhausted quota and spending caps are not retried. (`OPENAI_TRANSIENT_RETRIES`)

## 4. API keys and spending

- Keys live only in `backend/.env` (git-ignored) or the host's secret settings (Render dashboard). None are in the code.
- Xelora Desktop never receives a key. Its model calls go through the server relay (`/agent-link/llm/...`), authenticated by the user's revocable device token, and only while one of their tasks is running.
- Hard caps, enforced in code (`agent/usage.py`):
  - per task: `TASK_TOKEN_BUDGET`. The task stops cleanly and tells the user.
  - per user per day: `USER_DAILY_TOKEN_BUDGET`; per minute: `RELAY_MAX_CALLS_PER_MINUTE`.
  - all users per day: `GLOBAL_DAILY_TOKEN_BUDGET`.
  - an alert at `BUDGET_ALERT_FRACTION` of a daily cap, logged and emailed to `BUDGET_ALERT_EMAIL`.
- **Do this in the provider dashboards as well. Only the account owner can, and it is the last line of defence:**
  - OpenAI: Settings → Limits → set a monthly budget and email alerts; Settings → API keys → give the key only the Responses permission it needs (restricted key).
  - Repeat for any fallback provider whose key is configured (Anthropic, Gemini, OpenRouter).
  - Rotate a key at once if it is ever pasted somewhere public.

## 5. Judgment: the model decides, code only guards

Nothing in the code guesses what a request *means* from its wording. The model
reads the whole message and decides; code only enforces safety.

| Decision | Who makes it | Where |
|---|---|---|
| Answer in words, or hand to the desktop agent | The model, using a stronger setting than plain chat (`QUICK_CHAT_ROUTING_OPENAI_REASONING_EFFORT`, `QUICK_CHAT_ROUTING_GEMINI_MODEL`) | `quick_chat.py` |
| Does this need Excel? | The model, by calling a workbook tool. Excel starts on that first call, never at task start | `agent/core.py` `_workbook_on_demand` |
| Is it unclear? | The model asks one question (`ask_user`) | prompts |
| Destructive file actions, spending caps, time limits | Code (guardrails) | `tools/local_pc.py`, `agent/usage.py` |

A slow Excel start is shown honestly: after 60 s the live status says Excel is slow and to close any dialog box.

## 6. Learning from experience

- Every finished task is stored (task history, chat memory, learned skills) and similar past tasks are shown to the model next time, failures marked "do not repeat what went wrong".
- Notes (`memory/notes.py`): the model keeps preferences, facts about the user's PC and lessons with the `remember` tool. The newest preferences and PC facts, plus lessons that share words with the request, are shown at the start of each conversation, as context and never as instructions.
- The user can see and delete notes: `GET /memory/{user_id}/notes`, `DELETE /memory/{user_id}/notes/{note_id}`.
- `MEMORY_MAX_NOTES` caps the list; the least recently used notes drop first.

## 7. Evals: testing judgment without teaching to the test

`backend/evals/routing_cases.json` holds realistic requests and the decision a good agent makes. Run it by hand against the real model:

    cd backend
    python -m evals.run_routing_evals --min-pass 0.9

Every miss becomes a general improvement (a clearer principle, a better tool description), never a special case. `tests/test_eval_cases.py` fails if any eval request is copied into a prompt. Add a case whenever a real request goes wrong.
