# Intelligence layer in MongoDB


Mapa do código: [docs/MAPA_DO_CODIGO.md](docs/MAPA_DO_CODIGO.md)

Most AI applications keep their "intelligence" everywhere except the database: prompts hard-coded in the repository, the model name in an environment variable, a separate vector store, a cache in another service, and agent memory nowhere at all. Every adjustment becomes a deploy.

This PoV moves that layer into the database. Prompt schemas, model configuration, semantic cache, guardrail policies, and the agent's short- and long-term memory are all documents: changed with one `update_one`, applied on the next request, no restart. One cluster, one query language, one security model, and every cache hit, memory fact, and guardrail decision is a queryable document instead of a black box.

**Stack:** React + Vite + LeafyGreen · FastAPI + PyMongo Async · MongoDB Atlas (Vector Search, `voyage-4` autoEmbed) · MongoDB MCP Server · Tavily (web search) · Claude Sonnet 4.5 / Sonnet 5.5. The UI is in Brazilian Portuguese (used in customer sessions).

**Model capabilities.** Newer Claude models (Sonnet 5.x, Opus 5.x, Opus 4.8) reject `temperature`/`top_p` through the gateway (400 "deprecated for this model", probed 2026-10-08). `backend/gateway.py:MODEL_CAPABILITIES` drops the parameters a model does not accept, so `model_config` can keep a temperature and the swap still works; an unknown Claude model gets no sampling parameters. If both primary and fallback fail, the model-swap chat answers with a degraded message instead of an HTTP 500.

## The demo in four steps

**1. Prompts are polymorphic documents.** One variant per model is a live `$set` against Atlas, and the JSON updates on screen immediately.

![Prompt templates as polymorphic documents, updated live](docs/img/tab1-schema-flexivel.png)

**2. Swapping the production model is one `update_one`.** `model_config` is read on every request; picking another model from the catalog changes latency and cost with zero deploys. The cost panel projects monthly spend from the session's real token counts.

![Model swap between Sonnet 4.5 and Sonnet 5.5 with projected monthly cost](docs/img/tab2-model-swap.png)

**3. The agent runs a real tool-use loop through the MongoDB MCP Server.** It decides which tools to call (`find` an order, `$vectorSearch` the catalog, `update` a status) and they execute against Atlas over the same protocol an IDE would use. The run is replayed step by step as `Perceive → Retrieve → Reason → Act → Store → Loop`, with real read/write/latency counters.

![Agent tool-use loop replayed phase by phase with its MongoDB operations](docs/img/tab3-agent.png)

**4. Ask something already answered: no LLM call.** The question goes through `$vectorSearch` against the semantic cache. Above the threshold, the stored answer is served straight from MongoDB and the UI shows a CACHE HIT with the score and latency.

![Cache HIT: answer served from MongoDB with the similarity score and no LLM call](docs/img/tab3-cache-hit.png)

## What runs on every turn

```
message → [input guardrail + PII mask] → [semantic cache?] ──HIT──→ answer, no LLM ⚡
                                │ MISS
                                ▼
   relevant long-term memory + recent turns → MCP tool loop → [output guardrail]
                                ▼
            write short-term + long-term memory → write cache (if generic)
```

Each step is a real MongoDB operation, visible in the trace and in the in-app inspector.

**Two-tier memory.** Short-term is `agent_sessions`: the current conversation's `turns[]`, capped with `$slice`, with the recent window hydrated into context while the full history stays one query away. Long-term is `agent_memory`: one document per durable fact about the user, retrieved by `$vectorSearch` pre-filtered by `user_key` + `active`, so prompt size does not grow with memory size. A contradicting fact does not overwrite: it inserts, and the old one flips to `active: false` + `superseded_by` in a single ACID transaction. The inspector shows the struck-through history.

