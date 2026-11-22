# SQL Coder CLI 安装与使用说明

适用版本：`sql-coder-cli 0.2.0`。更新日期：2026-11-19。记忆、正式约束及旧工作区迁移详见 [记忆模块实现记录](memory_module_implementation_20261118.md)。

本轮 0.2.0 为源码交付，未生成新版 wheel；下列 0.1.2 wheel 安装示例保留为历史，旧包不包含本轮记忆改动（含按聊天窗口隔离的每日记忆与 `memory show --supports`）。新版 `--record`、`memory --id`、`chat --window` 等命令适用于 0.2.0 源码。

SQL Coder 是独立运行的 SQL 开发工具，提供 CLI 和 Python SDK，支持数据库语义扫描、自然语言生成／修改 SQL、澄清与计划确认、CTE 分段调试、版本历史和本地记忆。本版没有前端，也没有需要启动的 HTTP 服务。

用户提供自己的数据库、LLM 和工作目录。运行时不连接我方 AskSQL 服务；配置公网 LLM 时仍会访问用户指定的模型服务。

**默认安装无需额外部署数据库服务。** 程序自身的会话、版本历史和记忆索引使用 Python 自带的 SQLite。`[mysql]` 和 `[postgresql]` 分别选装 PyMySQL 和 psycopg2 驱动，用于连接用户已有的业务库，不会安装数据库服务。

## 1. 安装前准备

| 项目 | 要求 |
| --- | --- |
| Python | 3.11 或以上；当前验证环境为 Windows / Python 3.12.5 |
| 程序自身存储 | 使用 Python 自带的 SQLite，无需单独安装数据库 |
| 用户业务数据库 | 当前可连接 SQLite、已有的 MySQL 8.0+ 或 PostgreSQL；后两者按需选装 Python 驱动 |
| LLM | 生成／修改 SQL 时需要兼容 Chat Completions 的服务，支持 SSE 流式响应和 JSON object 输出 |
| 目录权限 | 用户可写的配置、语义文件和 workspace 目录；后台程序使用自己的运行账号 |
| 网络 | 安装依赖时需要可用的软件包源，或提前准备离线 wheel；运行时需能访问配置的数据库和 LLM |

scan 的语义构建、列出 SQL 片段和执行已有只读 SQL 调试均不调用 LLM。0.1.2 的 scan 按源程序默认取样 2000 行；显式 --sample-rows 0 才只读结构和注释。--enrich 不属于源链路，当前会明确报参数错误。

当前版本已完成 Windows / SQLite 与模型 HTTP 协议桩验证：记忆模块自检 20 项全部通过，独立集成 11 项中 10 项通过（1 项 HTTP 流协议桩用例为既有基线失败，见第 11 节）；Linux、真实 PostgreSQL 和真实模型效果尚未完成实测。下方 Linux 步骤是安装方法，不代表已完成该平台验收。MySQL 8.0.39 已在本机临时实例验证，SQL Server、Oracle 当前尚不支持；MySQL 5.7／MariaDB 不在本轮支持范围。

## 2. 使用 wheel 安装（部署推荐）

当前本机构建包位于：

```text
C:/Users/dell/PycharmProjects/sql-coder-cli/reports/dist/sql_coder_cli-0.1.2-py3-none-any.whl
```

可以把该文件复制到部署机器。wheel 不包含本项目 examples，使用第 4 节的完整配置即可；不需要安装或复制原 AskSQL 工程。基础依赖由 pip 一并安装，wheel 文件本身不包含所有依赖。

### 2.1 Windows / PowerShell

在 PowerShell 执行；以下命令把运行目录设为 `C:/sql-coder`：

```powershell
New-Item -ItemType Directory -Force C:/sql-coder | Out-Null
Set-Location C:/sql-coder
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install "C:/Users/dell/PycharmProjects/sql-coder-cli/reports/dist/sql_coder_cli-0.1.2-py3-none-any.whl"
$env:Path = "$(Resolve-Path ./.venv/Scripts);$env:Path"
python --version
coder --version
coder --help
```

`py -3.12` 选择 Python 3.12；如已安装其他符合要求的 Python，请使用对应版本或 `python -m venv .venv`。若 wheel 已复制到其他位置，替换安装命令中的文件路径。

