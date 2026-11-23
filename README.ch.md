# SQL Coder

## 项目简介

SQL Coder 是一个在本地运行的 SQL 开发智能体。系统将自然语言需求或分析型问题转化为可读、可执行、可回溯的 SQL 语句，并以版本、计划与调试证据的形式留存完整过程。系统的外部依赖仅限配置中声明的模型端点与数据库实例，不引入第三方托管服务；命令行接口与 Python SDK 共用同一套核心，仓库同时提供一套通过本地桥接与该核心对接的 Web 界面，两者行为一致。

English version: [README.md](README.md)

## 项目亮点

1. **数据库语义文件的自动检索与生成。** 系统可直接连接目标数据库，检索表结构、字段类型与取值分布，生成并维护符合 OSI 标准的数据库语义文件。该文件以 YAML 形式落地，允许按业务语境在本地修订（别名、同义词、权重、枚举取值），修订结果在后续生成中持续作为上下文生效。
2. **SQL 的项目规划与澄清。** 除直接生成之外，系统提供规划模式：先生成查询计划并交由人工审核，审核通过后方按计划编写 SQL。当指标口径、统计窗口或字段归属存在歧义时，系统主动发起澄清，列出候选项与推荐项，获得答复后继续执行，而非依据假设直接产出。
3. **SQL 的分步调试。** 系统支持对整条语句、编辑器选区、指定 CTE 或 UNION 分支分别执行，返回结果集、返回行数与耗时，并受行数上限、结果字节上限与超时时间约束。执行过程严格只读，调试证据以文件形式归档，可供后续追溯。
4. **记忆模块。** 系统按项目沉淀业务口径、定义与查询约束，支持按时间点回溯与版本查看；记忆在后续会话中作为上下文注入，使智能体对同一业务对象的理解随使用逐步收敛，减少重复澄清。

## 功能特性

- **双模式生成**：普通模式直接产出 SQL；规划模式先产出查询计划，经人工确认后生成 SQL。
- **主动澄清**：以结构化问题（候选项、推荐项、自由补充）收敛需求歧义，答复与过程一并留存。
- **版本化产出**：每次提交生成一个 `SQL vN` 版本，支持历史浏览、差异查看、版本恢复与文件导出。
- **只读执行验证**：对整条语句、选区、CTE 或 UNION 分支执行验证，返回结果集与耗时。
- **业务记忆**：口径、定义与查询约束按项目沉淀，支持历史视图与时间点视图。
- **语义抽取**：直接读取数据库结构与样本，产出语义 YAML 作为生成上下文。
- **结构化事件流**：`--format jsonl` 输出逐行事件，CLI 与 Web 界面消费同一套事件契约。
- **可移植部署**：不依赖特定云服务或托管组件，模型与数据库均由使用者自行配置。

## 目录结构

```
src/sql_coder/        CLI 与 Python SDK（共用核心）
  cli.py              命令行入口（coder）
  runtime.py          CoderApplication：会话、运行、版本、导出、调试
  core/               planner / policy / 工具 / 历史 / 记忆钩子
  agent/              智能体循环、事件、JSON 修复
  extraction/         语义抽取
web/                  Web 界面（Vue 3 + Naive UI + CodeMirror 6）
  server/bridge.py    本地桥接：调用上述 SDK，不修改后端实现
  src/                前端源码
examples/             配置与请求体示例
reports/              设计文档、测试记录、自检脚本
content/              运行时工作区（会话、版本、记忆、事件）
```

## 安装

```bash
# uv（推荐）
uv venv && uv pip install -e ".[mysql]"        # PostgreSQL 使用 ".[postgresql]"

# 或 pip
python -m venv .venv && .venv/Scripts/pip install -e ".[mysql]"
```

安装后提供 `coder` 命令，亦可通过 `python -m sql_coder` 调用。

## 配置

配置文件为 YAML，声明数据库绑定、模型端点与运行参数，完整示例见 `examples/` 目录。

```yaml
version: 1
databases:                       # 可声明多个数据库；键名须与 source_id 一致
  sales:
    dialect: mysql
    driver: pymysql
    host: 127.0.0.1
    port: 3306
    database: shop
    username: reader
    password_env: CODER_DB_PASSWORD   # 以环境变量引用，避免明文
llm:
  protocol: chat_completions
  base_url: https://api.example.com/v1
  model: your-model
  api_key_env: CODER_LLM_API_KEY
  timeout_seconds: 120
runtime:
  workspace: ./content            # 会话与产出的落盘位置
  language: chinese               # chinese | english
  mode: ordinary                  # ordinary | plan
  coding_profile: general         # general | sp（存储过程）
memory:
  enabled: true
  project_id: demo
  actor_id: local-user
  timezone: Asia/Shanghai
data_access:
  sampling_enabled: false         # 是否允许读取真实数据样本
  max_rows: 100
```

凭据建议通过 `password_env` / `api_key_env` 引用环境变量。包含明文的配置文件（例如本地的 `runtime.private.yaml`）已列入 `.gitignore`，不应提交至版本库。

## 使用流程

