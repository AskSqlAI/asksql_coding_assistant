# SQL Coder

A local SQL development agent: turn a natural-language request or an analytical question into readable SQL — **showing you the plan first, and asking about ambiguous definitions before it writes anything**. Every output becomes a version you can trace back.

Chinese version: [README.md](README.md)

## What it does

- **Two modes**: ordinary mode writes SQL directly; plan mode drafts a query plan that a human approves before any SQL is generated.
- **Asks before guessing**: when the metric, time window or column ownership is unclear it asks (options with a recommendation, plus free-text), then continues.
- **Versioned output**: every commit is a `SQL vN` — browse history, inspect the diff, restore any earlier version, export to a file.
- **Real execution checks**: run the whole statement, a selection, a CTE or a UNION branch — read-only, with row/byte limits and a timeout.
- **Business memory**: definitions, query constraints and metric rules persist per project and are reused across sessions; point-in-time views are supported.
- **Semantic extraction**: read schemas and samples straight from the database and produce a semantic YAML used as generation context.
- **Event stream**: `--format jsonl` emits structured events; the bundled web UI is just a consumer of that stream.

No service dependency of ours: the model is the Chat Completions endpoint you configure, the database is yours.

## Layout

```
src/sql_coder/        CLI and Python SDK (one shared core)
  cli.py              the `coder` command
  runtime.py          CoderApplication: sessions, runs, versions, export, debug
  core/               planner / policy / tools / history / memory hooks
  agent/              agent loop, events, JSON repair
  extraction/         semantic extraction
web/                  web UI (Vue 3 + Naive UI + CodeMirror 6)
  server/bridge.py    local bridge: calls the SDK above, never modifies it
  src/                frontend source
examples/             config and request-body examples
reports/              design notes, test records, self-check scripts
content/              runtime workspace (sessions, versions, memory, events); safe to wipe
```

## Install

```bash
# uv (recommended)
uv venv && uv pip install -e ".[mysql]"        # use ".[postgresql]" for PostgreSQL

# or pip
python -m venv .venv && .venv/Scripts/pip install -e ".[mysql]"
```

This installs the `coder` command; `python -m sql_coder` works too.

## Configuration

One YAML file describes database bindings, the model and runtime options — full examples live in `examples/`:

```yaml
version: 1
databases:                       # several databases allowed; source_id is the business id
  sales:
    dialect: mysql
    driver: pymysql
    host: 127.0.0.1
    port: 3306
    database: shop
    username: reader
    password_env: CODER_DB_PASSWORD   # environment reference, no plaintext
llm:
  protocol: chat_completions
  base_url: https://api.example.com/v1
  model: your-model
  api_key_env: CODER_LLM_API_KEY
  timeout_seconds: 120
runtime:
  workspace: ./content            # where sessions and outputs live
  language: chinese               # chinese | english
  mode: ordinary                  # ordinary | plan
  coding_profile: general         # general | sp (stored procedures)
memory:
  enabled: true
  project_id: demo
  actor_id: local-user
  timezone: Asia/Shanghai
data_access:
  sampling_enabled: false         # may the agent read real sample rows?
  max_rows: 100
```

Prefer `password_env` / `api_key_env` references. Configs holding secrets (for example a local `runtime.private.yaml`) are already covered by `.gitignore` — keep them out of the repo.

## Quick start

```bash
export CODER_LLM_API_KEY=...  CODER_DB_PASSWORD=...

# 1) produce a semantic file (reads schemas, optionally samples)
coder scan --config coder.yaml --output semantic.yaml --database sales

# 2) open a window and ask the first question (--window is the session name,
#    --semantic decides which database it binds to)
coder run "Total order amount per customer, top 10" \
  --config coder.yaml --window orders --semantic semantic.yaml

# 3) inspect the run and its events
coder status --config coder.yaml --session <session_id> --events

# 4) verify by really executing it (whole statement / selection / one CTE)
coder debug --config coder.yaml --session <session_id> --main
coder debug --config coder.yaml --session <session_id> --range "3:1-3:60"
```