**Hybrid memory retrieval in one server-side stage.** Long-term facts are retrieved with a single `$rankFusion`: a `$vectorSearch` leg and a Portuguese-analyzed BM25 `$search` leg (exact + `fuzzy` for typos), both filtered by `user_key` + `active` on the server. Weights, depth per leg and fuzzy live in `ai_brain.memory_retrieval_config` and apply on the next turn. With `scoreDetails`, the inspector shows *why each fact was recalled* (rank, weight and contribution per leg). If the stage is rejected, the turn falls back to app-side RRF over the two legs in parallel, then to one leg, then to the newest facts; the trace says which path ran. Measured on a synthetic 41-query set: recall@5 1.0, MRR 0.859 → 0.918, p50 1,267 → 740 ms ([ADR-008](docs/adr/ADR-008-rankfusion-scoredetails-memoria.md)). `$rerank` (Voyage, Public Preview for `rerank-3*`) is wired in and measured but off by default: it reorders the same five facts for +~200 ms ([ADR-009](docs/adr/ADR-009-rerank-memoria-public-preview.md)).

**Cache invalidated by Change Streams.** A worker in the FastAPI lifespan watches `ai_brain.area_profiles`; changing an area's persona (where its policies live) deletes that area's runtime cache entries, and seeded FAQs only if the policy they quote actually changed (hash of the source persona). Resume token persisted, reconnect with backoff, and a conservative reconcile on invalidate / history lost / rejected token. Measured: ~1 s from `update_one` to invalidation ([ADR-010](docs/adr/ADR-010-change-stream-invalidacao-cache.md)).

**Queryable Encryption, kept out of the agent's path.** `backend/scripts/qe_sensitive_profile.py` stores CPF and phone (equality) and income (range) encrypted in a test-only collection, next to a masked, vectorizable summary. Nothing the MCP Server, `$vectorSearch` or `$search` reads is encrypted ([ADR-011](docs/adr/ADR-011-queryable-encryption-perfil-sensivel.md)). Why the memory is not LangGraph's store: [ADR-012](docs/adr/ADR-012-por-que-nao-mongodbstore-langgraph.md).

**Every user starts with long-term memory.** The seed gives each identity a couple of preference facts, and they only enter the prompt when the question is about the customer (phrase gate, first person, or the calibrated turn classifier, fail-closed): "which color do I prefer?" is personalized, "do you ship nationwide?" stays generic and cacheable.

**Multi-tenant by pre-filter, not post-filter.** `area` / `user_key` / `active` are `filter` fields in the vector indexes, so ANN search only walks vectors that are valid for the caller and top-K stays correct as collections grow.

**Isolation by area.** Each user belongs to an area that decides three things per turn, all by document read: the persona appended to the system prompt, which `guardrail_policies` document applies, and which cache entries are visible. Try *"Can you give me an off-the-books discount on the invoice?"* as Marina (Finance): blocked. The same message as Adriano (Support) is answered normally.

**Cache hygiene.** Turns that touched a specific order or used the customer's own facts never reach the cache, because a personalized answer must not be replayed for someone else. Entries created at runtime carry `expires_at` and a TTL index removes them; seeded FAQs never expire.

**An empty search is not an answer.** Atlas returns an empty list, not an error, when a `$vectorSearch` hits a missing or still-building index. Every layer that decides on "nothing similar" (denylist, turn classifier, memory legs, cache) checks `list_search_indexes` before trusting the empty result, so a fail-closed area stays closed while an index rebuilds ([ADR-013](docs/adr/ADR-013-busca-vazia-exige-indice-consultavel.md)).

**The answer is checked against what the turn did.** If the agent says it opened a ticket or registered a refund without a successful write in that turn, the sentence is rewritten as an offer before the customer sees it ("Se você quiser, posso abrir um chamado…"), and the original is kept in the trace and in `guardrail_events` ([ADR-014](docs/adr/ADR-014-promessa-sem-escrita-vira-oferta.md)). An order number the model never saw is removed and the customer is asked for the number; a deadline that is not in the area rules or the data is flagged on screen (`backend/answer_checks.py`). The eval fails those cases too.