```bash
export CODER_LLM_API_KEY=...  CODER_DB_PASSWORD=...

# 1) 生成语义文件（检索表结构，可选采样）
coder scan --config coder.yaml --output semantic.yaml --database sales

# 2) 建立窗口并提交首个问题（--window 为会话名，--semantic 决定绑定的数据库）
coder run "统计每个客户的订单总额，取前 10 名" \
  --config coder.yaml --window orders --semantic semantic.yaml

# 3) 查看运行状态与事件
coder status --config coder.yaml --session <session_id> --events

# 4) 执行验证（整条语句 / 选区 / 指定 CTE）
coder debug --config coder.yaml --session <session_id> --main
coder debug --config coder.yaml --session <session_id> --range "3:1-3:60"
```

同一窗口内的后续提问自动携带会话上下文与当前 SQL 版本：

```bash
coder run "增加按城市分组的聚合" --config coder.yaml --window orders
```

## 命令参考

| 命令 | 用途 | 主要参数 |
|---|---|---|
| `scan` | 生成语义 YAML | `--output`（必填）、`--database`、`--schema`、`--table`、`--sample-rows`、`--enrich`、`--overwrite` |
| `run` | 建立窗口或继续提问 | `--window`（使用 `--request` 时可省略）、`--semantic`、`--mode ordinary\|plan`、`--coding-profile general\|sp`、`--language`、`--request`、`--format` |
| `chat` | 终端交互式多轮会话 | `--window`、`--semantic`；需 TTY |
| `resume` | 提交澄清答复、审核计划或继续中断的操作 | `--request`（JSON，见 `examples/resume.request.json`） |
| `status` | 查询运行或会话状态 | `--run` / `--session`、`--events`、`--after-sequence`、`--limit` |
| `cancel` | 取消正在运行的操作 | `--run` |
| `debug` | 只读执行 SQL | `--sql-file` / `--session`、`--main` / `--range` / `--cte` / `--branch`、`--preview`、`--list-segments`、`--row-limit`、`--timeout-seconds` |
| `history` | 列举或读取历史版本 | `--session`、`--kind sql\|plan`、`--version` |
| `restore` | 恢复历史版本（生成新版本） | `--session`、`--kind`、`--version` |
| `import` | 从文件导入 SQL 或语义 | `--session`、`--kind sql\|semantic`、`--input` |
| `export` | 导出工作记录或产物 | `--record`（标识取自 `history` 输出）/ `--artifact`、`--output`、`--overwrite`、`--newline lf\|crlf` |
| `recover` | 异常终止后修复运行与记忆索引 | `--run` / `--memory-index` |
| `memory show` | 查看业务记忆 | `--database`、`--type`、`--query`、`--history`、`--revision`、`--as-of` |
| `memory forget` | 删除单条记忆 | `--id` / `--request` |

输出默认为 JSON；`--format jsonl` 将事件逐行输出至标准输出（适用于 `run`、`resume`、`scan`、`debug`、`recover`）。

退出码：`0` 成功、`1` 运行失败、`2` 请求不合法、`3` 等待人工决定（检查点）、`4` 模型或数据库错误、`5` 部分完成或 I/O 错误、`130` 已取消。

## 事件模型

```json
{"type":"run.started","payload":{"operation_id":"...","instruction":"..."}}
{"type":"tool.started","payload":{"tool_name":"read_schema","arguments":{}}}
{"type":"message.delta","payload":{"message_id":"...","text":"..."}}
{"type":"work_record.committed","payload":{"revision":{"kind":"sql","version":1}}}
{"type":"run.finished","payload":{"status":"pending","sql_version":1}}
```

需要人工介入时，`run.finished.status` 为 `pending`，结果中携带 `checkpoint`（`coder_clarification` 或 `coder_plan_review`）；通过 `coder resume --request` 提交答复或审核意见后，运行继续。

## Web 界面

Web 界面与 CLI 共用同一套 SDK：桥接进程仅导入现有模块（`sql_coder.runtime`、`config`、`store`），不修改后端代码与数据契约。

```bash
cd web
pip install -e ..                 # 未安装可编辑包时执行
python server/bridge.py --config ../coder.yaml --port 8777   # 启动桥接

npm install && npm run dev        # 开发模式：http://127.0.0.1:5173（已代理 /ask）
npm run build                     # 构建后由桥接直接托管：http://127.0.0.1:8777
```

界面提供 SQL 编辑与格式化、对话式生成与修改、澄清卡片、计划审核、版本历史与恢复、只读结果表格、差异复核、会话列表与创建（“数据主题”对应配置中的数据库）。

## 运行时数据

`content/` 为运行时工作区：`state/runtime.sqlite` 保存会话、运行、事件与版本索引；`records/` 保存 SQL 版本与调试证据；`memory/` 按日期沉淀记忆文件。该目录可在需要时清空，代价是历史会话丢失；CLI 与 Web 界面将在下次运行时重建其结构。

## 测试与文档

`reports/` 按主题归档：迁移与实现记录、稳定性测试报告、缺陷修复方案，以及可直接运行的自检脚本（例如 `reports/json_decision_repair_check_20261122.py`，以真实模型输出回放验证解析修复逻辑）。
