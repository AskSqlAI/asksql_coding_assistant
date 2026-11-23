# SQL Coder

## Overview

SQL Coder is a locally operated SQL development agent. It translates natural-language requirements or analytical questions into readable, executable and traceable SQL, and preserves the complete process in the form of versions, plans and debug evidence. The only external dependencies are the model endpoint and the database instance declared in the configuration; no third-party hosted service is required. The command-line interface and the Python SDK share a single core, and the repository additionally provides a web interface that reaches the same core through a local bridge, with identical behaviour.

Chinese version: [README.ch.md](README.ch.md)

## Highlights

1. **Automated retrieval and generation of database semantic files.** The system connects directly to the target database, retrieves its schema, column types and value distributions, and generates and maintains a database semantic file conforming to the OSI standard. The file is maintained as YAML and may be revised locally to suit the business context (aliases, synonyms, weights, enumerated values); such revisions remain in effect as generation context in all subsequent runs.
2. **SQL project planning and clarification.** In addition to direct generation, a plan mode produces a query plan for human review, and SQL is written only after that plan is approved. Where the metric definition, statistical window or column ownership is ambiguous, the system issues a structured clarification with candidate options and a recommendation, and proceeds once an answer is received rather than producing output from an assumption.
3. **Stepwise SQL debugging.** A complete statement, an editor selection, a specific CTE or a UNION branch may each be executed independently, returning the result set, the number of returned rows and the elapsed time, bounded by row-count, result-byte and timeout limits. Execution is strictly read-only, and the debug evidence is archived as files for later reference.
4. **Memory module.** Business metric definitions, definitions and query constraints are accumulated per project and may be reviewed as of a given point in time or by revision; the memory is injected as context in later sessions, so the agent's understanding of the same business objects converges with use and repeated clarification is reduced.

## Capabilities

- **Dual-mode generation**: ordinary mode produces SQL directly; plan mode produces a query plan that is executed only after human approval.
- **Structured clarification**: ambiguities are resolved through options, a recommended option and free-text supplementation; both the answers and the exchange are retained.
- **Versioned output**: each commit creates a `SQL vN` version, supporting history browsing, diff inspection, restoration and file export.
- **Read-only execution verification**: statements, selections, CTEs and UNION branches can be verified with returned result sets and elapsed time.
- **Business memory**: metric definitions, definitions and query constraints are accumulated per project, with historical and point-in-time views.
- **Semantic extraction**: database structures and samples are read directly to produce the semantic YAML used as generation context.
- **Structured event stream**: `--format jsonl` emits one event per line; the CLI and the web interface consume the same event contract.
- **Portable deployment**: no dependence on a particular cloud service or hosted component; both the model and the database are supplied by the operator.

## Repository layout

```
src/sql_coder/        CLI and Python SDK (shared core)
  cli.py              command-line entry point (coder)
  runtime.py          CoderApplication: sessions, runs, versions, export, debugging
  core/               planner / policy / tools / history / memory hooks
  agent/              agent loop, events, JSON repair
  extraction/         semantic extraction
web/                  web interface (Vue 3 + Naive UI + CodeMirror 6)
  server/bridge.py    local bridge: calls the SDK above, does not modify the backend
  src/                frontend sources
examples/             configuration and request-body examples
reports/              design notes, test records, self-check scripts
content/              runtime workspace (sessions, versions, memory, events)
```

## Installation

```bash
# uv (recommended)
uv venv && uv pip install -e ".[mysql]"        # use ".[postgresql]" for PostgreSQL

# or pip
python -m venv .venv && .venv/Scripts/pip install -e ".[mysql]"
```

Installation provides the `coder` command; `python -m sql_coder` is equivalent.

## Configuration

Configuration is a YAML document declaring database bindings, the model endpoint and runtime options; complete examples are provided in `examples/`.

```yaml
version: 1
databases:                       # multiple databases allowed; the key must equal source_id
  sales:
    dialect: mysql
    driver: pymysql
    host: 127.0.0.1
    port: 3306
    database: shop
    username: reader
    password_env: CODER_DB_PASSWORD   # referenced from the environment, not inlined
llm:
  protocol: chat_completions
  base_url: https://api.example.com/v1
  model: your-model
  api_key_env: CODER_LLM_API_KEY
  timeout_seconds: 120
runtime:
  workspace: ./content            # location of sessions and outputs
  language: chinese               # chinese | english
  mode: ordinary                  # ordinary | plan
  coding_profile: general         # general | sp (stored procedures)
memory:
  enabled: true
  project_id: demo
  actor_id: local-user
  timezone: Asia/Shanghai
data_access:
  sampling_enabled: false         # whether reading real sample rows is permitted
  max_rows: 100
```

Credentials should be referenced from the environment through `password_env` and `api_key_env`. Configuration files containing plaintext secrets (for example a local `runtime.private.yaml`) are listed in `.gitignore` and must not be committed.