Keep asking in the same window — context and the current SQL version come along:

```bash
coder run "Now group it by city" --config coder.yaml --window orders
```

## Commands

| Command | Purpose | Key options |
|---|---|---|
| `scan` | produce a semantic YAML | `--output` (required), `--database`, `--schema`, `--table`, `--sample-rows`, `--enrich`, `--overwrite` |
| `run` | open a window or ask again | `--window` (omit with `--request`), `--semantic`, `--mode ordinary\|plan`, `--coding-profile general\|sp`, `--language`, `--request`, `--format` |
| `chat` | interactive multi-turn in a terminal | `--window`, `--semantic`; needs a TTY |
| `resume` | answer a clarification, review a plan, continue an interrupted operation | `--request` (JSON, see `examples/resume.request.json`) |
| `status` | run or session status | `--run` / `--session`, `--events`, `--after-sequence`, `--limit` |
| `cancel` | cancel a running operation | `--run` |
| `debug` | execute SQL read-only | `--sql-file` / `--session`, `--main` / `--range` / `--cte` / `--branch`, `--preview`, `--list-segments`, `--row-limit`, `--timeout-seconds` |
| `history` | list or read versions | `--session`, `--kind sql\|plan`, `--version` |
| `restore` | restore a version (as a new version) | `--session`, `--kind`, `--version` |
| `import` | import SQL or semantics from a file | `--session`, `--kind sql\|semantic`, `--input` |
| `export` | export a work record or artifact | `--record` (id from `history` output) / `--artifact`, `--output`, `--overwrite`, `--newline lf\|crlf` |
| `recover` | repair runs and the memory index after a crash | `--run` / `--memory-index` |
| `memory show` | inspect business memory | `--database`, `--type`, `--query`, `--history`, `--revision`, `--as-of` |
| `memory forget` | delete one memory record | `--id` / `--request` |

Output is JSON by default; `--format jsonl` streams events to stdout (`run`, `resume`, `scan`, `debug`, `recover`).

Exit codes: `0` success, `1` run failed, `2` invalid request, `3` waiting for a human decision (checkpoint), `4` model or database error, `5` partial or I/O error, `130` cancelled.

## Events

```json
{"type":"run.started","payload":{"operation_id":"...","instruction":"..."}}
{"type":"tool.started","payload":{"tool_name":"read_schema","arguments":{}}}
{"type":"message.delta","payload":{"message_id":"...","text":"..."}}
{"type":"work_record.committed","payload":{"revision":{"kind":"sql","version":1}}}
{"type":"run.finished","payload":{"status":"pending","sql_version":1}}
```

When a human decision is required, `run.finished.status` is `pending` and the result carries a `checkpoint` (`coder_clarification` or `coder_plan_review`); submit the answer or review with `coder resume --request` and the run continues.

## Web UI

The UI shares the same SDK: the bridge imports existing modules (`sql_coder.runtime`, `config`, `store`) and changes neither backend code nor data contracts.

```bash
cd web
pip install -e ..                 # only if the editable install is missing
python server/bridge.py --config ../coder.yaml --port 8777   # bridge

npm install && npm run dev        # dev: http://127.0.0.1:5173 (/ask is proxied)
npm run build                     # or build and let the bridge serve it: http://127.0.0.1:8777
```

What the UI offers: edit and format SQL, generate or change it through chat, clarification cards, plan review, version history and restore, read-only result tables, diff review, session list and creation (the "subject" is a configured database).

## Runtime data

`content/` is the workspace: `state/runtime.sqlite` (sessions, runs, events, version index), `records/` (SQL versions, debug evidence), `memory/` (dated memory files). The whole directory can be deleted — you lose past sessions, and both the CLI and the UI rebuild it on the next run.

## Tests and notes

`reports/` is organised by topic: migration and implementation records, the stability test report, fix proposals, and self-check scripts you can run as-is (for example `reports/json_decision_repair_check_20261122.py`, which replays real model output to verify the decision repair).
