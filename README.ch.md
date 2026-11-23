# SQL Coder

# 本地运行的 SQL 开发智能体

![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square) ![Vue](https://img.shields.io/badge/vue-3.5-42b883?style=flat-square) ![Databases](https://img.shields.io/badge/databases-MySQL%20%7C%20PostgreSQL%20%7C%20SQLite-4479A1?style=flat-square) ![No hosted service](https://img.shields.io/badge/hosted%20service-none-22c55e?style=flat-square)

**[快速开始](#快速开始)** · **[命令参考](#命令参考)** · **[事件模型](#事件模型)** · **[Web 界面](#web-界面)** · **[常见问题](#常见问题)**

English version: [README.md](README.md)

***

**SQL Coder** 将自然语言需求或分析型问题转化为可读、可执行、可回溯的 SQL，并把查询计划、澄清答复与调试证据一并留存，使每一次产出均可追溯、可复现。命令行接口与 Python SDK 共用同一套核心，仓库另附一套经本地桥接对接该核心的 Web 界面，两者行为一致。

> \[!NOTE]
> 系统完全本地运行，不依赖第三方托管服务。除配置中声明的模型端点与数据库外，不产生其他出站请求。

## 为什么需要它

通用对话式助手在数据任务上存在三类反复出现的问题：每轮重新探索库结构、自行发明指标口径、给出的数字与既有定义不一致。传统语义层要求持续人工维护，且难以吸收既有的业务知识。**SQL Coder** 以下列四项机制应对：

- **语义文件的自动检索与生成。** 直连目标数据库检索表结构、字段类型与取值分布，生成符合 OSI 标准的数据库语义文件；该文件以 YAML 落地，可按业务语境在本地修订（别名、同义词、权重、枚举取值），修订结果持续作为生成上下文。
- **SQL 的项目规划与澄清。** 规划模式先生成查询计划并交由人工审核，审核通过后方按计划编写 SQL；当指标口径、统计窗口或字段归属存在歧义时，系统主动发起结构化澄清，列出候选项与推荐项，而非依据假设直接产出。
- **SQL 的分步调试。** 整条语句、编辑器选区、指定 CTE 与 UNION 分支可分别执行，返回结果集、返回行数与耗时，并受行数、结果字节与超时约束；执行严格只读，调试证据以文件归档。
- **记忆模块。** 按项目沉淀业务口径、定义与查询约束，支持时间点回溯与版本查看；记忆在后续会话中作为上下文注入，使智能体对同一业务对象的理解随使用逐步收敛。

## 能力对照

| 能力                       | 通用对话式助手 | 传统语义层 | **SQL Coder** |
| ------------------------ | :-----: | :---: | :-----------: |
| 自动构建库结构与取值上下文            |    否    |   人工  |       ✓       |
| 生成并支持本地修订的 OSI 语义文件      |    否    |   部分  |       ✓       |
| 先规划、经人工审核后生成             |    否    |   否   |       ✓       |
| 口径歧义时主动澄清                |    偶发   |   否   |       ✓       |
| 只读分步调试（含 CTE 与 UNION 分支） |    否    |   否   |       ✓       |
| 口径记忆与时间点回溯               |    否    |   部分  |       ✓       |
| 不依赖托管服务                  |   视厂商   |  视厂商  |       ✓       |

## 适用与不适用

**适用：** 需要让智能体在既定口径下查询自有数仓或业务库；业务知识分散于文档与人工经验、需要逐步沉淀；要求生成过程可审核、结果可回溯、执行只读。

**不适用：** 无可用 SQL 数据库的场景；仅需一次性临时查询的场景。

**支持范围：** MySQL、PostgreSQL、SQLite（依 SQLAlchemy 方言与对应驱动）；模型侧为任意兼容 Chat Completions 的端点，包括 DeepSeek、OpenAI 与自建网关。

## 快速开始

仓库不附带可直接使用的配置文件，需以 `examples/` 中的示例为模板生成本地配置。

```bash
# 1) 安装并激活虚拟环境（Windows）
uv venv && .venv\Scripts\activate && uv pip install -e ".[mysql]"
#    macOS / Linux：uv venv && source .venv/bin/activate && uv pip install -e ".[mysql]"
#    未安装 uv 时：python -m venv .venv，激活后执行 pip install -e ".[mysql]"

# 2) 导出凭据，变量名须与配置文件中的 *_env 一致
export CODER_DB_PASSWORD='...'
export CODER_LLM_API_KEY='...'
#    Windows PowerShell：$env:CODER_DB_PASSWORD="..."；$env:CODER_LLM_API_KEY="..."

# 3) 以示例为模板生成本地配置，填入模型端点与数据库连接，
#    并将 runtime.workspace 设为 ./content
cp examples/runtime.mysql.example.yaml coder.yaml

# 4) 生成语义文件（目标已存在时加 --overwrite；多库时加 --database）
coder scan --config coder.yaml --output semantic.yaml

# 5) 建立窗口并提交首个问题
coder run "统计每个客户的订单总额，取前 10 名" \
  --config coder.yaml --window orders --semantic semantic.yaml

# 6) 从上一步输出的 JSON 中取 session_id，用于查询状态与执行验证
coder status --config coder.yaml --session <session_id> --events
coder debug --config coder.yaml --session <session_id> --main
```

配置结构如下，`database` 与 `memory` 两段为必填：

```yaml
version: 1
database:
  source_id: sales-mysql          # 业务标识；多库时用作 databases 的键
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
  workspace: ./content            # 相对配置文件所在目录解析
  language: chinese               # chinese | english
  mode: ordinary                  # ordinary | plan
memory:
  enabled: true
  project_id: demo
  actor_id: local-user
  timezone: Asia/Shanghai
data_access:
  sampling_enabled: false
```

`coder.yaml` 为文档约定名，配置文件路径可任意。配置文件内声明的路径（如 `runtime.workspace`）以配置文件所在目录为基准：示例位于 `examples/`，其 `runtime.workspace` 写作 `../.runtime/...`，复制到仓库根目录后应改为 `./content`；命令行参数（`--output`、`--semantic`、`--input`）按当前工作目录解析。以下命令均假定在仓库根目录执行。

声明多个数据库时，将 `database` 段替换为 `databases` 映射，键名须与各段的 `source_id` 一致。

> \[!IMPORTANT]
> 凭据通过 `password_env` 与 `api_key_env` 从环境变量读取，变量缺失时命令直接失败。`.gitignore` 仅排除 `runtime.private.yaml`；自行创建的配置（如 `coder.yaml`）不会被自动忽略，若其中写入明文凭据，应自行补充忽略规则。

## 项目结构

```text
src/sql_coder/        CLI 与 Python SDK（共用核心）
├── cli.py            命令行入口（coder）
├── runtime.py        会话、运行、版本、导出、调试
├── core/             planner / policy / 工具 / 历史 / 记忆钩子
├── agent/            智能体循环、事件、JSON 修复
└── extraction/       语义抽取
web/                  Web 界面（Vue 3 + Naive UI + CodeMirror 6）
├── server/bridge.py  本地桥接，仅调用上述 SDK
└── src/              前端源码
examples/             配置与请求体示例
reports/              设计文档、测试记录、自检脚本
content/              运行时工作区（会话、版本、记忆、事件）
```

纳入版本控制的内容为 `src/`、`web/src/`、`examples/`、`reports/`（其中的构建产物与验证输出目录除外）与配置模板；`content/` 存放运行时数据，由 `.gitignore` 排除。

## 命令参考

| 命令              | 用途                  | 主要参数                                                                                                     |
| --------------- | ------------------- | -------------------------------------------------------------------------------------------------------- |
| `scan`          | 生成语义 YAML           | `--output`（必填）、`--database`、`--schema`、`--table`、`--sample-rows`、`--overwrite`                           |
| `run`           | 建立窗口或继续提问           | `--window`（`--request` 时可省略）、`--semantic`、`--mode`、`--coding-profile`、`--language`、`--format`            |
| `chat`          | 终端交互式多轮会话           | `--window`、`--semantic`；需 TTY                                                                            |
| `resume`        | 提交澄清答复、审核计划、继续中断的操作 | `--request`（见 `examples/resume.request.json`）                                                            |
| `status`        | 查询运行或会话状态           | `--run` / `--session`、`--events`、`--after-sequence`                                                      |
| `cancel`        | 取消正在运行的操作           | `--run`                                                                                                  |
| `debug`         | 只读执行 SQL            | `--sql-file` / `--session`、`--main` / `--range` / `--cte` / `--branch`、`--row-limit`、`--timeout-seconds` |
| `history`       | 列举或读取历史版本           | `--session`、`--kind sql\|plan`、`--version`                                                               |
| `restore`       | 恢复历史版本（生成新版本）       | `--session`、`--kind`、`--version`                                                                         |
| `import`        | 从文件导入 SQL 或语义       | `--session`、`--kind`、`--input`                                                                           |
| `export`        | 导出工作记录或产物           | `--record`（标识取自 `history`）/ `--artifact`、`--output`                                                      |
| `recover`       | 异常终止后修复运行与记忆索引      | `--run` / `--memory-index`                                                                               |
| `memory show`   | 查看业务记忆              | `--database`、`--type`、`--query`、`--history`、`--as-of`                                                    |
| `memory forget` | 删除单条记忆              | `--id` / `--request`                                                                                     |

输出默认为 JSON（`chat` 为纯文本）。`--format jsonl` 下，`run` 与 `resume` 逐行输出事件，其余支持该开关的命令只输出最终结果行。

退出码：`0` 成功、`1` 运行失败、`2` 请求不合法、`3` 等待人工决定、`4` 模型或数据库错误、`5` 部分完成或 I/O 错误、`130` 已取消。

## 事件模型

```json
{"type":"run.started","payload":{"operation_id":"...","instruction":"..."}}
{"type":"message.delta","payload":{"message_id":"...","text":"..."}}
{"type":"work_record.committed","payload":{"revision":{"kind":"sql","version":1}}}
{"type":"run.finished","payload":{"status":"pending","sql_version":1}}
```

需要人工介入时，`run.finished.status` 为 `pending`，结果中携带 `checkpoint`（`coder_clarification` 或 `coder_plan_review`）；经 `coder resume --request` 提交答复或审核意见后，运行继续。

## Web 界面

Web 界面与 CLI 共用同一套 SDK，桥接进程经 SDK 与工作区存储同核心交互。

前置条件：仓库根目录已存在语义文件（快速开始第 4 步生成的 `semantic.yaml`），新建会话时从中解析可用的数据主题；运行环境需 Node.js 18 或更高版本。

```bash
# 终端一：在已激活 .venv 的终端中启动桥接（常驻，前台运行）
cd web
pip install -e ..                 # 未安装可编辑包时执行
python server/bridge.py --config ../coder.yaml --port 8777

# 终端二：启动前端开发服务器（已代理 /ask 至 8777）
cd web && npm install && npm run dev      # http://127.0.0.1:5173

# 或构建后由桥接直接托管，无需终端二
cd web && npm run build                   # http://127.0.0.1:8777
```

界面提供 SQL 编辑与格式化、对话式生成与修改、澄清卡片、计划审核、版本历史与恢复、只读结果表格、差异复核、会话列表与创建（“数据主题”对应配置中的数据库）。

## 常见问题

- **是否向托管服务发送库结构或查询结果？** 不会。系统本地运行，唯一出站请求指向使用者配置的模型端点。
- **数据库连接是否会写入数据？** 不会。执行链路仅允许只读查询，调试与验证均受行数与超时约束。
- **模型返回无法解析的决策时如何处理？** 先做本地结构修复（去多余括号、取首个完整对象、补齐缺失括号）；仍失败则携带原文与解析错误发起一次结构修复请求，只允许修正结构、不得改写内容。
- **是否必须使用规划模式？** 不必。普通模式直接产出 SQL；规划模式适用于结构复杂或需事先确认口径的场景。
- **多个数据库如何区分？** 以 `source_id` 区分，`databases` 的键名须与之一致；会话在创建时绑定其中之一，后续不跨库切换。

<br />

## 开发与验证

```bash
# 后端自检（示例）
python reports/json_decision_repair_check_20261122.py

# 前端与桥接（分两个终端）
cd web && python server/bridge.py --config ../coder.yaml --port 8777
cd web && npm install && npm run dev
```

| 路径                         | 用途               |
| -------------------------- | ---------------- |
| `src/sql_coder/cli.py`     | 命令行定义与分发         |
| `src/sql_coder/runtime.py` | 会话、运行、版本、导出、调试   |
| `src/sql_coder/core/`      | 规划、策略、工具、历史与记忆钩子 |
| `web/server/bridge.py`     | HTTP 桥接与事件转发     |