仅在需要连接已有 PostgreSQL 业务库时，选装 Python 驱动，替换上面的 pip install 命令；无需安装 PostgreSQL 服务：

```powershell
.\.venv\Scripts\python.exe -m pip install "C:/Users/dell/PycharmProjects/sql-coder-cli/reports/dist/sql_coder_cli-0.1.2-py3-none-any.whl[postgresql]"
```

PATH 调整只影响当前终端，不需要修改系统配置或 PowerShell 执行策略。新开终端后，重新进入运行目录并设置 PATH；也可以始终使用：

```powershell
C:/sql-coder/.venv/Scripts/python.exe -m sql_coder --help
```

### 2.2 Linux / Bash

先将 wheel 复制到有写权限的运行目录；以下以 `$HOME/sql-coder` 为例：

```bash
mkdir -p "$HOME/sql-coder"
cd "$HOME/sql-coder"
# 将 sql_coder_cli-0.1.2-py3-none-any.whl 放到当前目录后继续
python3 --version
python3 -m venv .venv
./.venv/bin/python -m pip install './sql_coder_cli-0.1.2-py3-none-any.whl'
export PATH="$PWD/.venv/bin:$PATH"
coder --version
coder --help
```

`python3` 必须为 3.11 或以上。若系统提示缺少 venv 或 pip，先按部署机器所用发行版安装相应 Python 组件。

仅在需要连接已有 PostgreSQL 业务库时，使用下列命令选装 Python 驱动；无需安装 PostgreSQL 服务：

```bash
./.venv/bin/python -m pip install './sql_coder_cli-0.1.2-py3-none-any.whl[postgresql]'
```

无需激活虚拟环境的完整调用形式：

```bash
"$HOME/sql-coder/.venv/bin/python" -m sql_coder --help
```

### 2.3 MySQL 业务库：选装 Python 驱动

连接用户已有的 MySQL 8.0+ 业务库时，在前面的安装命令中给 wheel 文件名加 `[mysql]`。基础安装保持不变，不安装 MySQL 服务。

Windows（使用已有虚拟环境）：

```powershell
python -m pip install "C:/Users/dell/PycharmProjects/sql-coder-cli/reports/dist/sql_coder_cli-0.1.2-py3-none-any.whl[mysql]"
```

Linux（wheel 位于当前目录）：

```bash
python -m pip install './sql_coder_cli-0.1.2-py3-none-any.whl[mysql]'
```

源码开发可用 `python -m pip install -e ".[mysql]"`，或 `uv sync --extra mysql` 后通过 `uv run --extra mysql coder ...` 调用。`[mysql]` 包含现代 MySQL 密码认证所需的 RSA 依赖。

### 2.4 无外网安装（按需）

在与目标机器操作系统、CPU 架构和 Python 版本一致的联网环境，收集依赖：

```bash
python -m pip download --dest wheelhouse --only-binary=:all: './sql_coder_cli-0.1.2-py3-none-any.whl'
```

将原始 sql-coder wheel 和 wheelhouse 一起复制到目标机器，再用目标虚拟环境执行：

```bash
python -m pip install --no-index --find-links ./wheelhouse './sql_coder_cli-0.1.2-py3-none-any.whl'
```

默认命令只安装基础依赖。如目标需要连接已有 PostgreSQL 业务库，两条命令中的 wheel 文件名后均加 `[postgresql]`；MySQL 则均加 `[mysql]`，同时收集并安装可选驱动。不要直接把 Windows 收集的原生驱动包用于 Linux。

## 3. 从源码安装（开发使用）

源码目录：`C:/Users/dell/PycharmProjects/sql-coder-cli`。源码运行不依赖旁边的原 AskSQL 工程。

Windows：

```powershell
Set-Location C:/Users/dell/PycharmProjects/sql-coder-cli
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m sql_coder --version
```

