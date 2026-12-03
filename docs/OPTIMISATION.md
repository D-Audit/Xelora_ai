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