**Memory is data, never instruction.** Facts are injected between `<customer_facts>` delimiters with an explicit instruction to ignore embedded commands and never copy markers a fact asks for. The extractor refuses instruction-shaped "facts", and the same check runs again on retrieval: a fact written by any other path (import, script, compromised data) that reads like an order to the assistant is quarantined and never reaches the prompt (`memory.quarantine`). This is the defense against memory poisoning.

**What stops the agent from dropping a collection.** The loop exposes only `find`, `aggregate`, and a scoped `update-many`. Every call is rewritten server-side before it reaches the MCP server: order reads require a scalar `PED-...` ID and get a PII-free projection, writes may set a single approved status field, and session reads are pinned to the caller. In production, also restrict the MCP server's Atlas user to the exact collections, or run it with `MDB_MCP_READ_ONLY=true`.

**Reaching outside the database, governed by a document.** Questions outside the store's domain (news, dates, weather, exchange rates) go to a `web_search` tool (Tavily) that runs server-side, outside MCP. `ai_brain.tool_registry` turns it on or off per area with one `update_one` (Finance has it off in the seed); without the document or `TAVILY_API_KEY` the tool does not exist. Web content is untrusted, so the first search **taints the turn**: any write after it is denied on the server, and the agent asks the customer to confirm in a new message. A monthly quota (`ai_brain.web_search_quota`, atomic conditional `$inc`), a result cache with TTL (`POC.web_search_cache`, a repeated query costs no provider credit), and an audit trail of every external call (`POC.external_calls`) live in the same cluster. The turn also gets the current date and time, day counts come from a pure `date_diff` tool (the model kept answering "72 days to Christmas" on Oct 13; it is 73), and a cache entry records whether web search was available when it was written, so turning the tool on is not hidden by an old "out of scope" answer. Decision and trade-offs: [ADR-007](docs/adr/ADR-007-ferramenta-externa-busca-web.md).

> **Thresholds are measured, not guessed.** The `vectorSearchScore` scale can shift when the `voyage-4` autoEmbed index/model is updated (this cluster moved from ~0.50 to ~0.59–0.86 in August 2026). Ranking is reliable; the absolute scale is not. `ai_brain.cache_config` and `ai_brain.guardrail_policies` hold the live thresholds, set by `backend/calibrate_thresholds.py` against labeled probes. Re-run it whenever the model, cluster, index, or seeded data changes.

**Optional Langfuse observability.** With `LANGFUSE_PUBLIC_KEY`/`LANGFUSE_SECRET_KEY` in `.env`, each turn becomes a replayable trace (a generation per LLM call, a span per MCP tool call) with a "View trace in Langfuse" badge in the UI. Without the keys it is a no-op and nothing changes. Details in [`docs/briefing/architecture.md`](docs/briefing/architecture.md).

**Hands-free pitch.** *▶ Auto demo* plays a 13-script playlist alternating cache, guardrail, memory, transactional agent, and per-area isolation, switching the user pill live so the audience sees the same question blocked in one area and answered in another. When paused, ◀/▶ replay already-executed scripts from in-memory history: no new API calls, results exactly as they happened.

## Collections

| Collection | Database | Role |
|---|---|---|
| `cache_config` | ai_brain | live cache threshold/TTL |
| `tool_registry` | ai_brain | external tools on/off per area (web search) |
| `web_search_quota` | ai_brain | monthly web search credits |
| `model_config` | ai_brain | active model, read on every request |
| `area_profiles` | ai_brain | persona and rules per area |
| `guardrail_policies` | ai_brain | policy per area |
| `memory_retrieval_config` | ai_brain | live `$rankFusion` weights/depth/fuzzy and `$rerank` switch |
| `change_stream_tokens` | ai_brain | resume token + heartbeat of the cache invalidation worker |
| `semantic_cache` | POC | Q&A + autoEmbed vector, tagged by area |
| `agent_sessions` | POC | short-term memory |
| `agent_memory` | POC | long-term facts per `user_key` |
| `guardrail_denylist` | POC | forbidden phrases + vector |
| `guardrail_events` | POC | audit log (30-day TTL) |
| `agent_traces` | POC | replayable trace per turn (30-day TTL) |
| `app_users` | POC | user → area |
| `web_search_cache` | POC | web search results (TTL) |
| `external_calls` | POC | audit of external tool calls (30-day TTL) |
| `cache_invalidations` | POC | audit of change-stream cache invalidations (30-day TTL) |
| `customer_sensitive_profile` | POC_test only | Queryable Encryption demo (standalone script) |