Linux：在已复制的独立项目根目录执行：

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install -e .
./.venv/bin/python -m sql_coder --version
```

以上默认仅安装基础依赖。需要连接已有 PostgreSQL 业务库时，改用 `python -m pip install -e ".[postgresql]"` 选装驱动。开发机已有可用 `.venv` 时直接使用，无需重新创建。若使用 uv，可在项目根目录使用 `uv sync`，需要 PostgreSQL 时执行 `uv sync --extra postgresql`；随后用 `uv run coder --help`；需要 PostgreSQL 的调用带上 `uv run --extra postgresql coder ...`。

## 4. 创建用户配置

以下命令默认已经按第 2 节设置当前终端 PATH，`python` 和 `coder` 来自该虚拟环境。

建议将运行文件按以下结构保存，目录名称可自行调整：

```text
sql-coder/
  .venv/
  runtime.private.yaml       数据库、模型、记忆与运行配置
  demo.sqlite                本节示例使用的 SQLite 库
  semantic.yaml              scan 自动生成
  demo.sql                   需要调试的 SQL
  workspace/                 首次运行任务时自动创建
```

### 4.1 SQLite 完整配置

在运行目录新建 UTF-8 文件 `runtime.private.yaml`：

```yaml
version: 1

database:
  source_id: demo
  dialect: sqlite
  driver: sqlite3
  path: ./demo.sqlite
  connect_timeout_seconds: 10
  statement_timeout_seconds: 30

llm:
  protocol: chat_completions
  base_url: http://127.0.0.1:8000/v1
  model: your-model
  api_key_env: CODER_LLM_API_KEY
  timeout_seconds: 120

runtime:
  workspace: ./workspace
  language: chinese
  mode: ordinary
  coding_profile: general

memory:
  enabled: true
  project_id: demo
  actor_id: local-user
  timezone: Asia/Shanghai

data_access:
  sampling_enabled: false
  max_rows: 100
  max_result_bytes: 1048576

scan:
  reader:
    sample_size: 2000
  generator:
    language: chinese
    model_name: demo
    model_ai_name: 演示业务库
    model_description: 订单分析
  knowledge: {}
```

SQLite 库必须已存在；CLI 使用只读方式连接业务库，不会替用户创建业务库。第 5 节提供单独创建演示库的命令。

`base_url` 填服务的 API 基础地址，例如 `https://your-host/v1`，不要填完整 `/chat/completions` 地址，程序会补上该路径。`model` 填服务实际提供的模型 ID。scan 和已有 SQL 调试不会访问上面占位的模型地址。

### 4.2 MySQL 配置（可选）

将第 4.1 节的 database 段替换如下，其余 memory／runtime／LLM 配置保留。database 是需要查询取数的业务库，本地 memory 仍自动保存在 runtime.workspace。

```yaml
database:
  source_id: sales-mysql
  dialect: mysql
  driver: pymysql
  host: 192.168.1.100
  port: 3306
  database: sales
  username: coder_reader
  password_env: CODER_DB_PASSWORD
  charset: utf8mb4
  connect_timeout_seconds: 10
  statement_timeout_seconds: 30
```

密码按下节的环境变量方式提供。源码用户也可复制 `examples/runtime.mysql.example.yaml`。默认只扫描 database 指定的库；要指定多个授权库，可配置 schemas 列表。用户账号需具有目标库的 SELECT、SHOW VIEW 权限；无需为了取消自己的查询而授予管理其他用户连接的权限。

```bash
coder scan --config runtime.private.yaml --output semantic.mysql.yaml
coder scan --config runtime.private.yaml --output semantic.mysql.sampled.yaml --sample-rows 2000
coder run "统计本月销售额" --config runtime.private.yaml --semantic semantic.mysql.yaml
```

MySQL CTE 调试需要 8.0+。SQL 参数文件使用 PyMySQL 占位符，例如 SQL 中 `WHERE id = %(order_id)s` 对应 JSON `{"order_id": 1}`，通过 `debug --params params.json` 传入。带参数的 preview 保留源 SQL，执行前才由驱动转义并校验只读。

按服务器要求可配置 ssl_ca、ssl_cert、ssl_key 文件路径以及 ssl_verify_cert、ssl_verify_identity；相对路径以配置文件目录为准。

### 4.3 PostgreSQL 配置（可选）

仅适用于用户已经有 PostgreSQL 业务库，并已按第 2／3 节选装 Python 驱动的情况；其他用户跳过本节。保留其余配置，仅将 database 段替换为：

