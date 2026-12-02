# SQL Coder

**本地运行的 SQL 开发智能体**

本地优先的 Text-to-SQL 智能体：把自然语言问题转化为可审阅、可执行、可追溯的 SQL。从数据库自动生成 OSI 语义层，先出计划再写 SQL，定义不清时提问而不是臆测。命令行与 Web 界面 · MySQL · 任意兼容 OpenAI 协议的模型。

![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square) ![Vue](https://img.shields.io/badge/vue-3.5-42b883?style=flat-square) ![Databases](https://img.shields.io/badge/databases-MySQL-4479A1?style=flat-square) ![No hosted service](https://img.shields.io/badge/hosted%20service-none-22c55e?style=flat-square)

<sub>Topics: text-to-sql · nl2sql · text2sql · natural-language-to-sql · sql · sql-generator · sql-agent · sql-debugger · sql-debugger-harness · ai-agent · llm · semantic-layer · mysql · data-analysis · cli · python · openai · deepseek · self-hosted · vue</sub>

**[用本地 agent 安装](#用本地-agent-安装)** · **[快速开始](#快速开始)** · **[Web 界面](#web-界面)** · **[Web 界面使用说明](web/docs/web-interface-guide.zh-CN.md)** · **[模型接入](#模型接入url协议与填写范本)** · **[命令参考](#命令参考)** · **[事件模型](#事件模型)** · **[常见问题](#常见问题)**

English version: [README.md](README.md)

***

每次运行都留存查询计划、澄清答复与调试证据，使产出可追溯、可复现。命令行接口与 Python SDK 共用同一套核心，仓库另附一套经本地桥接对接该核心的 Web 界面，两者行为一致。

> [!NOTE]
> 系统完全本地运行，不依赖第三方托管服务。除配置中声明的模型端点与数据库外，不产生其他出站请求。

## 用本地 agent 安装

下面这段文字是给本地编码 agent 的完整指令。复制到 Claude Code、Codex、Cursor、WorkBuddy 或任何能执行 shell 命令的 agent 中运行即可，不需要再补充上下文——仓库地址、解释器版本、`[mysql]` 依赖与验证方式都写在里面。

```text
在本机安装 SQL Coder CLI 并验证安装。

1. 克隆 https://github.com/AskSqlAI/asksql_coding_assistant.git 并进入该目录。
2. 用 Python 3.11 或更高版本在 .venv 下创建虚拟环境，并激活它。
3. 执行：pip install -e ".[mysql]"
4. 执行：coder --version
   应输出 sql-coder-cli 0.2.0。若入口脚本不在 PATH，改用
   .venv/bin/python -m sql_coder --version（Windows 为 .venv\Scripts\python）。

约束：不要装进系统解释器；不要创建或修改运行配置；不要连接任何数据库；不要执行
coder scan 或 coder run。

完成后报告：虚拟环境路径、版本检查的原样输出，以及任何报错原文，不要转述或概括。
```

agent 执行到验证即止。配置模型端点与数据库是另一件事，见[快速开始](#快速开始)，或直接在 [Web 界面](#web-界面)中完成。

## 为什么需要它

通用对话式助手在数据任务上存在三类反复出现的问题：每轮重新探索库结构、自行发明指标口径、给出的数字与既有定义不一致。传统语义层要求持续人工维护，且难以吸收既有的业务知识。**SQL Coder** 以下列四项机制应对：

- **语义文件的自动检索与生成。** 直连目标数据库检索表结构、字段类型与取值分布，生成符合 OSI 标准的数据库语义文件；该文件以 YAML 落地，可按业务语境在本地修订（别名、同义词、权重、枚举取值），修订结果持续作为生成上下文。
- **SQL 的项目规划与澄清。** 规划模式先生成查询计划并交由人工审核，审核通过后方按计划编写 SQL；当指标口径、统计窗口或字段归属存在歧义时，系统主动发起结构化澄清，列出候选项与推荐项，而非依据假设直接产出。
- **SQL 的分步调试。** 整条语句、编辑器选区、指定 CTE 与 UNION 分支可分别执行，返回结果集、返回行数与耗时，并受行数、结果字节与超时约束；执行严格只读，调试证据以文件归档。
- **记忆模块。** 按项目沉淀业务口径、定义与查询约束，支持时间点回溯与版本查看；记忆在后续会话中作为上下文注入，使智能体对同一业务对象的理解随使用逐步收敛。

## CTE 级调试

多 CTE 查询的结果不对，并不能说明是哪一段算错了；把某个 CTE 复制到临时编辑器里试，输入列、行的重复度、过滤条件都已改变，复制出来的语句不再复现原问题。

SQL Coder 把一条语句解析为可寻址的分段，可就地执行其中任意一段。命令行与 Web 编辑器都支持三种粒度，界面中由选区决定：

| 粒度 | 界面上如何选择 | 命令行 |
| --- | --- | --- |
| 整条语句 | 不作选区 | `--main` |
| 单个完整 CTE | 选中一段完整的 CTE 定义 | `--cte <name>` |
| CTE 内的 SELECT 片段 | 只选中该 CTE 的 SELECT 主体 | `--range <行>:<列>-<行>:<列>` |
| 单个 UNION 分支 | — | `--branch <n>` |

执行 CTE 时，其传递依赖按顺序补成 `WITH` 前缀；执行片段时，此处之前声明的 CTE 全部补齐。两种方式都不改动语句本身，也都不会触及最终的查询。

```bash
coder debug --sql-file report.sql --semantic semantic.yaml --list-segments
coder debug --sql-file report.sql --semantic semantic.yaml --cte british
coder debug --sql-file report.sql --semantic semantic.yaml --main
```

`--list-segments` 给出每个分段的名称、字符区间与依赖列表，执行顺序是读出来的，不靠推断。三种粒度的返回互不相同，出错阶段因此可被定位：以 Formula 1 数据集上一个三层 CTE 的查询为例，`british` 这个 CTE 返回 100 行（触达行数上限）耗时 2.9 秒，`wins` 内部的 SELECT（把该 CTE 与 `f1.results` 关联）返回 21 行耗时 3.0 秒，整条语句返回最终的 10 行耗时 3.1 秒。

Web 编辑器可完成同样的三种调试，并保留证据：**执行的 SQL** 标签页给出实际下发的语句，片段调试时该语句以补齐后的 `WITH` 块开头，而不是假定上游存在。三种情形的界面与截图见 [Web 界面使用说明](web/docs/web-interface-guide.zh-CN.md) 第 6 节。

每个执行目标在运行前都按只读校验，并受行数、结果字节与超时限制约束。生成的 SQL、列名、数据行、耗时与是否截断一并归档，附一个可在评审中引用的证据 id。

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

**支持范围：** MySQL；模型侧为任意兼容 Chat Completions 的端点，已给出 OpenAI、DeepSeek、Kimi、豆包、MiniMax、Qwen、GLM、混元与小米 MiMo 的填写范本，自建网关同样可用。

## 快速开始

### 第 0 步：准备三样东西

| 需要           | 要求                         | 说明                                          |
| ------------ | -------------------------- | ------------------------------------------- |
| Python       | 3.11 或更高                   | `python --version` 查看。低版本装不上本项目             |
| 一个数据库        | MySQL                      | 已有数据库就准备一个**只读账号** |
| 一个模型 API Key | 兼容 OpenAI Chat Completions | 见第 3 步。最省事的是 DeepSeek，充几块钱即可开始              |

另需能访问模型端点与数据库的网络。其余数据（会话、版本、记忆）全部落在本地目录，不上传。

### 第 1 步：安装

如果还没拿到代码，先复制仓库再进入目录：

```bash
git clone <仓库地址> sql-coder-cli
cd sql-coder-cli
```

创建虚拟环境并安装（下面二选一；**没装 uv 就直接用方式 B**，不需要额外装什么）：

```bash
# 方式 A：使用 uv
uv venv
.venv\Scripts\activate              # Windows PowerShell / CMD
source .venv/bin/activate           # macOS / Linux
uv pip install -e ".[mysql]"

# 方式 B：使用 Python 自带 venv
python -m venv .venv
.venv\Scripts\activate              # Windows
source .venv/bin/activate           # macOS / Linux
pip install -e ".[mysql]"
```

括号里的 `mysql` 是数据库驱动，装错会影响连接：MySQL 用 `pymysql`。

**怎么确认这步成功了：**

```bash
coder --version        # 输出 sql-coder-cli 0.2.0
```

- 提示「coder 不是内部或外部命令」/「command not found」：虚拟环境没激活，或当前目录不是仓库根目录。
- 激活成功的标志是命令行提示符前出现 `(.venv)`。

### 安装完成后：两条使用路径

安装只解决依赖，不决定使用方式。两条路径共用同一套核心与同一份运行配置：第 2 至 5 步（只读账号、模型密钥、运行配置）为共同前置；完成之后，按下列路径继续。

**路径一：Web 界面（图形界面）**

适用于需要可视化核对库结构、逐轮修改 SQL、直接查看查询结果的场合。语义文件的生成、模型与连接的后续调整、工作区管理、对话式生成与 SQL 验证均在界面内完成，无需执行第 6 步的语义扫描命令。启动方式见 [Web 界面](#web-界面)，逐项操作与截图见 [Web 界面使用说明](web/docs/web-interface-guide.zh-CN.md)。

**路径二：命令行（CLI）**

适用于脚本化调用、批量执行与自动化集成。自第 6 步起以命令依次完成：生成语义文件、提出需求、验证 SQL。命令与参数清单见[命令参考](#命令参考)。

### 第 2 步：准备数据库只读账号

把下面五个值记在一边，第 5 步要用：**地址、端口、库名、账号与密码**。端口以实际为准（默认 3306，云上常被改）。

建议单独建一个只读账号，而不是用 root。MySQL：

```sql
CREATE USER 'coder_reader'@'%' IDENTIFIED BY '换成你的密码';
GRANT SELECT ON sales.* TO 'coder_reader'@'%';
```


**怎么确认这步成功了：** 用这个账号能连上并看到表。

```bash
mysql -h 127.0.0.1 -P 3306 -u coder_reader -p sales -e "show tables;"
```

### 第 3 步：拿到模型 API Key

以 DeepSeek 为例（其它厂商见[模型接入](#模型接入url协议与填写范本)）：

1. 打开 platform.deepseek.com 注册并登录；
2. 在「API keys」里创建密钥，复制 `sk-` 开头的那串（只显示一次）；
3. 新账号通常需要先充值少量余额，否则调用会报余额不足。

拿到后在第 5 步直接填进 `llm.api_key`，不需要设置环境变量。密钥是明文，别把 `coder.yaml` 提交到 git（该文件已在 `.gitignore` 里）。

### 第 4 步：创建配置文件

**走 Web 界面的话，这一步及第 5 至 8 步都可以跳过。** 桥接进程首次启动时会自己生成一份空配置（模型、连接、记忆都留空），这些值随后在界面里填写，见[第 9 步](#第-9-步在-web-界面中配置并使用)。下面这套流程是给命令行使用的。

`examples/runtime.example.yaml` 包含全部选项（带注释），命令行用法下复制一份改成自己的：

```bash
cp examples/runtime.example.yaml coder.yaml
```

- **放哪：** 放仓库根目录（与 README 同级）即可。文件名随意——`coder.yaml`、`runtime.private.yaml` 都在 `.gitignore` 里，不会被提交；命令里用 `--config` 指过去。本文统一用 `coder.yaml`，照抄命令即可。
- **只有一份模板：** `examples/runtime.example.yaml` 装下了全部配置——主流程用 MySQL + DeepSeek，多库布局见第 1 节的 1.1，换模型厂商（9 家 + 自建网关）见第 2 节的 2.1\~2.10。这些备用段落默认是注释状态，用哪段就把主流程里对应的段删掉再取消注释。
- **要改的只有 8 处：** 模板里用 `[REQUIRED]` 标出（库的标识 `source_id`、地址、端口、库名、账号、密码，以及模型的 `model`、`api_key`）。模型的 `provider` 一填，地址就跟着定了，`base_url` 只有自建网关才需要。
- **密码与密钥是明文：** 直接写在 `coder.yaml` 里，该文件已在 `.gitignore` 中，不会被提交。若你更习惯环境变量，可把 `password:`/`api_key:` 换成 `password_env:`/`api_key_env:` 再导出变量。
- **路径规则：** 配置文件里的相对路径（如 `runtime.workspace`）按**配置文件所在目录**解析；命令行参数（`--output`、`--semantic`、`--input`）按**你执行命令时所在目录**解析。模板写的是 `./content`，复制到根目录后正好是 `<仓库根>/content`。
- **`--request` 的 JSON 走另一套规则：** 其中的 `semantic_file`、`sql_file` 相对 `runtime.workspace` 解析，不是当前目录。

**命令写法（Windows 用户注意）：** 下文命令是 bash 风格。PowerShell 里续行用反引号 `` ` ``（不是 `\`），`cp` 换成 `Copy-Item`，`<...>` 换成真实值（尖括号在 PowerShell 里是保留符，直接粘贴会报语法错误）。

### 第 5 步：逐字段填写

打开 `coder.yaml`，模板里每一行都有注释。下面是要点，改完对照一遍。

**database 段（必填，指你要查的业务库）**

| 字段                          | 含义                      | 怎么填                                                                            |
| --------------------------- | ----------------------- | ------------------------------------------------------------------------------ |
| `source_id`                 | 这个库在本项目中的名字             | 自取，如 `sales-mysql`。会写进语义文件；改名后要重新 scan                                         |
| `dialect`                   | 数据库类型                   | `mysql`                                                                 |
| `driver`                    | 驱动                      | `pymysql`                                                               |
| `host`                      | 数据库地址                   | 本机 `127.0.0.1`；云数据库填控制台给的地址                                                    |
| `port`                      | 端口                      | `3306`；以实际为准                                                          |
| `database`                  | 库名                      | 填数据库/schema 名                                                                |
| `username`                  | 账号                      | 第 2 步建的只读账号                                                                    |
| `password`                  | 密码                      | 直接填这个账号的密码。也支持改用 `password_env: 变量名` 或 `password_file: ./db.pwd`（三选一，不要同时写）    |
| `charset`                   | 字符集（MySQL）              | 中文库用 `utf8mb4`                                                                 |
| `connect_timeout_seconds`   | 建连超时                    | 默认 10；跨公网可给 30                                                                 |
| `statement_timeout_seconds` | 单条查询时限                  | 默认 30；大库扫描可调大                                                                  |


**llm 段（必填，指模型端点）**

| 字段                | 含义        | 怎么填                                                                                                                                          |
| ----------------- | --------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| `provider`        | 厂商标识（可选）  | 决定厂商私有参数怎么传。`deepseek` / `openai` / `kimi` / `doubao` / `qwen` / `glm` / `minimax` / `hunyuan` / `xiaomi` / `generic`；不填则按地址和模型名自动判断         |
| `base_url`        | 模型服务地址（可选） | **可以不填。** 选已知 `provider` 时地址由预设给出；只有 `generic`（自建网关、vLLM、Ollama、one-api）才必须自己写。写的时候**不要带 `/chat/completions`**，程序会自己拼 |
| `model`           | 模型名       | 必须与账号下可用的模型完全一致，区分大小写                                                                                                                        |
| `api_key`         | 密钥        | 直接填 `sk-` 开头的密钥。也支持改用 `api_key_env: 变量名`（二选一）                                                                                                |
| `timeout_seconds` | 单次调用时长上限  | 默认 120；默认带思考的模型（MiniMax、GLM、混元）建议 180\~300                                                                                                   |
| `json_mode`       | 是否要求结构化输出 | 默认 `true`；个别网关不支持 `response_format: json_object` 时改成 `false`                                                                                 |

`provider` 也接受几个更常见的别名：`moonshot`（=kimi）、`ark`（=doubao）、`dashscope`（=qwen）、`zhipu`（=glm）、`tencent`（=hunyuan）、`mimo`（=xiaomi）、`openai_compatible`（=generic）。

本程序**不会主动开启厂商的深度思考**：`provider` 只影响两件事——DeepSeek 会被显式要求关闭思考，OpenAI 推理模型会改用 `developer` 角色；其余厂商按其默认行为执行，所以「同一个模型有时很慢」通常是它在默认思考。配置里没有开思考的开关。

`base_url` 是最容易填错的一处，9 家厂商的现成范本集中在[模型接入](#模型接入url协议与填写范本)；选 `provider` 的话这一行不用写，也就不存在填错。

**模型段也可以全部走环境变量。** 配置文件仍然负责数据库和工作区，下面四个变量覆盖 `llm` 段，共享的配置文件里就不必带密钥：

```bash
export CODER_LLM_PROVIDER=deepseek      # 厂商，地址自动生效
export CODER_LLM_MODEL=deepseek-v4-flash
export CODER_LLM_API_KEY=sk-...
# export CODER_LLM_BASE_URL=...         # 仅自建网关需要
```

指定了已知 `provider` 但又没给 `CODER_LLM_BASE_URL` 时，文件里遗留的旧地址会被丢弃——否则换了厂商地址还是上一家的，排查起来很隐蔽。

页面上的设置卡是同一套：选供应商、挑或直接输入模型、贴密钥；地址只在「Custom (OpenAI-compatible)」时出现。

**runtime / memory 段（必填，第一次可原样保留）**

| 字段                       | 含义     | 怎么填                                                           |
| ------------------------ | ------ | ------------------------------------------------------------- |
| `runtime.workspace`      | 运行产物目录 | 会话、版本、事件、记忆都写在这里，不存在会自动建。写 `./content` 即可                     |
| `runtime.language`       | 输出语言   | `chinese` / `english`                                         |
| `runtime.mode`           | 工作模式   | `ordinary` 直接产出 SQL；`plan` 先出查询计划、经你确认后再写                     |
| `runtime.coding_profile` | 编码侧重   | `general` 通用；`sp` 存储过程与复杂脚本                                   |
| `memory.enabled`         | 记忆开关   | 默认 `false`：不写入也不注入。需要累积业务口径时改为 `true`，或在设置页打开「记忆模式」                |
| `memory.project_id`      | 记忆分区   | 单库时可与 `source_id` 对齐；多库时用同一个项目名（如 `demo`），库之间由 `source_id` 区分 |
| `memory.actor_id`        | 操作者标识  | 自取，如 `local-user`                                             |
| `memory.timezone`        | 记忆时区   | 如 `Asia/Shanghai`                                             |

### 第 6 步：验证数据库（只连库，不调模型）

```bash
coder scan --config coder.yaml --output semantic.yaml
```

这一步只读数据库表结构与取值分布，**不调用模型**，因此它也是排查数据库配置的最佳手段——这一步过了，说明账号、地址、库名、驱动都没问题。

**怎么确认这步成功了：** 终端打印一段缩进 JSON（要单行加 `--format jsonl`），例如

```json
{"status": "completed", "output": "C:\\path\\to\\semantic.yaml", "tables": 12}
```

`tables` 大于 0 表示扫到了表；同时当前目录出现 `semantic.yaml`，用编辑器打开能看到 `semantic_model:` 下按表名分组的字段信息。

失败时按报错对号入座：`Access denied for user` 看第 2 步；`ModuleNotFoundError: No module named 'pymysql'` 说明第 1 步的 extras 没装。

语义文件已存在时加 `--overwrite`；只想扫某几张表可用 `--table orders --table customers`。

### 第 7 步：提出第一个问题

```bash
coder run "统计每个客户的订单总额，取前 10 名" --config coder.yaml --window orders --semantic semantic.yaml
```

`--window` 是会话窗口名（自取，一个窗口 = 一段连续对话）；`--semantic` 指向第 6 步生成的文件，只在**新建窗口**时使用。

**怎么确认这步成功了：** 输出 JSON 中（下面是节选）

```json
{"status": "completed", "session_id": "session_...", "run_id": "run_...", "sql_version": 1}
```

- `status` 为 `completed` 且 `sql_version` ≥ 1：SQL 已生成。
- 把 `session_id` 记下来，第 8 步要用。
- `run` 的输出不含 SQL 正文。想看写出来的 SQL：
  ```bash
  coder history --config coder.yaml --session <session_id> --version 1
  ```

**继续同一个话题**：再执行一次 `coder run "..." --config coder.yaml --window orders`（不要带 `--semantic`，带了会被忽略并提示）。窗口名可以重复用，重复即继续；换库才需要新窗口名——对已有窗口传别的库的语义文件会直接报 `Semantic file belongs to another database`。

如果 `status` 是 `pending`，说明模型需要你先决定（口径澄清，或 `plan` 模式下等待审核计划）。看当前待处理的问题：

```bash
coder status --config coder.yaml --session <session_id>
```

返回里的 `pending` 就是待处理的检查点，`pending.questions` 是问题列表（`plan` 模式则是 `pending.plan_version`）。想看事件流水要用 `--run`：

```bash
coder status --config coder.yaml --run <run_id> --events
```

最省事的处理方式是用交互模式，澄清问题会逐条在终端里问：

```bash
coder chat --config coder.yaml --window orders
```

脚本化场景则写一份答复文件，存成 `answer.json` 后提交：

```json
{
  "submission_id": "answer-1",
  "session_id": "<上一步的 session_id>",
  "checkpoint_id": "<pending.hook_id>",
  "action": "answer",
  "answers": [
    {"question_id": "<pending.questions[0].id>", "answer_type": "manual", "text": "按订单创建时间统计，只算已支付"}
  ]
}
```

```bash
coder resume --config coder.yaml --request answer.json
```

- `submission_id` 是本次提交的编号，自己起一个没重复过的即可（同一个编号重复提交不会重复执行）。
- `checkpoint_id` 必须等于 `pending.hook_id`，否则报 `Checkpoint changed or was consumed`。
- `answers` 必须覆盖**全部**问题（几个问题就几条），`question_id` 从 `pending.questions[].id` 抄，不要自己编。
- `plan` 模式的答复不是 `answer`：审核通过用 `{"action": "approve_plan", "plan_version": <pending.plan_version>, "submission_id": ..., "session_id": ..., "checkpoint_id": ...}`；要求改计划用 `"action": "revise_plan"` 并加 `"instruction": "改成按季度汇总"`。

### 第 8 步：验证 SQL 能真的执行

```bash
coder debug --config coder.yaml --session <session_id> --main
```

`--main` 表示执行整条 SQL；也可用 `--cte`、`--branch`、`--range` 单独跑某一段。返回的 `results` 列表里每项含 `columns`、`rows`、`returned`（行数）、`elapsed_ms`（耗时），行数受 `data_access.max_rows` 限制。

**怎么确认这步成功了：** `results` 里有列名与数据行，没有 error。整条链路到此跑通。

### 第 9 步：在 Web 界面中配置并使用

**不需要先写配置文件。** 启动桥接、打开页面，按下列顺序在界面内完成配置；逐项操作与界面截图见 [Web 界面使用说明](web/docs/web-interface-guide.zh-CN.md)。

1. **模型服务**：选择供应商，填写模型名与 API Key，点「测试连接」确认可用后保存。
2. **数据库连接**：添加只读账号，点「保存并生成语义文件」，语义文件写进 `content/semantic/`。
3. **记忆模式**：设置页底部的开关，默认关闭；需要累积业务口径时再打开。
4. **新建工作区**：数据主题选上一步生成的库，即可开始提问。

配置写入桥接启动时指定的文件（不指定则为仓库根目录的 `runtime.private.yaml`，首次启动自动生成，已在 `.gitignore` 中）。此后命令行与 Web 界面读写同一份文件，不存在两套配置。启动方式见 [Web 界面](#web-界面)。

### 常见错误排查

先看报错类型再动手：`ContractError`（配置写错）、`ModelError`（模型端点问题）、`DatabaseError`（数据库问题）。命令的退出码含义见[命令参考](#命令参考)。

| 报错或现象                                                          | 原因                                                                                                                    | 处理                                                                                   |
| -------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| `Provide --config or CODER_CONFIG`                             | 命令没带 `--config`                                                                                                       | 补上 `--config coder.yaml`，或设环境变量 `CODER_CONFIG`                                       |
| `KeyError: 'CODER_LLM_API_KEY'` / `'CODER_DB_PASSWORD'`        | 只有改用 `*_env` 写法时才会出现：环境变量没设、名字拼错，或换了新终端                                                                               | 对照 yaml 里的 `*_env` 值重新设置，`echo` 验证；或改回直接写 `password:` / `api_key:`                   |
| `Access denied` / HTTP 401，且凭据看着没填                             | 还在用模板里的占位值（`change-me`、`sk-replace-with-your-key`）                                                                    | 填真实密码与 Key                                                                           |
| `Missing llm configuration fields`                             | llm 段缺 `model`，或 `provider: generic` 却没写 `base_url`                                                     | 补上 `model`；自建网关再补 `base_url`                                                          |
| `Unsupported llm.provider`                                     | `provider` 不在支持列表                                                                                                     | 按报错里给出的 `supported` 列表改，或直接删掉该行                                                      |
| `runtime config version must be 1`                             | 文件头 `version` 不是 1                                                                                                    | 改成 `version: 1`                                                                      |
| HTTP 404，或 `model not found`                                   | `base_url` 多写了 `/chat/completions`、路径前缀不对（漏了 `compatible-mode`、填了 `/api/v1` 而非 `/api/paas/v4`），或 `model` 名不在账号下/拼写不一致 | 按[模型接入](#模型接入url协议与填写范本)的表格逐字核对地址与模型名                                                |
| HTTP 401 / `Authentication failed`                             | Key 错、复制不全、带了空格，或 Key 与服务地址不配套                                                                                        | 重新复制；小米按量付费 Key（`sk-`）与 Token Plan Key（`tp-`）必须与各自地址成套                               |
| `Configured LLM request failed: Connection error`              | 网络不通、代理拦截、地址不可达                                                                                                       | 先用 curl 测同一个地址；公司网络需配代理                                                              |
| `Configured LLM request deadline exceeded`                     | 模型响应慢于 `timeout_seconds`                                                                                              | 调大 `timeout_seconds`（默认带思考的模型给 300）                                                  |
| `ModuleNotFoundError: No module named 'pymysql'` | 装机时 extras 装错                                                                                                         | 重装：`pip install -e ".[mysql]"`                                                       |
| `Access denied for user`                                       | 账号密码错，或该账号没有从你的 IP 登录的权限                                                                                              | 核对账号；MySQL 注意 `'user'@'%'` 与 `'user'@'localhost'` 是不同授权                              |
| `Unknown database 'xxx'`                                       | 库名写错或不存在                                                                                                              | 以 `show databases;` 的结果为准                                                            |
| scan 成功但 `tables` 为 0（或语义文件 `semantic_model.tables` 为空）        | 账号没有 SELECT 权限，或扫错了 schema                                                                                            | 补授权，并确认扫的是对的 schema                                                              |
| `Choose a database`                                            | 配了多个库，但 scan 没指定                                                                                                      | 加 `--database <键名>`，键名是 `databases` 下的键、也就是 `source_id`（如 `dw`），不是 `database` 字段里的库名 |
| `Database key must equal its source_id`                        | 多库时 `databases` 的键名与内部 `source_id` 不一致                                                                                | 改成完全一致                                                                               |
| `Unknown database ... known=[...]`                             | 语义文件的 `source_id` 与配置里的库名对不上（改名后没重新 scan，或拿错文件）                                                                       | 重新 scan，或 `--semantic` 指向对应库的文件                                                      |
| `Semantic file belongs to another database`                    | 对已有窗口传了另一个库的语义文件                                                                                                      | 换库请用新的 `--window` 名称；同一窗口不能跨库                                                        |
| `Window name already exists`                                   | 创建**新**窗口时名字与已有窗口重名                                                                                                   | 换一个窗口名；要接着说就沿用原来那个 `--window`                                                        |
| `SQL file debug requires --semantic`                           | `debug --sql-file` 没给语义文件，程序无法知道连哪个库                                                                                  | 加 `--semantic semantic.yaml`                                                         |
| `chat requires a TTY`                                          | TTY 指交互式终端；在管道、重定向或 CI 里 stdin/stdout 不是终端                                                                            | 改用 `run` / `resume`                                                                  |
| `Checkpoint changed or was consumed`                           | `checkpoint_id` 与当前待处理的检查点不一致，或已经答过一次                                                                                 | 重新 `coder status --session` 取最新的 `pending.hook_id`                                   |
| `MODEL_DECISION_INVALID`                                       | 模型返回的 JSON 无法解析（常见于小模型）                                                                                               | 换更强的模型；确认 `json_mode` 与端点能力匹配                                                        |
| 中文乱码                                                           | 数据库字符集不是 `utf8mb4`，或终端编码问题                                                                                            | MySQL 补 `charset: utf8mb4`；Windows 终端用 PowerShell 7 或 `chcp 65001`                   |

## Web 界面

Web 界面与 CLI 共用同一套 SDK，桥接进程经 SDK 与工作区存储同核心交互。从模型配置到 SQL 验证的逐项操作说明（含界面截图）见 [Web 界面使用说明](web/docs/web-interface-guide.zh-CN.md)。

前置条件：只有一个——Node.js 18 或更高版本。**不需要预先准备配置文件，也不需要填任何模板占位**：桥接进程启动时若找不到配置文件，会生成一份内容为空骨架（`llm: {}`、`databases: {}`、`memory.enabled: false`），模型服务、数据库连接、语义文件与记忆开关全部在界面内配置。

若配置文件已存在（例如命令行流程留下的），界面直接读写同一份文件，两种入口不会各存一套配置。语义文件可在界面内生成（见使用说明第 3 节）；若已由 `coder scan` 生成，其 `semantic_model.name` 必须等于该连接的标识（`scan` 默认已写入，不要手改），Web 端按该值匹配数据主题。

### 启动方式

界面提供两种启动方式，功能与配置来源相同，区别在于是否需要修改前端代码。方式一适用于修改 `web/src` 的场合，具备热更新，需要两个终端；方式二适用于仅使用界面的场合，由桥接进程托管构建产物，只需要一个终端。

**方式一：前端开发服务器（两个终端，前端修改即时生效）**

```bash
# 终端一：启动本地桥接（常驻前台，需已激活 .venv）
cd web
pip install -e ..                 # 未安装可编辑包时执行
python server/bridge.py --port 8777      # 无需 --config：首次启动自动生成

# 终端二：启动前端开发服务器（已将 /ask 代理至 8777）
cd web
npm install
npm run dev                       # http://127.0.0.1:5173
```

浏览器访问 `http://127.0.0.1:5173`。前端代码的修改由开发服务器即时重载，不需重新构建。

**方式二：构建后由桥接托管（一个终端，无热更新）**

```bash
cd web
npm install
npm run build                     # 构建产物写入 web/dist
python server/bridge.py --port 8777      # 无需 --config：首次启动自动生成
```

浏览器访问 `http://127.0.0.1:8777`。桥接进程对 `/ask/` 以外的路径直接托管 `web/dist` 中的静态文件，文件不存在时回落到 `index.html`。该方式不提供热更新：修改前端代码后须重新执行 `npm run build`。

**在界面内调试。** 编辑器兼作只读调试器：`验证查询` 执行整条语句；有选中内容时执行选区——选中完整的 CTE 定义即执行该 CTE，选中某个 CTE 的 SELECT 主体则执行该片段，并把其上方声明的 CTE 补成 `WITH` 前缀。结果面板按目标列出列名与数据行，**执行的 SQL** 标签页给出实际下发的语句，补齐的 `WITH` 块直接可见而非假定；执行失败时显示数据库报错原文。每次执行都以证据 id 归档，耗时、行数与是否截断随证据保存。三种粒度的操作与截图见 [Web 界面使用说明](web/docs/web-interface-guide.zh-CN.md) 第 6 节；按名称指定分段（`--cte`、`--branch`）仍属命令行能力，见 [CTE 级调试](#cte-级调试)。

界面提供 SQL 编辑与格式化、对话式生成与修改、澄清卡片、计划审核、版本历史与恢复、只读结果表格、差异复核、会话列表与创建（“数据主题”对应配置中的数据库）。

## 模型接入：URL、协议与填写范本

`llm` 段只有一件事要理解：**填哪一家的地址、填到哪一级**。下面把这两件事拆开说清。

本程序只实现 OpenAI Chat Completions 一种接口（`POST /chat/completions`），`llm` 段不再提供协议字段：请求地址由 `provider` 的预设给出（`generic` 时才看 `base_url`），厂商差异同样由 `provider` 表达。

### provider：说的是厂商，决定厂商私有参数怎么传

`provider` 建议填写。它做两件事：**决定请求地址**（每个厂商的预设地址见下表，选它就不用抄 URL），以及决定厂商私有参数怎么处理——DeepSeek 会被显式要求关闭思考（`extra_body.thinking`），OpenAI 推理模型会改用 `developer` 角色、并在开启思考时携带 `reasoning_effort`，其余厂商按普通 Chat Completions 处理。

不填 `provider` 就必须自己写 `base_url`，此时程序按地址与模型名自动判断厂商（地址或模型名含 `deepseek` 视为 DeepSeek，`gpt-5`/`o1`/`o3`/`o4` 视为 OpenAI，其余按通用处理）。**用第三方网关时请显式写 `provider: generic`**：网关地址里常带 `deepseek` 字样，自动判断会给一个本来不吃该参数的端点多发一个字段。

### base\_url：只有自建网关才需要填

选已知 `provider` 时这一行可以不写，地址来自下面的预设表；要自己写（`generic`）时，规则如下。程序用 OpenAI SDK 发请求，会在 `base_url` 末尾自动拼 `/chat/completions`。因此：

- 表里给到哪一级就填到哪一级。`/v1`、`/v3`、`/compatible-mode/v1` 这些**该有就得有**——SDK 不会替你补，也不会替你删；
- 但 `/chat/completions` 一定不要自己加，否则会拼成两遍。

|   | 写法                                                                   | 结果                                                 |
| - | -------------------------------------------------------------------- | -------------------------------------------------- |
| ✗ | `https://api.deepseek.com/chat/completions`                          | 实际请求变成 `.../chat/completions/chat/completions`，404 |
| ✗ | `https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions` | 同上，404                                             |
| ✗ | `https://open.bigmodel.cn/api/v1`                                    | 那是 Responses 协议入口，不是 Chat Completions，404          |
| ✗ | `https://api.openai.com`                                             | 少了 `/v1`，SDK 不会补，404                               |
| ✓ | `https://api.deepseek.com`                                           | 请求 `https://api.deepseek.com/chat/completions`     |
| ✓ | `https://dashscope.aliyuncs.com/compatible-mode/v1`                  | 请求 `.../compatible-mode/v1/chat/completions`       |

由程序自动识别和处理的部分：

- **`/chat/completions`** —— 自动追加，你不要写；本程序只走这一条接口路径。
- **结尾多余的 `/`** —— 自动去掉（`https://api.deepseek.com/v1/` 可用，但建议不带斜杠）。
- **`/responses`、`/messages`、`/anthropic`、`/embeddings`** —— 属于别的协议，本项目不走这些入口，写进去只会 404。
- **`?api-version=...` 之类的查询串** —— 不支持，只填纯净地址。

需要你自己保证的：域名与路径前缀必须与厂商文档给的一致（例如百炼的 `compatible-mode`、智谱的 `api/paas/v4`、方舟的 `api/v3` 都不能省或改）。

### 9 家厂商的地址与模型名

下表按 2026-11 官方模型列表整理。模型名会随厂商迭代变化，**以控制台/官方模型列表为准**；`base_url` 的形态是稳定的。

| 厂商          | provider   | base\_url（选 provider 时自动生效）                                                                         | model 示例                                        |
| ----------- | ---------- | --------------------------------------------------------------------------------------- | ----------------------------------------------- |
| OpenAI      | `openai`   | `https://api.openai.com/v1`                                                             | `gpt-5.2`、`gpt-5.2-chat-latest`                 |
| DeepSeek    | `deepseek` | `https://api.deepseek.com`                                                              | `deepseek-v4-flash`、`deepseek-v4-pro`           |
| Kimi（月之暗面）  | `kimi`     | `https://api.moonshot.cn/v1`                                                            | `kimi-k2.6`、`kimi-k2.5`                         |
| 豆包（火山方舟）    | `doubao`   | `https://ark.cn-beijing.volces.com/api/v3`                                              | `doubao-seed-2-1-pro-260915` 或接入点 `ep-xxxxxxxx` |
| MiniMax     | `minimax`  | `https://api.minimaxi.com/v1`                                                           | `MiniMax-M2.7`、`MiniMax-M3`                     |
| Qwen（阿里云百炼） | `qwen`     | `https://dashscope.aliyuncs.com/compatible-mode/v1`                                     | `qwen3.8-max`、`qwen3.8-flash`                   |
| GLM（智谱）     | `glm`      | `https://open.bigmodel.cn/api/paas/v4`                                                  | `glm-5`、`glm-5.3`                               |
| 混元 HY（腾讯）   | `hunyuan`  | `https://api.hunyuan.cloud.tencent.com/v1` 或 `https://tokenhub.tencentmaas.com/v1`      | `hy4`、`hy4-flash`、`hy3`                         |
| 小米 MiMo     | `xiaomi`   | `https://api.xiaomimimo.com/v1`（Token Plan 为 `https://token-plan-cn.xiaomimimo.com/v1`） | `mimo-v2.6-pro`、`mimo-v2.6-flash`               |

换厂商时：把 `coder.yaml` 里的 `llm` 段整段替换。`examples/runtime.example.yaml` 第 2 节的 2.1~2.10 按同样的顺序给了 OpenAI、DeepSeek、Kimi、豆包、MiniMax、Qwen、GLM、混元、小米、自建网关共 10 段可直接复制的写法——取消注释前先把主流程里那段 `llm:` 删掉，否则 YAML 重复键会被静默覆盖。

各家的坑集中在地址路径和 Key 的配对：

- **OpenAI：** `/v1` 必须带（漏了程序不会补）；`gpt-5.2` 属推理模型，程序会用 `developer` 角色，`gpt-5.2-chat-latest` 按 `system` 角色调用。
- **DeepSeek：** `/v1` 可带可不带；`deepseek-chat` / `deepseek-reasoner` 已于 2026-07 下线，改用 `deepseek-v4-flash` / `deepseek-v4-pro`；`provider: deepseek` 时程序会显式关闭思考。
- **Kimi：** 只填 `/v1`，不要填 `/anthropic`（Anthropic 协议）或 `/v1/responses`。
- **豆包：** 路径是 `api/v3` 而不是 `v1`；用推理接入点时 `model` 填 `ep-` 开头的 ID；其它地域把 `cn-beijing` 换成对应地域。
- **MiniMax：** 域名结尾是 `minimaxi.com`（不是 `api.minimax.chat`）；M2/M3 默认带思考，`timeout_seconds` 给足 300。
- **Qwen：** `compatible-mode` 不能省；`https://dashscope.aliyuncs.com/api/v1` 是原生协议，不是 OpenAI 兼容入口。
- **GLM：** Chat Completions 用 `api/paas/v4`；`api/v1` 是 Responses 协议、`api/anthropic` 是 Anthropic 协议。
- **混元：** 两个地址二选一（混元兼容接口或 TokenHub 网关）；默认 5 个并发，排队时表现为「很慢」而不是报错。
- **小米：** 按量付费的 `sk-` Key 配 `https://api.xiaomimimo.com/v1`，Token Plan 的 `tp-`/`ttp-` Key 配 `https://token-plan-cn.xiaomimimo.com/v1`，两者不能混搭。
- **自建网关：** 写 `provider: generic`，避免地址里带 `deepseek` 被误判；网关不认 `response_format: json_object` 时加 `json_mode: false`。

### 多数据库配置

把 `database` 段整体换成 `databases` 映射，每个条目的字段与单库完全相同：

```yaml
databases:
  sales:
    source_id: sales            # 必须与键名相同
    dialect: mysql
    driver: pymysql
    host: 10.0.0.11
    port: 3306
    database: sales
    username: coder_reader
    password: sales-password
  reporting:
    source_id: reporting        # 必须与键名相同
    dialect: mysql
    driver: pymysql
    host: 10.0.0.12
    port: 3306
    database: reporting
    username: coder_reader
    password: reporting-password
```

四条规则：

1. **键名必须等于 `source_id`**，否则报 `Database key must equal its source_id`。这个键名会写进语义文件，也是 Web 界面里「数据主题」的标识。`--database` 取的也是它（上例是 `dw`），不是 `database` 字段里的 `warehouse`。
2. **每个库各扫一份语义文件**，扫描时用 `--database` 指定：
   ```bash
   coder scan --config coder.yaml --database sales --output semantic.sales.yaml
   coder scan --config coder.yaml --database dw    --output semantic.dw.yaml
   ```
   配了多个库时，不带 `--database` 的 `scan` 会报 `Choose a database`——这是刻意的，避免扫错库。
3. **会话绑定哪个库由语义文件决定**：新建窗口时 `--semantic` 指向哪份文件，会话就绑哪个库；建立后不跨库切换。要换库必须用**一个没用过的窗口名**——对已有窗口传另一个库的语义文件会报 `Semantic file belongs to another database`，传同一个库的则会被忽略并提示。
   ```bash
   coder run "..." --config coder.yaml --semantic semantic.dw.yaml --window dw
   ```
4. **每个库的密码单独填**在各自条目里（上例是 `sales-password`、`dw-password`），不要多个库共用一个账号却只填一处。

完整写法见 `examples/runtime.example.yaml` 第 1 节的「1.3 多个库」（取消注释前先删掉主流程里的 `database:` 段）。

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

纳入版本控制的内容为 `src/`、`web/src/`、`examples/` 与配置模板；`content/`（运行时数据）、`reports/`（本地设计文档与自检脚本）、`.runtime/`、`build/` 由 `.gitignore` 排除，克隆后不会存在，需自行生成。

## 命令参考

`scan`、`run`、`chat`、`resume`、`debug` 必须给出 `--config coder.yaml`（或设环境变量 `CODER_CONFIG`）——数据库连接与模型端点都从它读。其余命令（`status`、`history`、`restore`、`import`、`export`、`recover`、`memory`）也可以用 `--workspace <目录>` 指向已有运行数据的目录。

| 命令              | 用途                  | 主要参数                                                                                                                        |
| --------------- | ------------------- | --------------------------------------------------------------------------------------------------------------------------- |
| `scan`          | 生成语义 YAML           | `--output`（必填）、`--database`、`--schema`、`--table`、`--sample-rows`、`--overwrite`                                              |
| `run`           | 建立窗口或继续提问           | `--window`（`--request` 时可省略）、`--semantic`、`--mode`、`--coding-profile`、`--language`、`--format`                               |
| `chat`          | 终端交互式多轮会话           | `--window`、`--semantic`；需 TTY                                                                                               |
| `resume`        | 提交澄清答复、审核计划、继续中断的操作 | `--request`（见 `examples/resume.request.json`）                                                                               |
| `status`        | 查询运行或会话状态           | `--run` / `--session`、`--events`（仅 `--run` 下有效）、`--after-sequence`                                                          |
| `cancel`        | 取消正在运行的操作           | `--run`                                                                                                                     |
| `debug`         | 只读执行 SQL            | `--sql-file`（需配 `--semantic` 定库）/ `--session`、`--main` / `--range` / `--cte` / `--branch`、`--row-limit`、`--timeout-seconds` |
| `history`       | 列举或读取历史版本           | `--session`、`--kind sql\|plan`、`--version`                                                                                  |
| `restore`       | 恢复历史版本（生成新版本）       | `--session`、`--kind`、`--version`                                                                                            |
| `import`        | 从文件导入 SQL 或语义       | `--session`、`--kind`、`--input`                                                                                              |
| `export`        | 导出工作记录或产物           | `--record`（用 `history` 输出里的 `id`，不是 `reference_id`）/ `--artifact`、`--output`                                                |
| `recover`       | 异常终止后修复运行与记忆索引      | `--run` / `--memory-index`                                                                                                  |
| `memory show`   | 查看业务记忆              | `--database`、`--type`、`--query`、`--history`、`--as-of`                                                                       |
| `memory forget` | 删除单条记忆              | `--id` / `--request`                                                                                                        |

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

## 常见问题

- **是否向托管服务发送库结构或查询结果？** 不会。系统本地运行，唯一出站请求指向使用者配置的模型端点。
- **数据库连接是否会写入数据？** 不会。执行链路仅允许只读查询，调试与验证均受行数与超时约束。
- **模型返回无法解析的决策时如何处理？** 先做本地结构修复（去多余括号、取首个完整对象、补齐缺失括号）；仍失败则携带原文与解析错误发起一次结构修复请求，只允许修正结构、不得改写内容。
- **是否必须使用规划模式？** 不必。普通模式直接产出 SQL；规划模式适用于结构复杂或需事先确认口径的场景。
- **多个数据库如何区分？** 以 `source_id` 区分，`databases` 的键名须与之一致；会话在创建时绑定其中之一，后续不跨库切换。
- **怎么判断配置改对了没有？** 分两步：`coder scan` 只连数据库，过了说明库的配置没问题；再跑 `coder run`，过了说明模型端点也没问题。两处报错不会互相掩盖。
- **换一个模型要改哪几行？** 只改 `llm` 段：`provider`、`base_url`、`model`、`api_key` 四个值。范本见[模型接入](#模型接入url协议与填写范本)。
- **配置里能直接写密码吗？** 默认就是直接写（`password:` / `api_key:`），复制模板填完即可运行。`coder.yaml` 已被 `.gitignore` 排除；若要与他人共享同一份配置，再改用 `*_env` 指向环境变量或 `*_file` 指向单独文件。

<br />

## 开发与验证

```bash
# 后端自检脚本在本地 reports/ 下（该目录不入库，克隆后没有），按需自行编写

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
