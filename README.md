# SQL Coder

# A locally operated SQL development agent

![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square) ![Vue](https://img.shields.io/badge/vue-3.5-42b883?style=flat-square) ![Databases](https://img.shields.io/badge/databases-MySQL%20%7C%20PostgreSQL%20%7C%20SQLite-4479A1?style=flat-square) ![No hosted service](https://img.shields.io/badge/hosted%20service-none-22c55e?style=flat-square)

[**Quick start**](#quick-start) · [**Commands**](#commands) · [**Event model**](#event-model) · [**Web interface**](#web-interface) · [**FAQ**](#faq)

Chinese version: [README.ch.md](README.ch.md)

---

**SQL Coder** turns a natural-language requirement or an analytical question into readable, executable and traceable SQL, retaining the query plan, the clarification exchange and the debug evidence so that every output can be traced and reproduced. The command-line interface and the Python SDK share a single core; the repository also provides a web interface that reaches that core through a local bridge and behaves identically.

> [!NOTE]
> The system runs entirely locally and depends on no hosted service. Apart from the model endpoint and the database declared in configuration, it issues no outbound requests.

## Why it exists

General-purpose assistants fail on data tasks in three recurring ways: they re-explore the warehouse on every question, invent their own metric logic, and return numbers that disagree with approved definitions. Traditional semantic layers require continuous manual upkeep and absorb little of the organisation's existing knowledge. **SQL Coder** addresses this with four mechanisms:

- **Automated semantic-file retrieval and generation.** The system connects directly to the target database, retrieves schema, column types and value distributions, and generates a database semantic file conforming to the OSI standard. The file is maintained as YAML and may be revised locally to suit the business context (aliases, synonyms, weights, enumerated values); such revisions remain in effect as generation context.
- **SQL project planning and clarification.** Plan mode produces a query plan for human review, and SQL is written only after approval. Where the metric definition, statistical window or column ownership is ambiguous, the system issues a structured clarification with candidate options and a recommendation instead of proceeding on an assumption.
- **Stepwise SQL debugging.** A complete statement, an editor selection, a specific CTE or a UNION branch may each be executed independently, returning the result set, the number of rows and the elapsed time, bounded by row-count, result-byte and timeout limits. Execution is strictly read-only and the debug evidence is archived as files.
- **Memory module.** Business metric definitions, definitions and query constraints accumulate per project and can be reviewed as of a point in time or by revision. Memory is injected as context in later sessions, so the agent's understanding of the same business objects converges with use.

## How it compares

| Capability | General-purpose assistant | Traditional semantic layer | **SQL Coder** |
| --- | :---: | :---: | :---: |
| Builds schema and value context automatically | No | Manual | ✓ |
| Generates an OSI semantic file, locally revisable | No | Partial | ✓ |
| Plans first, generates after human review | No | No | ✓ |
| Clarifies ambiguous definitions | Occasional | No | ✓ |
| Read-only stepwise debug (CTEs, UNION branches) | No | No | ✓ |
| Metric memory with point-in-time views | No | Partial | ✓ |
| Independent of hosted services | Vendor-dependent | Vendor-dependent | ✓ |

## When to use it

**Use it when:** an agent must query an internal warehouse or operational database under approved definitions; business knowledge is scattered across documents and individual experience and needs to accumulate; the generation process must be reviewable, the output traceable and the execution read-only.

**Do not use it when:** no SQL database is available, or only a single ad-hoc query is required.

**Supported:** MySQL, PostgreSQL and SQLite through the corresponding SQLAlchemy dialects and drivers; any Chat Completions-compatible model endpoint, including DeepSeek, OpenAI and self-hosted gateways.

## Quick start

```bash
# 1) Install (uv or pip)
uv venv && uv pip install -e ".[mysql]"
python -m venv .venv && .venv/Scripts/pip install -e ".[mysql]"

# 2) Declare the model and database, then generate the semantic file
coder scan --config coder.yaml --output semantic.yaml --database sales

# 3) Open a window and submit the first question
coder run "Total order amount per customer, top 10" \
  --config coder.yaml --window orders --semantic semantic.yaml

# 4) Inspect the run and verify read-only
coder status --config coder.yaml --session <session_id> --events
coder debug --config coder.yaml --session <session_id> --main
```

Example configuration:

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
    password_env: CODER_DB_PASSWORD
llm:
  protocol: chat_completions
  base_url: https://api.example.com/v1
  model: model-name
  api_key_env: CODER_LLM_API_KEY
runtime:
  workspace: ./content
  language: chinese               # chinese | english
  mode: ordinary                  # ordinary | plan
memory:
  enabled: true
  project_id: demo
data_access:
  sampling_enabled: false
```

> [!IMPORTANT]
> Credentials should be referenced from the environment through `password_env` and `api_key_env`. Configuration files containing plaintext secrets (for example a local `runtime.private.yaml`) are listed in `.gitignore` and must not be committed.

## Project layout

```text
src/sql_coder/        CLI and Python SDK (shared core)
├── cli.py            command-line entry point (coder)
├── runtime.py        sessions, runs, versions, export, debugging
├── core/             planner / policy / tools / history / memory hooks
├── agent/            agent loop, events, JSON repair
└── extraction/       semantic extraction
web/                  web interface (Vue 3 + Naive UI + CodeMirror 6)
├── server/bridge.py  local bridge, calls the SDK only
└── src/              frontend sources
examples/             configuration and request-body examples
reports/              design notes, test records, self-check scripts
content/              runtime workspace (sessions, versions, memory, events)
```

Commit `src/`, `web/src/`, `examples/`, `reports/` and the configuration templates; `content/` holds runtime data and is excluded in `.gitignore`.

## Commands

| Command | Purpose | Principal options |
| --- | --- | --- |
| `scan` | generate the semantic YAML | `--output` (required), `--database`, `--schema`, `--table`, `--sample-rows`, `--enrich` |
| `run` | open a window or ask again | `--window` (omit with `--request`), `--semantic`, `--mode`, `--coding-profile`, `--language`, `--format` |
| `chat` | interactive multi-turn session in a terminal | `--window`, `--semantic`; requires a TTY |
| `resume` | submit clarifications, review a plan, continue an interrupted run | `--request` (see `examples/resume.request.json`) |
| `status` | query run or session status | `--run` / `--session`, `--events`, `--after-sequence` |
| `cancel` | cancel a running operation | `--run` |
| `debug` | execute SQL read-only | `--sql-file` / `--session`, `--main` / `--range` / `--cte` / `--branch`, `--row-limit`, `--timeout-seconds` |
| `history` | list or read versions | `--session`, `--kind sql\|plan`, `--version` |
| `restore` | restore a version as a new version | `--session`, `--kind`, `--version` |
| `import` | import SQL or semantics from a file | `--session`, `--kind`, `--input` |
| `export` | export a work record or artifact | `--record` (identifier from `history`) / `--artifact`, `--output` |
| `recover` | repair runs and the memory index after abnormal termination | `--run` / `--memory-index` |
| `memory show` | inspect business memory | `--database`, `--type`, `--query`, `--history`, `--as-of` |
| `memory forget` | delete a single memory record | `--id` / `--request` |

Output is JSON by default; `--format jsonl` writes events line by line to standard output for `run`, `resume`, `scan`, `debug` and `recover`.

Exit codes: `0` success, `1` run failed, `2` invalid request, `3` awaiting human decision, `4` model or database error, `5` partial completion or I/O error, `130` cancelled.

## Event model

```json
{"type":"run.started","payload":{"operation_id":"...","instruction":"..."}}
{"type":"message.delta","payload":{"message_id":"...","text":"..."}}
{"type":"work_record.committed","payload":{"revision":{"kind":"sql","version":1}}}
{"type":"run.finished","payload":{"status":"pending","sql_version":1}}
```

When human intervention is required, `run.finished.status` is `pending` and the result carries a `checkpoint` (`coder_clarification` or `coder_plan_review`); the run continues after the answers or review comments are submitted through `coder resume --request`.

## Web interface

The web interface shares the same SDK as the CLI: the bridge imports only existing modules (`sql_coder.runtime`, `config`, `store`) and modifies neither backend code nor data contracts.

```bash
cd web
pip install -e ..                 # only when the editable package is absent
python server/bridge.py --config ../coder.yaml --port 8777

npm install && npm run dev        # development: http://127.0.0.1:5173
npm run build                     # or serve the build through the bridge: http://127.0.0.1:8777
```

The interface provides SQL editing and formatting, conversational generation and modification, clarification cards, plan review, version history and restoration, read-only result tables, diff review, and session listing and creation (the "subject" corresponds to a configured database).

## FAQ

- **Is schema or query output sent to a hosted service?** No. The system runs locally; the only outbound request targets the configured model endpoint.
- **Can the database connection write data?** No. The execution path permits read-only queries only, and both debugging and verification are bounded by row and timeout limits.
- **What happens when the model returns an unparsable decision?** A local structural repair is attempted first (removing redundant brackets, taking the first complete object, closing missing brackets); if that fails, one repair request carrying the original text and the parser error is issued, and it may correct structure only, never content.
- **Is plan mode mandatory?** No. Ordinary mode produces SQL directly; plan mode suits structurally complex work or cases where the definition must be confirmed first.
- **How are multiple databases distinguished?** By `source_id`, which must equal the key under `databases`. A session binds to one of them at creation and does not switch across databases.

## Documentation

- [Stability test report](reports/stability_report_20261122.md)
- [Remediation plan: parsing and failure traceability](reports/fix_plan_issues_1_4_20261122.md)
- [Frontend delivery record](reports/web_frontend_delivery_20261122.md)
- [Implementation status](reports/implementation_status_20261116.md)
- [Self-check script: decision-parsing replay](reports/json_decision_repair_check_20261122.py)

## Development

```bash
# backend self-check (example)
python reports/json_decision_repair_check_20261122.py

# frontend and bridge
cd web && npm install && npm run dev
python server/bridge.py --config ../coder.yaml --port 8777
```

| Path | Purpose |
| --- | --- |
| `src/sql_coder/cli.py` | command definition and dispatch |
| `src/sql_coder/runtime.py` | sessions, runs, versions, export, debugging |
| `src/sql_coder/core/` | planning, policy, tools, history and memory hooks |
| `web/server/bridge.py` | HTTP bridge and event forwarding |