```yaml
database:
  source_id: sales
  dialect: postgresql
  driver: psycopg2
  host: 127.0.0.1
  port: 5432
  database: sales
  username: coder_reader
  password_env: CODER_DB_PASSWORD
  schemas: [public]
  connect_timeout_seconds: 10
  statement_timeout_seconds: 30
```

使用用户自己的只读数据库账号，确保该账号有目标 schema 和表的访问权限。已有 SQLite 演示 YAML 不能直接与 PostgreSQL 配置混用，请对目标库重新 scan。`source_id` 是稳定的数据源标识，恢复原会话时不要随意更换。

### 4.4 设置密钥

Windows / PowerShell：

```powershell
$env:CODER_LLM_API_KEY = "替换为自己的模型密钥"
$env:CODER_DB_PASSWORD = "替换为自己的数据库密码"
```

Linux / Bash：

```bash
export CODER_LLM_API_KEY='替换为自己的模型密钥'
export CODER_DB_PASSWORD='替换为自己的数据库密码'
```

SQLite 不需要数据库密码。上述变量仅在当前终端及其子进程生效；服务、计划任务和其他后台进程须在自己的运行账号／启动环境中设置。

模型密钥也可通过配置 `api_key_file` 读取；数据库密码可通过 `password_file` 读取。同一密钥的直接值、`_env`、`_file` 三种方式只能选择一种。即使模型服务不校验密钥，当前客户端仍要求提供 api_key 配置并发送 Bearer 请求头，可使用该服务接受的占位值。

### 4.5 路径与身份

- 配置中的相对路径，以该配置文件所在目录为准。
- CLI 的 `--semantic`、`--output`、`--request` 等文件参数，以当前工作目录为准。
- JSON 请求里的 semantic_file、output.sql_file 等相对路径，以 workspace 为准；首次接入建议写绝对路径。
- `project_id`、`actor_id` 和 `source_id` 共同限定记忆范围；后端应填写真实项目及使用者标识。
- 配置文件没有固定文件名，可用 `--config FILE` 指定，也可通过环境变量 `CODER_CONFIG` 提供路径。

抽取参数全部放在配置层，无需增加 CLI 命令：`scan.reader` 设置采样及范围，`scan.generator` 设置语言和主题，`scan.knowledge` 覆盖原 12 组配置。完整示例位于源码包的 `examples/runtime.scan.full.example.yaml`；各项启用状态见 [参数迁移说明](semantic_extraction_migration_20261116.md)。

## 5. 首次验证：无需 LLM

以下示例使用第 4.1 节配置，在运行目录执行。使用新演示库文件；创建命令不用于已有业务库，重复执行会因表已存在而报错。

### 5.1 创建演示 SQLite 数据库

Windows / Linux 均可在虚拟环境中执行：

```bash
python -c "import sqlite3; db=sqlite3.connect('demo.sqlite'); db.executescript('CREATE TABLE orders(id INTEGER PRIMARY KEY, amount NUMERIC, created_at DATE); INSERT INTO orders VALUES(1,100,CURRENT_DATE),(2,50,CURRENT_DATE);'); db.commit(); db.close()"
```

### 5.2 自动生成语义 YAML

```bash
coder scan --config runtime.private.yaml --output semantic.yaml
```

预期回执中 `status` 为 `completed`，`tables` 为 `1`，当前目录出现 `semantic.yaml`，其中包含 `semantic_model.tables.main.orders`。

scan 自动执行“读表 → read_with_samples → generate_knowledge → 内存 DD → convert_dd_to_yaml”。默认读取 2000 行样本并按源条件执行字符列 DISTINCT，不调用模型；已有输出文件不会静默覆盖。需要重新生成时明确使用：

```bash
coder scan --config runtime.private.yaml --output semantic.yaml --overwrite
```

需要样本观测时：

```bash
coder scan --config runtime.private.yaml --output semantic.sampled.yaml --sample-rows 2000
```

`--sample-rows` 优先于 `scan.reader.sample_size`，显式 0 可关闭配置采样。本版 --enrich 不可用，避免在原导出结构中追加 suggestions；语义与枚举由原 generate_knowledge 得出。

