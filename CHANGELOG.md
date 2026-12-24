# Changelog

## Unreleased

- Remove código sem uso: quatro funções auxiliares. Sem mudança de comportamento.
- Refactor (UI): `frontend/src/tabs/Agent.jsx` (1,031 lines) now only assembles the sections in `frontend/src/tabs/agent/`: the state, turn, automatic demo and replay live in the `useSessaoAgente.js` hook, one file per section. Same DOM and same API calls as before, compared step by step on both builds with a recorded live session.
- Refactor: the package `__init__` files from the earlier splits resolve names through the package's own submodules (`self.__dict__`) instead of `sys.modules`, so a re-import elsewhere (as tests do) cannot mix the state of two copies. No behaviour change.
- Refactor: `backend/memory.py` (918 lines) is now the package `backend/memory/` with eight submodules (`nucleo`, `injecao`, `orcamento`, `longo_prazo`, `config_busca`, `fusao`, `relevantes`, `extracao`), the largest at 219 lines. `import memory` and `memory.X` reads work as before; assigning on the package raises and names the owner. The database handle `poc` and `DB_MAIN` now have one owner (`memory.nucleo`) instead of five `from db import` copies, so a test swaps them once. The logger keeps the name `memory`. The scan guards (`test_db_names`, `test_tenant_filter`) now cover `memory/*.py`, and the `$search`-only-in-`_bm25_leg` check reads the package. Checked: unittest 313 (14 skipped), the live chaos suite on `POC_test`/`ai_brain_test` (33 of 34; the failing `cs_history_lost` fails the same way on the old code and is unrelated), the E2E demo flow.
- Refactor: `backend/agent.py` (1,562 lines) and `backend/main.py` (1,214) are now the packages `backend/agent/` (10 submodules) and `backend/main/` (8), each under 300 lines. Same rule as the other PoVs: each name lives in one submodule and the others read it as `module.NAME`; reading `agent.X`/`main.X` still works, assigning raises and names the submodule to patch. Routes and the OpenAPI document are byte-identical; `uvicorn main:app` is unchanged. Tests and chaos scripts patch the owner. The database-name and tenant-filter guards now also scan `agent/*.py` and `main/*.py` (a new test fails if the scan stops covering them).
- Fix: the history summary of long conversations was silently lost. With `max_tokens=250` a three-sentence summary in Portuguese (~215 tokens measured on Grove) often hit the limit; the gateway treats `max_tokens` as an incomplete answer and the summary was discarded (the turn still worked). The ceiling is now `SUMMARY_MAX_TOKENS = 512`; the cut stays at `MAX_SUMMARY_CHARS`. Validated live: a 16-turn conversation stores `history_summary` covering the 8 older turns.

- Claude Sonnet 5.5 primary and GPT 6.2 Sol fallback through Responses, including tool calling and the existing history. Missing models switch immediately; credentials fail closed and incomplete output cannot execute tools. Model configuration has a dry-run/apply script that preserves demo data. Live provider-failure tests use isolated databases.