## Workflow

```bash
export CODER_LLM_API_KEY=...  CODER_DB_PASSWORD=...

# 1) generate the semantic file (schema retrieval, optional sampling)
coder scan --config coder.yaml --output semantic.yaml --database sales

# 2) open a window and submit the first question (--window names the session,
#    --semantic determines the bound database)
coder run "Total order amount per customer, top 10" \
  --config coder.yaml --window orders --semantic semantic.yaml

# 3) inspect run status and events
coder status --config coder.yaml --session <session_id> --events

# 4) execution verification (whole statement / selection / a specific CTE)
coder debug --config coder.yaml --session <session_id> --main
coder debug --config coder.yaml --session <session_id> --range "3:1-3:60"
```

Subsequent questions in the same window carry the session context and the current SQL version automatically:

```bash
coder run "Add an aggregation grouped by city" --config coder.yaml --window orders
```

## Command reference

| Command | Purpose | Principal options |
|---|---|---|
| `scan` | generate the semantic YAML | `--output` (required), `--database`, `--schema`, `--table`, `--sample-rows`, `--enrich`, `--overwrite` |
| `run` | open a window or ask again | `--window` (optional with `--request`), `--semantic`, `--mode ordinary\|plan`, `--coding-profile general\|sp`, `--language`, `--request`, `--format` |
| `chat` | interactive multi-turn session in a terminal | `--window`, `--semantic`; requires a TTY |
| `resume` | submit clarification answers, review a plan or continue an interrupted operation | `--request` (JSON, see `examples/resume.request.json`) |
| `status` | query run or session status | `--run` / `--session`, `--events`, `--after-sequence`, `--limit` |
| `cancel` | cancel a running operation | `--run` |
| `debug` | execute SQL read-only | `--sql-file` / `--session`, `--main` / `--range` / `--cte` / `--branch`, `--preview`, `--list-segments`, `--row-limit`, `--timeout-seconds` |
| `history` | list or read versions | `--session`, `--kind sql\|plan`, `--version` |
| `restore` | restore a version (as a new version) | `--session`, `--kind`, `--version` |
| `import` | import SQL or semantics from a file | `--session`, `--kind sql\|semantic`, `--input` |
| `export` | export a work record or artifact | `--record` (identifier from `history` output) / `--artifact`, `--output`, `--overwrite`, `--newline lf\|crlf` |
| `recover` | repair runs and the memory index after abnormal termination | `--run` / `--memory-index` |
| `memory show` | inspect business memory | `--database`, `--type`, `--query`, `--history`, `--revision`, `--as-of` |
| `memory forget` | delete a single memory record | `--id` / `--request` |

Output is JSON by default; `--format jsonl` writes events line by line to standard output (`run`, `resume`, `scan`, `debug`, `recover`).

Exit codes: `0` success, `1` run failed, `2` invalid request, `3` awaiting human decision (checkpoint), `4` model or database error, `5` partial completion or I/O error, `130` cancelled.

## Event model

```json
{"type":"run.started","payload":{"operation_id":"...","instruction":"..."}}
{"type":"tool.started","payload":{"tool_name":"read_schema","arguments":{}}}
{"type":"message.delta","payload":{"message_id":"...","text":"..."}}
{"type":"work_record.committed","payload":{"revision":{"kind":"sql","version":1}}}
{"type":"run.finished","payload":{"status":"pending","sql_version":1}}
```

When human intervention is required, `run.finished.status` is `pending` and the result carries a `checkpoint` (`coder_clarification` or `coder_plan_review`); the run continues after the answers or review comments are submitted through `coder resume --request`.

## Web interface

The web interface shares the same SDK as the CLI: the bridge process imports only existing modules (`sql_coder.runtime`, `config`, `store`) and modifies neither backend code nor data contracts.

```bash
cd web
pip install -e ..                 # required only when the editable package is absent
python server/bridge.py --config ../coder.yaml --port 8777   # start the bridge

npm install && npm run dev        # development: http://127.0.0.1:5173 (/ask is proxied)
npm run build                     # or let the bridge serve the build: http://127.0.0.1:8777
```

The interface provides SQL editing and formatting, conversational generation and modification, clarification cards, plan review, version history and restoration, read-only result tables, diff review, and session listing and creation (the "subject" corresponds to a configured database).

## Runtime data

`content/` is the runtime workspace: `state/runtime.sqlite` holds sessions, runs, events and the version index; `records/` holds SQL versions and debug evidence; `memory/` accumulates dated memory files. The directory may be cleared when necessary, at the cost of losing historical sessions; the CLI and the web interface rebuild its structure on the next run.

## Tests and documentation

`reports/` is organised by topic: migration and implementation records, the stability test report, defect remediation proposals, and self-check scripts that can be executed directly (for example `reports/json_decision_repair_check_20261122.py`, which replays real model output to verify the decision-repair logic).