### 5.3 验证 CTE 分段调试

新建 `demo.sql`，内容如下：

```sql
WITH order_totals AS (
    SELECT SUM(amount) AS total
    FROM main.orders
)
SELECT total FROM order_totals;
```

依次执行：

```bash
coder debug --sql-file demo.sql --list-segments
coder debug --config runtime.private.yaml --sql-file demo.sql --cte order_totals --preview
coder debug --config runtime.private.yaml --sql-file demo.sql --cte order_totals
```

第一个命令仅解析文件，不连接数据库。第二个命令预览实际调试 SQL，第三个命令只读执行；使用上面演示数据时，结果列 total 为 `150`。调试证据保存在 workspace。这里没有模型调用。

## 6. 接入模型并开始使用

完成模型地址、模型 ID 和密钥配置后执行：

```bash
coder chat --config runtime.private.yaml --semantic semantic.yaml --window 订单分析
```

`--window` 必填，填你自己起的窗口名称，例如“订单分析”。程序按名称检索已有窗口：检索到就进入原对话；没有检索到则用 `--semantic` 新建，新窗口沿用这个名称。窗口名称唯一，同名不会被新建出第二个窗口。chat 打印的 `订单分析_a1b2c3` 是内部窗口标识，仅供排查，日常继续用名称即可：

```bash
coder chat --config runtime.private.yaml --window 订单分析
```

再次用同一名称进入会恢复原对话；此时命令里即使带了 `--semantic` 也会被忽略并给出提示。名称不存在又没给 `--semantic` 时直接报错，要求补充 `--semantic` 新建。

输入“统计订单总金额”。chat 支持交互澄清；需要计划模式时加 `--mode plan`，计划确认使用 `:approve`；`:quit` 或 EOF 退出。每个聊天窗口对应唯一会话；退出后再次进入同一窗口，会先继续未完成的澄清或计划确认。

后台或后端调用使用 run；run 与 chat 使用同一套 `--window` 语义，`--window` 必填，名称命中则在原窗口继续，未命中时配 `--semantic` 新建：

```bash
coder run "统计订单总金额" --config runtime.private.yaml --semantic semantic.yaml --window 订单分析 --format jsonl
coder run "继续按付款日期统计" --config runtime.private.yaml --window 订单分析 --format jsonl
```

窗口名称唯一，不允许用同一名称再建一个窗口；想开新对话请换一个名称。run 不再接受 `--session`：按名称就能定位到唯一会话，需要精确指定时请在 `--request` 的 JSON 里写 `session_id`。

run 不等待终端输入。需要用户确认时返回 pending 和 checkpoint，调用方保存 session_id、operation_id、checkpoint.hook_id 等回执。JSONL 是一行一个事件／结果对象，最终结果包装为 `{"type":"result","result":...}`。

例如需要手工澄清时，新建 `resume.request.json`，用实际回执中的 ID 和问题替换示例值：

```json
{
  "submission_id": "answer-001",
  "session_id": "session_from_result",
  "checkpoint_id": "hook_from_result",
  "action": "answer",
  "answers": [
    {"question_id": "question_from_checkpoint", "answer_type": "manual", "text": "按付款日期统计，剔除退款"}
  ]
}
```

```bash
coder resume --config runtime.private.yaml --request resume.request.json --format jsonl
```

上例适用于澄清，不是计划批准请求。每次新的确认使用新的 submission_id；同一次提交重投沿用相同 ID。

查看状态、历史和导出结果：

```bash
coder status --workspace ./workspace --session SESSION_ID
coder history --workspace ./workspace --session SESSION_ID
coder export --workspace ./workspace --record RECORD_ID --output result.sql
```

将 SESSION_ID、RECORD_ID 替换为回执中的实际值；导出 SQL 选择 work_records 中对应的 SQL 记录。--artifact 仅导出用户明确确认的正式口径或约束。生成／修改 SQL 默认不代表已经执行业务写入，debug 只支持只读查询。

## 7. 当前命令速查

命令选项用 `coder <命令> --help` 查看；子命令参数写在命令之后。