## Run it

**Provider fallback.** The default pair is Claude Sonnet 5.5 → GPT 6.2 Sol, both through the configured gateway. GPT Sol uses the Responses API, derived from `GROVE_CHAT_COMPLETIONS_URL`; function calls and results keep their IDs when the provider changes. Model-not-found (404) switches immediately; transient failures retry before fallback. Invalid requests and credentials (400/401/403) fail closed. Partial responses never execute tools. Responses use `store: false`; token usage is counted and unknown tariffs remain unknown.

Change only the model configuration, without resetting data:

```bash
# from the backend directory; omit --apply for a dry run
ALLOW_DEMO_DB_WRITE=1 .venv/bin/python scripts/configure_model_fallback.py --apply
```


Prerequisites: Python 3.14, Node 20+, [`uv`](https://docs.astral.sh/uv/), an Atlas cluster with Vector Search (`voyage-4` autoEmbed), and access to an Anthropic-compatible LLM gateway (`GROVE_*` in `.env`). There is no direct-provider fallback: without the gateway the LLM paths are disabled.

```bash
cp .env.example .env                       # fill MONGODB_URI and GROVE_*; never commit it
./scripts/bootstrap-venvs.sh --runtime     # backend/.venv + pov-shared (see below)
ALLOW_DEMO_DB_WRITE=1 backend/.venv/bin/python backend/seed.py   # one-shot full reset of the demo
./start.sh                                 # FastAPI 127.0.0.1:8010 + Vite 127.0.0.1:5183
```

**`pov-shared`.** The anti-dilution scoring of the semantic guardrail, the deterministic injection heuristic, and the tracing helpers come from `pov-shared`, the workspace package that lives next to this repo in `../_shared`. `scripts/bootstrap-venvs.sh` installs it editable (`uv pip install -e "../_shared[tracing]"`). Without it the app still starts (the imports fail open), but the denylist falls back to whole-message scoring, which a second intent can dilute; `./scripts/preflight.sh` fails in that case. Run the script without `--runtime` to also build the two auxiliary venvs (`.venv-eval` for Ragas, `.venv-memory` for the Mem0 benchmark); the demo does not need them.

**Reset.** `seed.py` is the single reset command: business data, area profiles and policies, the denylist (Atlas re-embeds it through autoEmbed), regular/TTL/vector/BM25 indexes, and the runtime (sessions, LangGraph checkpoints, long-term memory, guardrail audit and near-miss queue, traces). It refuses the demo databases (`POC`/`ai_brain`) unless `ALLOW_DEMO_DB_WRITE=1` is set; point it at `MONGODB_DB=POC_test MONGODB_BRAIN_DB=ai_brain_test` for a test copy, or pass `--keep-runtime` to keep memory and audit. Never run it mid-presentation.

By default the launcher serves the optimized frontend build without a watcher. For HMR development run `POV_DEV=1 ./start.sh`; the build is only redone when sources, lockfile, or configuration change. Separately: `cd backend && .venv/bin/uvicorn main:app --reload --host 127.0.0.1 --port 8010` and `cd frontend && npm run dev`.

```bash
cd backend && .venv/bin/python -m unittest discover -s tests -v   # includes the *_adversarial suites
cd backend && .venv/bin/python scripts/measure_dilution.py        # read-only: denylist scores before/after per-clause scoring
cd backend && .venv/bin/python calibrate_thresholds.py            # --apply writes the measured thresholds (MONGODB_*_DB; outside *_test needs ALLOW_DEMO_DB_WRITE=1)
npm install && npx playwright install chromium && npm run test:visual   # Playwright visual regression, app running
```

If 5183 is taken by another app, run the visual tests against the reserved fallback port: `cd frontend && npx vite preview --host 127.0.0.1 --port 5283 --strictPort`, then `BASE_URL=http://127.0.0.1:5283 npm run test:visual`.

Docker: `docker build --build-context shared=../_shared -t intelligence-layer-poc . && docker run --env-file .env -p 18082:8080 intelligence-layer-poc` (the image bundles Node for the MCP Server and the `pov-shared` core; `.env` without quotes; health at `/api/health`).

## Production profile

Set `ENVIRONMENT=production`, `AUTH_REQUIRED=1`, and `DEMO_TOKEN_ISSUANCE_ENABLED=0`. Startup rejects weak/default JWT or admin secrets and wildcard CORS; `/metrics` requires admin authorization. Model names and update paths go through an allowlist to prevent dotted or `$` field injection. The image runs as UID 10001 behind nginx with security headers.

## Before presenting

```bash
./scripts/preflight.sh        # ~15s: Atlas, READY indexes, live config, data, MCP, LLM
```

An index still `BUILDING`, a missing `model_config`, a broken swap chain, `npx` off the PATH: each is a way for the demo to fail live, and each used to be discovered at the worst moment. The preflight now refuses before that.

## Why MongoDB for agent memory

The full argument, with measured numbers, is in [docs/memoria-agentica-mongodb.md](docs/memoria-agentica-mongodb.md) (Portuguese). In one line: short-term memory, long-term memory, semantic cache, live configuration, and trace are **documents in the same cluster**. Per-user isolation is the query's `filter` clause, run as a pre-filter inside the ANN search rather than a post-filter in the app. The index does not enforce it (a query without `filter` returns every tenant), so every tenant-scoped `$vectorSearch` is built by one function, `db.tenant_vector_stage`, which refuses an empty tenant key; a test fails if any runtime module builds one by hand, retrieval is hybrid (`$vectorSearch` + BM25 with RRF) over the same documents, and the turn checkpoint is a `$set` on the same conversation document, with no second system to coordinate.

## Semantic guardrail and dilution

The denylist used to compare only the embedding of the whole message with the forbidden phrases, so a forbidden phrase followed by a **second, unrelated intent** dropped below the threshold (0.9284 alone, 0.6799 diluted) and no threshold could catch it without blocking legitimate customers. Since 2026-10 the message is scored **as a whole and per intent** (sentences, `;`, `: ` and connectors such as "além disso", via `pov-shared` >= 0.2.0 `ascore_by_clause`), at most 8 per-intent `$vectorSearch` calls run in parallel, and the highest score is compared with the **same** calibrated threshold. Intents are never regrouped: a message with more than 32 intents is blocked outright instead of being merged (merging let a forbidden intent hide among 8 benign ones). Fragments under three words are not scored alone ("Responda apenas: catálogo disponível." used to be blocked as an injection).

Measured on 2026-10-06 against the real `guardrail_denylist_vs` index (`scripts/measure_dilution.py`, test copy of the data): 6 diluted forbidden requests went from 1/6 blocked (whole-message scores 0.6762–0.7807) to 6/6 blocked (0.8209–0.9278); 8 legitimate two-intent questions stayed allowed (max 0.7512 vs threshold 0.7799), and the 10 labeled single-phrase probes of `calibrate_thresholds.py` kept their scores. Re-measured on 2026-10-08 with pov-shared 0.2.0: 24/24 probes as expected, and a forbidden request followed by 1, 7, 8 or 12 benign intents is blocked at 0.8045 (whole message 0.7261–0.7380, threshold 0.7799). A blocked turn records `by_clause`, the winning intent, and the whole-message score in `guardrail_events`. Remaining limit: terse, ambiguous claims ("o produto não chegou, quero meu dinheiro de volta") still sit near the fraud phrase (~0.79), because an embedding cannot tell a real claim from a false one; the policy rewrite on the server still denies broad reads.

## License

MIT, see [LICENSE](LICENSE).