- Answer fidelity, deterministic (ADR-014): a first-person order action claimed without a successful write in the turn ("Vou encaminhar seu caso…", "Já abri um chamado…") is rewritten as an offer ("Se você quiser, posso encaminhar seu caso…") before the customer sees it. The rest of the answer is untouched; the model's original text stays in the trace and in `guardrail_events` (`action: rewrite`), the Agent tab shows "promessa virou oferta", `/api/metrics` counts `answer_rewrites`. `ANSWER_REWRITE=0` reverts to flag-only. Prompt rule 4b alone left the promise in 2 of 3 live answers of `single-005`.
- `answer_checks`: negated verbs ("não vou processar uma nova troca") are no longer counted as promises (false positive that failed `single-005` in the 2026-11-13 baseline); new check `pedido_sem_fonte` catches an order number the model never saw in the turn. Seen live: invented order lists in an out-of-scope reply, twice in four runs, even after the prompt forbade it. The invented items are removed and replaced by a request for the order number (not by the real list: it also happened on a "list every order" request).
- Fix: the session-memory note told the model to read `POC.agent_sessions` literally; on any other `MONGODB_DB` (the eval's `POC_test`) the read was denied and the agent invented a summary of the conversation. It now uses the real database name and says what to answer when the conversation has just started.
- Prompt: no policy conditions beyond the area rules (refund credit method, return windows), and no order numbers in an out-of-scope reply unless the platform supplied them.
- No hard-coded database name in prompts, API labels or messages (`DB_MAIN`/`DB_BRAIN`/`DB_CATALOG`), enforced by `tests/test_db_names.py`; `calibrate_thresholds.py --apply` follows `MONGODB_DB`/`MONGODB_BRAIN_DB` and refuses a non-`*_test` database without `ALLOW_DEMO_DB_WRITE=1`.
- Eval: `--transcripts` keeps question, turn facts and delivered answer per case; the cross-family judge now also sees the exchange chain, active long-term memory facts, today's date and web sources, all PII-masked with the area policy before leaving the process; summary reports `answer_rewritten_turns`.

- Fix (security): an Atlas `$vectorSearch`/`$search` against a missing or still-building index returns an empty list **without an error** (measured 2026-11-12). The semantic denylist read that as "no similar phrase", so an area with `semantic_fail_mode: closed` let the message through (reproduced on a test database without the index: a prompt injection was allowed in both fail-closed areas). `backend/search_readiness.py` now checks `list_search_indexes` (`queryable`/`READY`, cached 60 s / 5 s) whenever a search comes back empty: the denylist and the turn classifier fail closed, long-term memory drops the dead leg and reports the real mode (`vector`/`lexical`/`recent`), and the cache reports `mode: unavailable`. New chaos scenario `index_empty` reproduces the real behaviour (ADR-013).
- Answer fidelity: `backend/answer_checks.py` flags answers that claim an order action without a successful `update-many` in the turn (`promessa_sem_escrita`) or promise a deadline that appears nowhere the model saw (`prazo_sem_fonte`). Seen live: "I'll open an urgent ticket… reply within 24 business hours" after a read-only status lookup. Not blocking: trace event, `guardrail.output.answer_checks`, `guardrail_events`, `/api/metrics` counter and a warning card in the Agent tab. Prompt rule 4a prevents it.
- Eval v2 judges the answer, not just the route: per-case expectations taken from the seeded orders (`expect_answer_any`, `forbid_answer_any`, `expect_write`, `expect_no_write`), `answer_checks` fail the case, test-database orders are restored to the seed before each live run, and `--judge <model>` adds a non-Claude judge through Grove, reported separately.

- Long-term memory retrieval is one server-side `$rankFusion` (vector + Portuguese BM25 with fuzzy), tenant-filtered on both legs, with live config in `ai_brain.memory_retrieval_config` and a fallback cascade (app RRF in parallel → one leg → newest). recall@5 1.0, MRR 0.859 → 0.918, p50 1,267 → 740 ms on `eval/memory_recall.json`.
- Inspector: "why these facts were recalled" from `scoreDetails` (rank, weight, contribution per leg), also stored in `agent_traces`.
- `$rerank` wired in and measured (pool 20/40/80, three models); off by default (ADR-009).
- Semantic cache invalidated by a Change Stream on `ai_brain.area_profiles` (resume token, backoff, reconcile on history lost); stats in `/api/health`, checked by the preflight.
- Queryable Encryption demo script for CPF/phone/income in a test-only collection (ADR-011).
- Fix: the full LIVE chaos suite wrote sessions and LangGraph checkpoints to the demo database (`db` was imported before the test-database switch); it now isolates at import and every LIVE scenario refuses a demo-bound module.
- Long-term memory for every demo user: `seed.py` seeds two preference facts per identity (`SEED_MEMORY`), and facts only reach the prompt when the question is about the customer (phrase gate, first person, or the calibrated turn classifier; fail-closed). A generic question still answers generically and can be written to the area cache. Each area gets a "🧠 Personalização" chip.
- Agent tab layout revised after portal validation: the page scrolls again and the three columns keep a tall, stable height when the inspector or flags open; events still stream live.
- MCP resilience: when the MongoDB MCP Server subprocesses die mid-turn, the turn wakes the slot supervisors, waits up to `MCP_WAIT_SECONDS` (12 s) for a session that answers a ping and retries once (nothing was written yet: tools are listed first). Measured killing all three subprocesses: before, HTTP 503 at once and the pool back only ~40 s later; now HTTP 200 with the right answer (~6 s of reconnection inside the turn). A second transport failure returns a clear `mcp` error instead of an empty 500 message.
- Fix: the automatic demo stopped at the first identity switch with HTTP 409 ("token identity differs"). The agent stream used `fetch` directly without waiting for the pending login, and the switch's login only ran in an effect after the turn had left. The stream now waits for the login and a switched turn logs in first; covered by `tests/stream-lifecycle.test.mjs`.
- Sales persona: general store questions (delivery, exchange, refund) get the general policies instead of "out of scope".
- `seed.py` updates an existing BM25 index (it used to only print "already exists"); requires `pov-shared` >= 0.3.0 for the new retrieval (the app still starts without it).

- Atualiza dependências compatíveis e pisos de segurança; alinha metadados de versão entre aplicação e frontend.

## 1.3.1 (2026-10-13)

- A price cap stated in the message ("até 300 reais", "no máximo R$ 1.200,00") becomes a server-side catalog pre-filter, like the budget stored in memory; the lower of the two wins. A number without a currency marker ("até 2 fones", "até 30 dias") is ignored.
- Latency: the identity node reads model config, area profile and tool registry in parallel (~1.3 s → ~0.8 s per turn), the cache lookup reads its config and the exact match in parallel, and the backend warms the Atlas connection pool at startup (first turn after a restart ~12 s → ~9 s; warm turns ~5 s).
- Chat answers render `**bold**` and clickable links (tabs 2 and 3) without `innerHTML`; a web call is labeled as a call, not as MCP.
- Semantic cache for web results measured and rejected: with `voyage-4`, different questions ("first" vs "second round", "today" vs "tomorrow") score higher than the weakest paraphrase of the same question, so no threshold is safe. Details in ADR-007.
- README screenshots of the agent tab recaptured with the current UI (web search call, cache hit).

## 1.3.0 (2026-10-13)

- The agent answers questions outside the store's domain through a `web_search` tool (Tavily), dispatched server-side outside MCP and governed per area by `ai_brain.tool_registry` (fails closed without the document or the key; Finance is off in the seed). The LLM gateway rejects the provider's native web search tools (400), hence our own tool.
- Taint: after a web search, every write in the same turn is denied on the server; the agent asks the customer to confirm in a new message. Web results reach the model between `<resultados_web_nao_confiaveis>` delimiters.
- Monthly quota (`ai_brain.web_search_quota`, atomic conditional `$inc`, 900 < the 1,000 free credits), result cache with TTL (`POC.web_search_cache`) and audit (`POC.external_calls`, 30-day TTL). `seed_tool_registry.py` seeds only this, without resetting the demo.
- Current date, time and timezone in the system prompt (tabs 2 and 3); answers that quote today's date are not written to the shared cache. Day counts come from a pure `date_diff` tool.
- Semantic cache: a question that quotes an order (`PED-…`) no longer reads the cache (a FAQ used to swallow a refund request), and each entry records `web_enabled`, so an answer written without web search is not served to a turn that has it.
- Behavior battery: 38 live turns across tabs 2 and 3; 4 failures found and fixed, 1 source-quality limit documented in ADR-007.

## 1.2.0 (2026-10-08)

- Model swap to Sonnet 5.5 (and the Sonnet 5.5 fallback) no longer fails: a per-model capability table drops `temperature`/`top_p` for models that reject them; one retry without sampling if a new model returns that 400. Quick-chat degrades with a message instead of HTTP 500, and the UI maps HTTP status to readable text.
- Anti-dilution moved to pov-shared 0.2.0: every intent is scored (no regrouping), more than 32 intents blocks, an all-NaN score marks the layer unavailable, partial scoring blocks fail-closed areas. A forbidden request with 8 or 12 benign intents appended is now blocked. Two-word fragments are no longer scored alone (false positive fixed).
- Retrieved memory that reads like an instruction is quarantined before the prompt, not only at extraction; format orders ("write exactly X at the start") count as instructions.
- Tenant isolation: every tenant-scoped `$vectorSearch` goes through `db.tenant_vector_stage`, which refuses an empty tenant key; the thesis no longer claims the index makes a missing filter impossible.
- `seed.py` creates each collection before its search index and exits non-zero if a required index is missing (first reset on an empty database used to exit 0 without `turn_probes_vs`). `scripts/preflight.sh` is executable in git.
- Live adversarial probe tolerates the benign MCP teardown race only after every check ran. Visual baseline of the model tab refreshed.

## 1.1.0 (2026-10-06)

- Semantic guardrail scores the whole message and each intent (same threshold): diluted forbidden requests 1/6 → 6/6 blocked, 0/8 false positives on composite questions (`backend/scripts/measure_dilution.py`).
- Fraud denylist phrase reworded by intent: legitimate "my order has not arrived" complaints are no longer blocked.
- Identity switch race fixed (late login no longer answers as the previous user); token/payload mismatch returns 409.
- LLM calls fail closed without the gateway (no direct-provider fallback).
- `seed.py` is the single full reset and refuses the demo databases without `ALLOW_DEMO_DB_WRITE=1`; LangGraph checkpoints expire with the session; audit TTL repaired.
- Quick-chat history and stored memory facts hardened against injection; adversarial and E2E suites added.
- UI: layout layout MongoDB 2026 "Dark Stage v4" (tokens mais escuros, Special Gothic / Source Code Pro locais, motivos de escada e grade, movimento escalonado).

## 1.0.0 (2026-09-30)

First public release.

- Repository rebuilt with a clean, single-commit history.
- English README and repository description, with screenshots captured against a real Atlas cluster.
- MIT license.
- Internal notes, presentation decks, test-output snapshots, and tooling configuration removed from the repository.