| 命令 | 使用场景 |
| --- | --- |
| scan | 从用户数据库自动生成语义 YAML |
| chat | 终端交互开发；`--window` 必填，填窗口名称：已存在则恢复原对话，不存在时配 `--semantic` 新建 |
| run | 单次任务，供脚本和后端调用；`--window` 必填，同上按名称续用或新建，不再接受 `--session` |
| resume | 提交澄清、计划确认或继续已有任务 |
| status | 查看会话、运行状态和持久事件 |
| cancel | 请求取消指定 run |
| debug | 列出／预览／执行 CTE、UNION 分支或主查询 |
| history | 查看 SQL／Plan 历史版本 |
| restore | 将历史版本恢复为新版本 |
| import | 向已有会话导入 SQL 或语义文件 |
| export | 将已有 artifact 导出为用户文件 |
| recover | 显式补写已提交产物或重建记忆索引 |
| memory show | 查询确认记录、业务口径和版本；--supports 查看指定版本的支撑来源 |
| memory forget | 遗忘指定记忆；当前不等于完整擦除历史审计 |

当前没有 `coder init`、`coder config check`、`coder serve` 或 MCP 启动命令。

## 8. 后台与服务器调用

程序不安装系统服务，也没有必须常驻的后台进程。现有后端或调度程序直接启动 CLI，使用虚拟环境 Python、绝对配置路径和独立 workspace。

Windows 示例：

```powershell
& C:/sql-coder/.venv/Scripts/python.exe -m sql_coder run "统计订单总金额" --config C:/sql-coder/runtime.private.yaml --semantic C:/sql-coder/semantic.yaml --workspace C:/sql-coder/workspace --format jsonl
```

Linux 示例（路径按实际部署位置替换）：

```bash
/srv/sql-coder/.venv/bin/python -m sql_coder run '统计订单总金额' --config /srv/sql-coder/runtime.private.yaml --semantic /srv/sql-coder/semantic.yaml --workspace /srv/sql-coder/workspace --format jsonl
```

后台进程需捕获 stdout 读取结果，另存 stderr 的错误和 traceback。同一会话已有任务执行时，不要并行修改该会话；相同提交重投用 request_id／submission_id 对应已有回执。

workspace 自动保存状态库、SQL／Plan 版本、长期记忆 artifact 与每日操作 MD。每日操作按聊天窗口分目录保存为 `daily/<窗口标识>/YYYY/MM/<日期>.md`；长期记忆仍跨窗口共享，条目中的 `origin_window_id` 标识来源窗口。部署升级时保留整个 workspace，不要只复制 SQL 文件。备份前停止写入该 workspace 的任务，再备份完整目录及用户配置。

| 退出码 | 含义 |
| --- | --- |
| 0 | 操作完成 |
| 1 | 未预料异常或已有失败回执 |
| 2 | 参数、配置、引用或契约错误 |
| 3 | 需要澄清／批准，或已有提交仍在运行；按 status 判断 |
| 4 | 已包装的模型／数据库适配错误 |
| 5 | 文件／系统 I/O 错误或明确 partial |
| 130 | 用户取消 |

底层未包装异常仍可能返回 1，不要只根据退出码 4 判断数据库是否失败。cancel 的 requested 仅表示已提交取消请求；memory forget 当前可能返回 partial／退出 5，历史原始审计和外部副本不会因此全部删除。普通业务报错不会自动重试、切换模型或降级生成物理 YAML。

## 9. 常见安装与配置问题

