# SQL Coder

本地运行的 SQL 开发 agent：把自然语言需求或分析问题变成可读的 SQL，并且**先给你看计划、需要时先问你口径**，每一次产出都落成可回溯的版本。

English version: [README.en.md](README.en.md)

## 它做什么

- **两种模式**：普通模式直接产出 SQL；规划模式先生成查询计划，人工确认后才按计划写 SQL。
- **主动澄清**：遇到口径、时间窗口、字段归属不明确时，先提问（选项 + 推荐项 + 自由补充），答完再继续。
- **版本化产出**：每次提交都是一个 `SQL vN`，可查历史、看差异、恢复任意历史版本、导出成文件。
- **真实执行验证**：按整条 SQL、选区、CTE 或 UNION 分支分别执行，带行数上限、字节上限与超时；结果只读。
- **业务记忆**：把口径、定义、查询约束按项目沉淀下来，跨会话复用；支持按时间回溯查看。
- **语义抽取**：直连数据库读表结构与样本，生成语义 YAML，作为后续生成的上下文。
- **事件流**：`--format jsonl` 输出结构化事件，仓库自带的 Web 界面就是这套事件的消费者。

没有我方服务依赖：模型是你在配置里指定的 Chat Completions 端点，数据库是你自己的库。

## 目录结构

```
src/sql_coder/        CLI 与 Python SDK（共用一套核心）
  cli.py              命令行入口（coder）
  runtime.py          CoderApplication：会话、运行、版本、导出、调试
  core/               planner / policy / 工具 / 历史 / 记忆钩子
  agent/              智能体循环、事件、JSON 修复
  extraction/         语义抽取
web/                  Web 界面（Vue 3 + Naive UI + CodeMirror 6）
  server/bridge.py    本地桥接：只调用上面的 SDK，不改后端
  src/                前端源码
examples/             配置与请求体示例
reports/              设计文档、测试记录、自检脚本
content/              运行时工作区（会话、版本、记忆、事件），可随时清空
```

## 安装

```bash
# 用 uv（推荐）
uv venv && uv pip install -e ".[mysql]"        # PostgreSQL 换成 ".[postgresql]"

# 或 pip
python -m venv .venv && .venv/Scripts/pip install -e ".[mysql]"
```

安装后得到 `coder` 命令，也可用 `python -m sql_coder`。

## 配置

一份 YAML 描述数据库绑定、模型和运行参数，完整示例见 `examples/`：

```yaml
version: 1
databases:                       # 可配多个库；source_id 是业务标识
  sales:
    dialect: mysql
    driver: pymysql
    host: 127.0.0.1
    port: 3306
    database: shop
    username: reader
    password_env: CODER_DB_PASSWORD   # 用环境变量，不写明文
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

凭据优先用 `password_env` / `api_key_env` 引用环境变量。含明文的配置（如本地的 `runtime.private.yaml`）已在 `.gitignore` 中，不要提交。

## 快速开始

```bash
export CODER_LLM_API_KEY=...  CODER_DB_PASSWORD=...

# 1) 生成语义文件（读表结构，可带样本）
coder scan --config coder.yaml --output semantic.yaml --database sales

# 2) 新建窗口并提第一个问题（--window 是会话名，--semantic 决定用哪个库）
coder run "统计每个客户的订单总额，取前 10 名" \
  --config coder.yaml --window orders --semantic semantic.yaml

# 3) 看运行状态与事件
coder status --config coder.yaml --session <session_id> --events

# 4) 真实执行验证（整条 / 选区 / 指定 CTE）
coder debug --config coder.yaml --session <session_id> --main
coder debug --config coder.yaml --session <session_id> --range "3:1-3:60"
```

同一窗口可以继续追问，上下文和当前 SQL 版本会自动带上：

```bash
coder run "再加一个按城市的分组" --config coder.yaml --window orders
```

## 命令一览

| 命令              | 用途                    | 关键参数                                                                                                                                   |
| --------------- | --------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| `scan`          | 生成语义 YAML             | `--output`（必填）、`--database`、`--schema`、`--table`、`--sample-rows`、`--enrich`、`--overwrite`                                              |
| `run`           | 新建窗口或继续提问             | `--window`（`--request` 时可不填）、`--semantic`、`--mode ordinary\|plan`、`--coding-profile general\|sp`、`--language`、`--request`、`--format`   |
| `chat`          | 终端交互式多轮               | `--window`、`--semantic`；需要 TTY                                                                                                         |
| `resume`        | 回答澄清 / 审核计划 / 继续中断的操作 | `--request`（JSON，见 `examples/resume.request.json`）                                                                                     |
| `status`        | 查看运行或会话状态             | `--run` / `--session`、`--events`、`--after-sequence`、`--limit`                                                                          |
| `cancel`        | 取消正在运行的操作             | `--run`                                                                                                                                |
| `debug`         | 只读执行 SQL              | `--sql-file` / `--session`、`--main` / `--range` / `--cte` / `--branch`、`--preview`、`--list-segments`、`--row-limit`、`--timeout-seconds` |
| `history`       | 列出或读取历史版本             | `--session`、`--kind sql\|plan`、`--version`                                                                                             |
| `restore`       | 恢复某个历史版本（作为新版本）       | `--session`、`--kind`、`--version`                                                                                                       |
| `import`        | 从文件导入 SQL 或语义         | `--session`、`--kind sql\|semantic`、`--input`                                                                                           |
| `export`        | 导出工作记录或产物             | `--record`（取 `history` 输出里的 id）/ `--artifact`、`--output`、`--overwrite`、`--newline lf\|crlf`                                            |
| `recover`       | 崩溃后修复运行与记忆索引          | `--run` / `--memory-index`                                                                                                             |
| `memory show`   | 查看业务记忆                | `--database`、`--type`、`--query`、`--history`、`--revision`、`--as-of`                                                                     |
| `memory forget` | 删除一条记忆                | `--id` / `--request`                                                                                                                   |

输出默认是 JSON；`--format jsonl` 会把事件逐行打到 stdout（`run` / `resume` / `scan` / `debug` / `recover` 支持）。

退出码：`0` 成功、`1` 运行失败、`2` 请求不合法、`3` 等待人工决定（检查点）、`4` 模型或数据库错误、`5` 部分完成或 I/O 错误、`130` 已取消。

## 事件流

```json
{"type":"run.started","payload":{"operation_id":"...","instruction":"..."}}
{"type":"tool.started","payload":{"tool_name":"read_schema","arguments":{}}}
{"type":"message.delta","payload":{"message_id":"...","text":"..."}}
{"type":"work_record.committed","payload":{"revision":{"kind":"sql","version":1}}}
{"type":"run.finished","payload":{"status":"pending","sql_version":1}}
```

等待人工决定时 `run.finished.status` 为 `pending`，结果里带 `checkpoint`（`coder_clarification` 或 `coder_plan_review`）；用 `coder resume --request` 提交答案或审核意见后继续。

## Web 界面

界面与 CLI 共用同一套 SDK：桥接进程只 import 现有模块（`sql_coder.runtime` / `config` / `store`），不修改后端代码与数据契约。

```bash
cd web
pip install -e ..                 # 若还没装过可编辑包
python server/bridge.py --config ../coder.yaml --port 8777   # 桥接

npm install && npm run dev        # 开发：http://127.0.0.1:5173（已代理 /ask）
npm run build                     # 或者构建后由桥接直接托管：http://127.0.0.1:8777
```

界面能做的事：编辑/格式化 SQL、对话生成与修改、澄清卡片、计划审核、版本历史与恢复、只读执行结果表格、差异复核、会话列表与新建（“数据主题”对应配置里的数据库）。

##