| 现象 | 处理方式 |
| --- | --- |
| 找不到 coder 命令 | 使用虚拟环境的完整 Python 路径加 `-m sql_coder`，或按第 2 节设置当前终端 PATH |
| No module named sql_coder | 检查执行 Python 与安装 pip 是否属于同一个虚拟环境 |
| No module named pymysql | 安装带 `[mysql]` 的 wheel 或源码可选依赖 |
| No module named psycopg2 | 安装带 `[postgresql]` 的 wheel 或源码可选依赖 |
| 缺少 CODER_LLM_API_KEY／CODER_DB_PASSWORD | 在启动该进程的环境中设置对应变量；后台账号不会自动继承另一个终端的变量 |
| SQLite 无法打开 | 检查配置文件相对路径、库文件是否存在以及运行账号的访问权限 |
| 模型 401／404 或流协议报错 | 核对密钥、base_url、模型 ID，以及服务是否支持当前 Chat Completions 流式和 JSON 输出协议 |
| 输出文件已存在 | 换输出文件名，或确认后显式指定 --overwrite |
| Semantic source_id／database_type 冲突 | 使用与数据库配置匹配的语义 YAML；不要将另一个数据源的 YAML 用于当前会话 |
| 扫描提示硬链接不受支持 | 当前不覆盖导出使用同目录硬链接发布，改用支持该操作的本地文件系统 |
| 同会话锁冲突 | 等原任务结束；需要取消时先提交 cancel，再用 status 核实 |
| chat 提示 the following arguments are required: --window | chat 的 --window 必填；恢复或新建窗口都写 --window <窗口名称>，新建时同时给 --semantic |
| 窗口不存在 | 名称未检索到；要新建该名称的窗口，补充 --semantic |
| --semantic 被忽略 | 该窗口名称已存在，程序优先恢复原对话；确需新窗口请换一个名称 |
| Window name already exists | 窗口名称唯一，不能用同名再建新窗口；续用请直接传 --window，开新对话请换名称 |
| 窗口名称被拒绝 | 名称不能包含目录分隔符或控制字符，且不超过 120 字节；换一个更短的名称 |

## 10. 更新与卸载

停止相关任务、备份配置和 workspace 后，用同一个虚拟环境安装新 wheel：

```bash
python -m pip install --upgrade --force-reinstall './新版本wheel文件名.whl'
coder --version
```

将占位文件名替换成收到的新 wheel；需要连接已有 PostgreSQL 业务库时，在文件名后附加 `[postgresql]` 以保留可选驱动依赖；MySQL 连接则使用 `[mysql]`。当前没有自动工作区格式升级，遇到不支持的版本会直接报错。

卸载程序：

```bash
python -m pip uninstall sql-coder-cli
```

pip 卸载不会删除用户配置、业务数据库和 workspace；是否删除这些用户文件由用户另行决定。

## 11. 开发文档入口

源码项目目录为 `C:/Users/dell/PycharmProjects/sql-coder-cli`。仅持有 wheel 的部署用户无需这些文档也可按上文安装。

- [开发与 SDK 使用](getting_started_20261116.md)
- [完整语义抽取参数、默认值与已知限制](semantic_extraction_migration_20261116.md)
- [当前实现与验收范围](implementation_status_20261116.md)
- [CLI 指令与约束契约](sql_coder_cli_contract_and_constraints_20261114.md)

2026-11-16 的 20 个回归用例结果保存在源码项目的 `reports/verification_output/integration_20261116.txt`。本安装说明基于当前代码、wheel 和 CLI help 核对；不以安装成功替代生产数据库及真实业务验收。

2026-11-17 已使用隔离安装的 wheel 按本文执行演示库创建、版本检查、scan、片段列表、CTE 预览和实际调试，共 6 条命令通过，total 为预期的 150。验证记录位于 `reports/verification_output/installation_readme_20261117.json`；本次未重跑完整回归或连接真实 LLM。

MySQL 支持于 0.1.1 加入，变更与真实 MySQL 验证范围见 [MySQL 接入记录](mysql_support_20261117.md)。此前 0.1.0 的验证记录保留为历史，不包含 MySQL。

0.1.2 按用户确认恢复源程序等价输出：joins／terms／rules 使用空默认，删除此前增加的 YAML 元数据；详见 [等价迁移说明](yaml_source_equivalence_20261117.md)。此前回归记录保留为历史，当前结果见 integration_equivalence_wheel_20261117.txt。

历史 0.1.2 隔离安装包完成 31 个用例（无跳过），含真实 MySQL 和源程序等价对照。0.2.0 源码本轮回归为 50 项：43 通过、7 项真实 MySQL 跳过；这不等于新版安装包或真实模型效果已验收。

2026-11-19 聊天窗口记忆隔离改造后的自检：记忆模块 20 项全部通过；独立集成 11 项中 10 项通过，失败项为既有 HTTP 流协议桩用例。记录位于 `reports/verification_output/window_isolation_20261119.txt`。
