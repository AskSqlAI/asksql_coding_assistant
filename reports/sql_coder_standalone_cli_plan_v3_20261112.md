> 2026-11-17 当前修订：0.1.2 按源程序等价迁移，覆盖下文旧版本扩展输出和采样默认说明，见 [当前等价契约](yaml_source_equivalence_20261117.md)。

> 独立项目设计基线副本（2026-11-16）。当前代码完成与验证范围见 [实现记录](implementation_status_20261116.md)；下文设计条目不代表全部已验收。

# Coder 独立 CLI 开发方案 V3：本地运行与可演化记忆

日期：2026-11-12；最后修订：2026-11-16。适用场景：本地后端、Linux 服务器、Windows 后台程序。

本版继承 V2 的用户环境独立运行设计，新增长期 artifact 记忆、每日操作 MD、业务口径版本与翻新机制。V1/V2 保留为历史。独立项目已开始落地，完成范围见实现记录；尚未完成跨平台实测。

本版同时纳入后续 Skill／MCP／Coding Agent 适配所需的通用接口边界；本期不实现 Claude Code、Codex 或其他平台的专用插件与接入配置。

2026-11-14 补充本期 CLI 全量指令、外围门禁／约束设置与 Let it crash 异常契约。约束盘点排除 Coder 主体内部代码与规则，不据此新增或改造其内部门禁。

2026-11-16 合并 CLI 收敛建议：首版必做 14 个操作命令，init／config check 为 2 个可选便利入口；合并重复的记忆读取和恢复入口，延期独立记忆维护及历史日报重摘要命令。每次确认留档、日常口径翻新、每日 MD 写入及后续宿主可复用的 SDK 确认接口仍纳入首版。详细去向以配套 CLI 契约第 2 节为准。

2026-11-16 语义抽取补充：scan 只走从读表、既有语义构建到 convert_dd_to_yaml 的单一自动链路。最终统一为原生 tables 语义 YAML，不要求用户先从 AskSQL 导出文件，也不保留当前独立物理 YAML 生成旁路；新项目已按此链路实现，原 AskSQL 未改；参数迁移与实测范围见 semantic_extraction_migration_20261116.md。

## 1. 最终定位

交付一个可在用户环境独立安装的 Coder 运行包，包含 CLI 和同一核心的 Python 调用接口。用户提供语义 YAML，以及自己的数据库和 LLM 配置；规划、查询 SQL 生成、写码、取样、调试、历史保存均在该环境内组织执行。

运行时只访问用户配置的数据库、LLM 和工作目录，不调用我方 AskSQL API，不依赖我方账号、授权服务、业务数据库、Redis、前端或配置中心。是否完全离线取决于用户是否配置内网／本地 LLM，不能将“不调用我方服务”等同于“不访问任何网络”。

第一版保留现有 ordinary / plan、general / sp，以及澄清、计划确认、SQL 修改解释、版本历史和恢复能力。

三个主要入口共用一个实现：

| 使用方 | 接入方式 | 运行方式 |
| --- | --- | --- |
| 开发者、本机调试 | CLI chat | 允许终端交互 |
| 各语言后端、后台任务 | CLI run / resume + JSON / JSONL | 一个任务一个子进程，无终端交互 |
| Python 后端、任务 Worker | Python SDK | 在宿主进程中传配置对象和事件回调 |

一期不自建 HTTP 服务、消息队列、任务调度平台或 Windows Service 宿主。常驻生命周期由用户已有后端／Worker／服务管理器承担；CLI 本身保证无 TTY 也可执行。

## 2. 核心架构

```text
用户数据库 ── Scanner ──> semantic.yaml
                              │
请求 + 用户配置层 ──────────────┤
                              v
                        Coder Runtime
                              │
      ┌───────────────────────┼───────────────────────┐
      v                       v                       v
 SemanticCatalog         ModelClient            DatabaseAdapter
 YAML + 业务规则         用户配置的 LLM           用户数据库
      │                       │                       │
      └──────────> Coder Agent / QueryGenerator <─────┘
                   规划、澄清、生成、修改
                              │
                    Session / Memory / Artifact / Events
                    SQLite / 长期 artifact / 每日 MD / JSONL 回调
```

核心不识别 Django request、Web 用户、subject_id、WebSocket、Redis key 或交互式终端；使用 source_id、session_id、run_id 等本地概念。Web 需要继续复用时，由适配器映射原有标识。

### 模块与职责

| 模块 | 职责 |
| --- | --- |
| CoderCore | 复用现有规划、工具调度、SP 规则、版本提交和 hook 状态机 |
| QueryGenerator | 使用语义、业务问题、方言和依赖上下文，直接调用用户 LLM 生成查询 SQL |
| SemanticCatalog | 读取 YAML，保留表字段、关系、枚举、术语、指标和业务规则；提供按需读取视图 |
| Scanner | 从用户数据库读表开始，编排既有 Reader／知识构建／内存 DD 映射／convert_dd_to_yaml，自动输出唯一 tables 语义 YAML |
| ModelClient | 结构化决策、流式写码、超时及取消；配置从用户配置层获得 |
| DatabaseAdapter | 元数据、取样、参数化只读查询、查询调试；由方言与驱动适配 |
| SegmentAnalyzer / FragmentDebugBuilder | 复用现有 CTE／UNION 分段分析与依赖补齐，构造明确目标的调试 SQL |
| SessionRepository | 会话、消息、计划、草稿、暂停点与不可变历史版本 |
| ArtifactStore | 导入 SQL、写出 SQL／计划／结果及长期记忆 artifact、每日 MD |
| MemoryCoordinator | 记录每次确认，提取口径变化，维护范围／有效期与版本，为本轮提供同一记忆快照 |
| EventSink / Interaction | JSONL／回调输出；终端模式与后台模式的交互差异 |

不为 Linux、Windows 和后端分别维护一套生成器。平台差异落在路径、凭据读取、信号和数据库驱动适配中。

### 后续 Coding Agent 接入的准备要求

目标是独立程序完成后，可以在外部增加 Skill／MCP／插件适配，不因某个宿主的输入格式、交互方式或安装机制而大改生成、调试和记忆核心。这是当前后台／SDK 设计的共同边界，不是提前建设一套插件平台。

```text
CLI / 终端交互 ────────────────┐
Python SDK / 后端 ─────────────┼── 共同应用接口 ── Coder 核心
未来 MCP 适配器 ───────────────┘
       ↑
Coding Agent + Skill / 插件包装
```

当前开发必须满足：

| 边界 | 当前要求 | 后续适配的职责 |
| --- | --- | --- |
| 核心与入口分离 | CoderCore 及应用接口可以直接调用，不导入 CLI 参数解析、input/print 或平台插件模块 | CLI／SDK／MCP 各自转换输入、调用同一接口、映射结果 |
| 结构化契约 | 复用 RunRequest、RuntimeConfig、DebugRequest、统一结果与事件；错误码和状态有明确含义 | 映射到宿主工具参数与回执，不解析人类可读日志来判断成功 |
| 暂停与恢复 | 澄清和计划审核通过 pending/checkpoint 表达，接受结构化提交；取消由 CancellationToken 传入 | 宿主展示问题并提交用户选择，不能要求核心打开终端或编辑器 |
| 外部依赖注入 | 数据库、模型、语义、工作目录、存储、事件回调由配置／接口传入 | 配置来源与平台设置适配；密钥不放入普通工具参数或提示词 |
| 产物与版本 | SQL、调试证据、记忆有稳定引用、版本和来源，可按需读取 | 宿主决定展示、读取或导出哪些产物，不能用路径猜测最新版本 |
| 复用细粒度能力 | 扫描、语义／口径读取、分段调试、确认记录等既有能力可由应用接口调用 | 将已存在的能力按需暴露为工具，不为每个平台复制实现 |
| 记忆写入职责 | decision／definition／daily 由同一 MemoryCoordinator 和 ArtifactStore 管理 | 宿主传入实际用户确认、原始选择和必要来源；不各维护一套口径真值 |

应用接口作为现有核心的薄组合入口即可，不新增通用工具注册框架、宿主识别分支或平台专属状态机。公共请求／结果字段在 P0 固化，记录契约版本与兼容规则；将来适配器沿用这些契约，不暴露内部数据库表或私有实现对象。

核心不得调用 sys.exit、直接读写协议 stdout，或在库导入时自动连接数据库／启动交互。终端文案、颜色、命令退出码由 CLI 负责，数据处理和领域错误由核心负责，机器输出与日志继续分流。

后续适配允许两种分工，但不增加当前开发范围：

- 完整委托：宿主调用 run/resume，Coder 使用自己的用户配置 LLM 完成任务；外层只需薄适配。
- 工具增强：宿主负责规划／写码，调用现有扫描、语义／记忆读取、分段调试等能力；可后续补充所需工具组合，不承诺今天实现所有宿主编排方式。

模型配置不绑定某个宿主。接入协议本身不视为宿主模型调用额度或凭据的转交；需要宿主负责推理时，采用对应的工具调用分工，不能在核心内隐式借用其会话。

外部适配器只看到显式传入的数据，不能默认获得宿主全部聊天。用户确认由宿主通过结构化调用交给现有记忆入口，模型推测和宿主自动批准也不能伪装成用户口径确认。项目、数据源、用户与场景范围均通过上下文传递，避免跨宿主或跨项目串记忆。

本期只落实以上通用边界和无终端调用验收；不新增 MCP server、Skill 文件、插件 manifest、平台 hook、安装器、市场发布或远程接入服务。未来再选择实际平台并增加适配层。

## 3. SQL 生成必须本地化

删除上一版 AskSqlClient 作为运行时依赖的设计。生成链路改为：

```text
问题 → Coder 判断与规划 → 从 YAML 读取相关语义
     → QueryGenerator 调用用户 LLM → 查询 SQL 草稿
     → Coder 组合／修改 → 提交版本 → 输出产物
```

SP 仍按现有 query / model 节点分工：查询节点调用 QueryGenerator，模型节点完成控制流、DML 和过程包装，最后组合为完整 SQL。查询节点必须使用指定工具的规则可以保留，工具实现改为本地调用。

复用原则：

1. 抽离现有 CoderAgentSession、CoderPlanner、规则、提示词与工具契约，不复制第二套 Agent 循环。
2. 从现有 generate_sql_for_coder 路径识别独立生成所需的语义组织、提示词、调用与 SQL 提取逻辑，作为共享 QueryGenerator。
3. 不将整个 SQLGenerate.py 连同全局字典、业务用户、模板检索、权限中心和 UI 通知一并搬入独立包；这些职责已有平台耦合，不能直接复用为独立运行入口。
4. 现有 llm_api.py 的底层流式响应处理可以复用，但须将配置来源与必选 SDK 依赖拆开；不能再从 SQLDictionary／Redis 中查模型信息。
5. 每次运行持有自己的 SemanticCatalog 与配置对象，不通过伪造 customer_id 和进程级全局字典装载语义。

生成器本地化不能只用一句新提示词替代原生成流程。应先核对业务规则、关联选择、枚举、时间口径、方言和上游 SQL 契约的实际使用路径，再抽离对应能力；确实不保留的能力列入差异清单。用真实查询案例比较输出及只读执行结果，不能仅凭“LLM 返回了一段 SQL”验收与现有能力等价。

这里需要新增的是薄的 QueryGenerator、运行时配置与适配器边界，因为现有 Web 入口无法直接承接这些依赖；已有算法和协议应迁入共享模块后两边引用。

公共 SmartAgent、Tool、hook、部分生成函数会受到抽离影响。具体修改必须先列清调用方，保留 Web 默认行为及已有自检；本方案不授权顺带重写分析／报表流程。

独立版缺配置、YAML 错误、模型失败、数据库失败时明确报错。不自动寻找我方服务，不静默切换模型，不在失败后返回默认／空 SQL 伪装成功。

## 4. YAML：scan 唯一自动语义抽取链路

### 现有实现的复用点

仓库已有：

- asksql_api/data_processor/data_source.py：数据库元数据和取样。
- asksql_api/data_processor/knowledge_generator.py：复用 DatabaseKnowledgeGenerator.generate_knowledge 的语义分析。
- asksql_tasks/packages/yaml_to_dictionary.py：复用所需字段映射及 convert_dd_to_yaml 的语义组装。

将读表、语义构建和转换所需代码复制并解耦到独立项目。原 AskSQL 不修改；独立运行不启动原系统、不调用其 API，不需要原系统 customer_id/subject_id 或管理库。

```text
coder scan --config runtime.yaml --output semantic.yaml
    → 用户只读数据库连接
    → DatabaseReader 枚举表／视图并读取字段、注释、主外键等
    → 可选有界取样
    → DatabaseKnowledgeGenerator.generate_knowledge
    → 可选用户 LLM 补充候选
    → 复用既有映射，构建本轮内存 DictionarySnapshot
    → convert_dd_to_yaml
    → safe_dump：唯一的 tables 语义 YAML
```

整个过程由一次 scan 自动完成。DictionarySnapshot 是内部中间数据，由读表结果和语义分析自动构建，不是用户要提供的文件，也不建立第二套永久字典库。知识对象与 DD 结构不同，所需薄映射复用已有转换方法；不做第二套语义推断或导出器。

新项目 scanner.py 已移除自行输出 datasets YAML 的逻辑；不调用知识生成器的 generate_yaml / convert_knowledge_to_yaml 作为另一个最终出口，不生成中间 YAML 再读回，不回到旧全局字典加载。run/chat/import 可继续接受合约支持的语义文件，这属于消费端能力，不构成 scan 的另一条来源。

### 扫描范围

每次 scan 都读取选定 schema、表／视图、列、类型、可空性、主外键、索引和数据库注释，并执行既有的注释语义、字段角色、单位／格式、日期等分析及最终转换。默认 sample-rows=0、enrich=false：不取样、不调用 LLM，但不能跳过语义构建或 convert_dd_to_yaml。

--sample-rows N 显式授权本次有界取样，为枚举等提供观测证据；--enrich 才使用用户配置模型补充候选。两者都是同链路内部选项，不新增 scan-raw／scan-legacy／--metadata-only 等旁路。

自动完成全流程不表示可以从没有证据的业务库推导所有人工口径。结构事实、注释解释、样本观测和模型建议保留来源；未配置的业务知识为空或待确认，模型建议不写成用户确认。原注释原样保留，派生名称沿用既有规则，不新增用户自然语言清洗。

最终使用 convert_dd_to_yaml 的原生 semantic_model.tables 方向。表键、字段名保留全限定名称；关系保留 from/to、完整 on_expression、可用列对、方向／基数及来源；业务规则使用 definition 并保留适用范围。SemanticCatalog 直接读取最终对象，不再构造一份删减语义的 schema。

YAML 不包含连接串、密码或 API Key；仅保留可映射到配置层的 source_id。单数据源为一期边界，不承诺跨数据库联邦查询。

```yaml
version: "0.0.1"
database_type: postgresql
semantic_model:
  name: sales
  source_id: business
  description: 销售业务
  tables:
    public.orders:
      name: public.orders
      ai_context:
        ai_name: 销售订单
      fields:
        - name: public.orders.amount
          type: NUMERIC
          description: 订单金额
          ai_context:
            ai_name: 销售订单.金额
            property: measure
            ai_type: money
  relationships: {}
  metrics: []
  terms: []
  rules: []
```

该示例为迁移后的目标契约；已有元数据字段及扩展语义需要在同一条链路中无损保留，不声称当前代码已经修复全部问题。细节、源码依据和实施顺序见 [convert_dd_to_yaml 单链路方案](convert_dd_to_yaml_reuse_plan_20261116.md)。

### 复用前必须修正的源码问题

| 发现 | 处理 |
| --- | --- |
| DatabaseReader 的扫描结果包含 db_url | 凭据只由配置／连接层持有，公共扫描结果不携带连接串 |
| sample_size=0 时仍访问 sample_data | 使无取样扫描成为可实际运行的独立路径 |
| PostgreSQL 的忽略列表包含 public | 按用户选择的 schema 扫描，不排除正常业务 schema |
| Reader、知识对象、DD、最终 YAML 的字段形状不同 | 显式复用并修正内存映射，贯穿一次 scan，不经文件往返 |
| 规则 definition / rule、默认日期与 detail_only 在跨阶段映射不一致 | 固定唯一字段含义，不能在中间步骤静默丢失 |
| 主转换丢失 expression/filter_rule、关联条件／基数／权重、枚举映射及知识范围 | 连同上游映射一起补齐，保留真实来源与完整原文 |
| 多个阶段按表对作为关联键 | 全链路保留同表对多外键／多角色，不能只修最后的 YAML |
| 反向转换类中存在 print(model); exit(0) | 只提取所需纯映射，不经过其文件入口和调试中断；主 convert_dd_to_yaml 本身不走这两行 |
| 生成器有相对仓库位置的诊断文件输出 | 改由 ArtifactStore 或日志接口输出，不写安装目录 |

扫描完整成功后写入用户指定文件。任一步读取、语义构建、映射、转换或文件写出失败即抛出，整次 scan 非零退出；不切回物理 YAML、不写假成功空文件、不自动重试。再次扫描不自动合并覆盖人工维护的文件；显式 --overwrite 才允许覆盖指定输出。

## 5. 配置层：支持私有文件，也支持后端注入

配置层是一个 RuntimeConfig 对象；CLI 从私有配置文件解析，SDK 可由宿主直接构造。不是要求所有后端都生成一份包含明文密钥的文件。

```yaml
version: 1
database:
  source_id: business
  dialect: postgresql
  driver: psycopg2
  host: db.internal
  port: 5432
  database: sales
  username: coder_reader
  password_env: CODER_DB_PASSWORD
  schemas: [public]
  connect_timeout_seconds: 10
  statement_timeout_seconds: 30

llm:
  protocol: chat_completions
  base_url: http://llm.internal/v1
  model: user-model
  api_key_env: CODER_LLM_API_KEY
  timeout_seconds: 120

runtime:
  workspace: /var/lib/coder/sales
  language: chinese
  mode: ordinary
  coding_profile: general

data_access:
  sampling_enabled: false
  max_rows: 100
  max_result_bytes: 1048576
```

示例中的路径对应 Linux。Windows 使用用户提供的绝对路径；配置解析和核心代码不内置盘符。

密钥来源支持环境变量、私有文件引用或 SDK 内存对象。环境变量名／引用可以记录，解析后的密码、API Key、完整配置对象不进入提示词、语义 YAML、会话快照、事件或日志。驱动异常中可能出现的连接信息需要在输出边界去除敏感值，同时保留 traceback 和错误原因。

LLM 只收到任务所需的语义与证据，不接收数据库凭据。启用取样后，样本可能进入用户指定的 LLM 上下文；不允许采样的环境由配置关闭该能力，工具列表和提示词同步调整。

CLI 不通过 --password 或 --api-key 传明文，避免出现在进程命令行。Linux 的私有配置权限和 Windows 的 ACL 由部署身份控制，不自创加密算法。

相对配置路径以配置文件目录为基准；SDK 接受的路径由宿主明确提供基准目录。运行参数覆盖只适用于非敏感选项，密钥不从普通任务 JSON 中传递。

## 6. 面向后台的输入输出协议

### 首版 CLI 清单与交付范围

完整语法、各命令入参／副作用、默认值和异常行为见 [CLI 全量指令与外围约束](sql_coder_cli_contract_and_constraints_20261114.md)。下列为首版必做的 14 个操作命令，另有已交付命令的 --help 和顶层 --version。以下都是待实现契约，不是当前可执行能力。

```text
coder
  scan
  chat
  run
  resume
  status
  cancel
  debug
  history
  restore
  import
  export
  recover                  # --run ID 或 --memory-index
  memory
    show                   # 列表／检索／正文／--history
    forget
```

scan 产生语义 YAML；chat/run/resume 处理任务和既有确认；status/cancel 管理运行观察与取消请求；debug 包括列片段、预览、主查询和 CTE 执行；history/restore/import/export 管理已有版本与文件。import 仍限 sql/semantic，不因收敛而扩展为记忆导入。

recover --run ID 为已停止运行补齐台账中的产物写出与中断状态；recover --memory-index 只从已发布 artifact 及既有遗忘记录重建当前工作区的派生索引。两者互斥，均不重跑 SQL／LLM，不改口径发布状态或恢复已遗忘内容。memory show 无 --artifact 时列出／检索记忆，有 ID 时读取正文／指定时点，增加 --history 时读取修订链；memory forget 保留显式永久遗忘能力。

| 分类 | 入口 | 本期处理 |
| --- | --- | --- |
| 可选便利入口 | init、config check | 复用样例写出和配置解析；可不交付，不阻塞首版。init 创建无密钥样例，config check 默认离线，显式指定对象才探测；未提供时复制样例配置即可 |
| 合并 | memory list/history、memory reindex | 前两项并入 memory show 的列表／--history 模式；索引重建并入 recover --memory-index |
| 取消独立包装 | daily show | 直接读取普通每日 MD 文件；自动写入与按需加载仍必做 |
| 延期 CLI | memory record/refresh/import/export、daily summarize | 不提供独立命令或空实现；确认自动记录、日常口径提取／翻新、每日增量摘要继续由运行流程负责 |

CLI 收敛与内部能力分开：MemoryCoordinator／SDK 仍接收真实用户确认事件并保存完整来源，以便后端和后续 Skill／MCP 包装复用；不为延期维护命令提前增加同名公开 SDK 方法、批处理框架或独立状态机。记忆正式修改通过 run/resume 进入原确认与版本流程，artifact 可阅读、复制并随工作区备份；可移植包和直接编辑后导入后续评估。

以三个工作流检查覆盖：首次接入走 scan → chat，后台走 run → status → resume／cancel；已有 SQL 走 run 携带文件或 import → debug → run 修改 → history／restore → export；跨天口径通过 run/resume 自动留档与翻新，用 memory show 查证、memory forget 明确遗忘、recover 处理存储中断或索引重建。展开示例与原 25 项的逐项去向见配套契约第 2.3–2.4 节。

计划批准统一由 resume 的 approve_plan action 表达，不再设 approve。修改／解释统一走 run；整条查询与片段查询共用 debug，不另设 query/test。--overwrite 只用于明确的用户导出覆盖，不增加通用 --force／忽略错误继续开关。

默认不带命令时显示帮助，不暗中启动 chat。chat 才允许终端输入，其余后台命令不等待用户；后台默认 JSON，部分运行命令支持 JSONL。离线命令只加载其工作区／文件依赖，不因缺少数据库或 LLM 配置而拒绝执行。

### 输入

最小输入为“语义 YAML 文件 + 配置层 + 一次任务请求”。业务问题由任务请求提供，不能只给两个文件而没有本次动作。

```text
coder scan --config /etc/coder/runtime.yaml --output /srv/coder/semantic.generated.yaml
coder run --config /etc/coder/runtime.yaml --request /srv/coder/request.json --format jsonl
coder resume --config /etc/coder/runtime.yaml --request /srv/coder/resume.json --format jsonl
```

请求文件也可通过标准输入提供；UTF-8 编码，单次任务一个 JSON 对象。SQL 原文和用户问题不经 shell 拼接。

```json
{
  "request_id": "job-20261112-001",
  "instruction": "统计本月各区域销售额",
  "semantic_file": "semantic.yaml",
  "session_id": null,
  "input_sql_file": null,
  "output": {"sql_file": "artifacts/sales.sql"}
}
```

SDK 与 CLI 使用同一个 RunRequest 和 RuntimeConfig。其他语言后端通过参数数组创建子进程，持续读取 stdout 和 stderr；Python 后端也可直接调用 SDK 并接收事件回调。

run 的自然语言位置参数与 --request 二选一：位置参数模式通过 --semantic 或 --session 选择新／旧会话，--request 模式把这些业务字段放在 JSON 中，不再允许第二套 CLI 业务覆盖。继续会话使用已存语义，替换语义统一走 import --kind semantic。

协议和应用接口不出现 Claude Code／Codex 专用字段；未来宿主的调用 ID、选项格式等在适配层转换为已有请求与确认结构。业务输入、会话／checkpoint 引用及配置引用分别表达，避免将终端命令字符串当作核心接口。

### 输出

后台模式 stdout 只包含 JSON／JSONL，日志与 traceback 写 stderr，不输出 ANSI 控制符、进度条或交互提示。不依赖终端宽度、颜色、剪贴板或编辑器。

事件保留 run_id、session_id、sequence、type；message.delta、tool.status、hook.required、artifact.created 和 run.finished 等沿用可复用的现有事件语义。普通日志不混进事件流。

最终结果包含：

- status：completed / awaiting_clarification / awaiting_plan_review / failed / cancelled。
- session_id、run_id、SQL／计划版本。
- 产物清单：类型、引用、实际路径、编码；数据结果包含行数及是否截断。
- pending：澄清问题或待审核计划的标识与版本。
- error：稳定错误码、原因及可用的运行定位信息。

后台遇到澄清／计划确认时持久化暂停点并退出，不能调用 input() 等待无人操作的终端。宿主稍后用 resume 提交回答或计划决定。chat 仅是同一协议的交互式终端适配。

退出码：0 完成，1 未预料的程序异常，2 已定义的输入／配置契约错误，3 等待确认，4 已定义的模型／数据库适配异常，5 已定义的本地存储／产物写出异常，130 用户中断。cancel 命令本身只回执取消已请求，不宣称目标运行或数据库已停止。

SDK 原样抛出异常并保留 cause；CLI 只在最外层呈现已定义的异常、记录 traceback 并非零退出。未知程序异常直接向上抛出，以 1 退出，禁止笼统 catch 后返回空结果或继续下一目标。输出／状态存储故障时不保证有最终 JSON 或结束事件；宿主同时检查退出状态、stderr 和提交台账，不能因缺回执就重跑已提交动作。

### 外围门禁与约束设置：遵守 Let it crash

此处只列 CLI、配置、文件、连接、会话持久化和调用边界；排除 Coder 主体的规划、工具预算、Plan 覆盖与生成判断等内部规则。完整 G01–G15 约束矩阵及资源设置在上述 CLI 契约文档，不另增加一套运行前准入系统。

必要约束包括：参数互斥／类型、所需配置与秘密引用、文档结构版本、实际资源引用、项目与工作区范围、导出路径／覆盖、单写及已有版本关系、只读数据库执行、片段参数与方言能力、凭据隔离、机器输出与实际用户确认来源。每项只在所属边界校验，失败即抛，不猜值、不重复兜底。

| 设置 | 默认 | 配置方式／达到边界时的行为 |
| --- | --- | --- |
| database.connect_timeout_seconds | 10 秒 | 配置／SDK；失败抛出，不自动重连或换库 |
| database.statement_timeout_seconds | 30 秒 | 配置／SDK、debug --timeout-seconds；由驱动／数据库执行取消，不伪装已停止 |
| llm.timeout_seconds | 120 秒 | 配置／SDK；明确完整调用截止时间，失败不提交部分 SQL |
| 外围数据库／LLM／文件自动重试 | 0 次 | 本期不提供重试开关；关闭客户端／SDK 隐式重试，不涉及现有核心内部规则 |
| data_access.max_rows | 100 行 | 配置／SDK、debug --row-limit；有界读取，注明截断和返回行数 |
| data_access.max_result_bytes | 1048576 字节 | 配置／SDK；停止读行并明确标记截断，不把查询异常当截断 |
| data_access.sampling_enabled | false | 配置／SDK；scan 显式 --sample-rows 可启用该次取样，不伪造样本 |
| memory.enabled / memory.embeddings | true / disabled | 配置／SDK；启用后出错不得自动关闭或换实现继续 |
| memory.review.default_interval_days | 30 天复核提醒 | 配置／单条规则；不作为删除 TTL 或过期运行门禁 |
| memory.timezone | 项目必须配置 | 配置／宿主，非法就报错，不使用服务器时区猜测 |

自然语言原样交给模型，不做 trim／正则清洗／裁剪。不新增内容 hash、Git clean／commit 门禁、每次调试二次审批、记忆置信度门禁、自动猜编码、换模型、换路径或多数据源回退。recover 由用户显式调用，仅补齐台账中的产物写出／中断状态或重建派生记忆索引，不自动自愈，不重跑 SQL／LLM 或无限重试。

debug 多目标遇到异常即停止后续目标，已完成结果可保留为 partial 证据，但整次命令非零退出。正常的空结果与明确的结果截断是产品契约；连接、执行、序列化与写出错误必须暴露。

## 7. 读取与写入：分别适配三个层面

### 文件与产物读写

| 读取 | 写入 |
| --- | --- |
| semantic.yaml | 生成的语义 YAML |
| 用户配置与凭据引用 | SQL、计划、查询结果与运行诊断 |
| 请求、恢复输入 | 会话版本、草稿、checkpoint |
| 指定 SQL 文件、历史版本 | 用户明确指定的导出路径 |

核心通过 WorkspaceIO / ArtifactStore 获取数据，不读取 Web 上传对象，不写仓库固定目录或桌面目录。默认 LocalWorkspaceIO 基于 pathlib 工作，后端通过根目录挂载或 SDK 实现相同接口提供存储。

所有写出路径相对显式 workspace 解析，支持中文、空格、Windows 盘符和 Linux 路径；输出目录不存在或无权限时明确失败。默认不允许模型任意指定工作区外文件，外部路径由宿主／CLI 显式提供。

文本统一 UTF-8，内部换行统一 LF；为现有 Windows 工具输出 CRLF 时使用显式选项。写文件先在目标目录创建临时文件，关闭句柄后再替换目标；Windows 不持有目标文件的打开句柄。临时文件必须在同一文件系统，不承诺跨磁盘原子替换。

从文件导入现有 SQL 后，建立一个会话版本。后续外部编辑须通过显式 import 接入，不自动双向同步编辑器文件与 SQLite。

SQLite 是会话状态来源，导出的 .sql 是产物。数据库事务和文件替换不能被包装成同一个原子事务：先提交版本，再输出指定文件；若导出失败，返回产物失败及已提交版本，允许按版本重新导出，不伪装整个请求成功。

### 用户数据库读写

数据库连接从用户配置直接创建，替换原先通过 subject_id、业务数据源表和 Redis 取连接的方式。

元数据扫描、read_sample、只读 query/debug 复用一个 DatabaseAdapter。参数值使用绑定参数；表名与字段名由语义／元数据及方言引用机制处理。结果采用有界读取与流式导出，不先 fetchall 再截断。

这里的“写 SQL／保存 SQL”与“向业务数据库执行写入”是不同动作：生成 SP 中的 INSERT/UPDATE/DELETE 可以保留，保存文件不会执行这些语句。

一期交付文件读写与数据库读取。若业务要求执行写库，需要增加显式 execute 动作、用户自己的写入连接／权限与事务结果回执；后台不能以一个交互确认弹窗充当执行授权。该扩展不能混入普通生成任务，也不能把“执行后回滚”当作无副作用调试。

### 宿主通信

面向后端的“读取输入／写回输出”通过 RunRequest、EventSink 和 ArtifactStore 完成，不能直接沿用浏览器消息、SSE Response 或编辑器状态。宿主可以不使用终端展示，照样获取 SQL、进度、错误和待回答问题。

### CTE / SQL 片段调试：独立版 V1 明确交付

保留现有 Coder 的特色能力：按 CTE 名称、UNION 分支或原文范围定位目标，补齐上游依赖，再通过用户数据库执行和返回分段结果。CLI／SDK 无需编辑器选区也可调用。

完整设计见 [独立 Coder SQL / CTE 分段调试设计](sql_coder_segment_debug_design_20261112.md)。

```text
coder debug --sql-file ./sales.sql --config ./runtime.yaml --list-segments --format json
coder debug --sql-file ./sales.sql --config ./runtime.yaml --cte regional_total --format json
```

分析／依赖构造复用 sql_debug_biz 的 scan_sql_segments、_cte_dependency_closure 和 build_debug_sql 等逻辑，抽成无 Web 依赖的共享模块；执行接 DatabaseAdapter，源 SQL 与证据接本地版本和 ArtifactStore。原 Web／报表入口保留适配，不复制第二套调试器。

多个目标可分别返回结果；调试回执包含目标、依赖、实际执行 SQL、有限行数据、截断、耗时、超时和错误。参数必须由用户／宿主提供，不能由模型随意补值。范围坐标以原 SQL 快照为准，明确处理 UTF-16、中文和 CRLF 映射。

SP 基础版仅调试上下文明确的独立查询；现有变量／临时表 setup 路径单独评估，不自动执行整个过程或前置业务写操作。复杂结构与方言不支持时明确报错，不静默改跑完整查询。

debug evidence 关联源 SQL 版本与目标，供后续修复读取；每日 MD 保存操作与结果引用。调试成功不自动变成长期业务口径，只有用户确认的新定义进入长期记忆。

## 8. 会话、并发、取消和服务器部署

SQLite 保存 sessions、runs、messages、revisions、drafts、checkpoints。每轮保存语义快照和非敏感配置版本；恢复使用对应快照，密钥重新从用户配置层读取。更换语义应作为显式操作，不暗中修改待审核计划的输入。

同一会话单写，不同会话可以由宿主并发调度。只保留必要的事务与版本检查，不新增 hash 指纹、自动门禁或 Redis 租约。SQLite 放在执行主机的本地持久磁盘；不以 Linux／Windows 共享网络盘上的 SQLite 作为多机协调器。

取消使用核心 CancellationToken。CLI 映射中断信号与显式取消请求，SDK 由宿主触发；Windows 不依赖 Unix 专属信号。Linux SIGTERM 处理有限时间清理，Windows Service 由其宿主把停止请求传给 SDK／任务子进程。

强制终止后保留最近提交的版本，运行标记 interrupted。重启不会自动重放已提交工具。计划／澄清草稿已保存时可以恢复；未完成的模型流重新调用，并明确产生新的运行记录。

数据库超时与查询取消由驱动／数据库适配器实现；不能认为取消 Python 协程或关闭输出流就等于数据库已停止执行。

| 环境 | 部署约定 |
| --- | --- |
| 本地后端 | SDK 或任务子进程；每个项目显式 workspace，避免 cwd 决定输出位置 |
| Linux | 独立服务用户、绝对配置路径、本地持久目录；由现有 Worker／systemd 管理宿主 |
| Windows 后台 | 已有 Worker、服务宿主或计划任务调用；明确服务账号及路径，不依赖登录用户的映射盘和桌面 |

Python 包及驱动按平台安装；同一个源码包发布各平台可安装产物，不能把一个包含平台驱动的虚拟环境直接拷贝到另一操作系统。

## 9. 本地长期记忆与每日操作记忆

详细设计、来源比较与案例见 [Coder 记忆系统设计与研究依据](sql_coder_memory_design_20261112.md)。

### 9.1 两层结构

长期记忆是工作区内的正式 artifact，分为不可被摘要覆盖的 confirmation decision、可演化的业务 definition，以及独立的个人 preference。短期记忆是按用户时区生成的每日操作 MD，记录当天交互、SQL／文件修改、确认、失败、取消和未完成事项。

```text
<workspace>/
  artifacts/memory/
    INDEX.md
    decisions/<month>/<confirmation_event_id>.md
    definitions/<metric>.md
    preferences/<topic>.md
  daily/<year>/<month>/<date>.md
  state/runtime.sqlite
```

INDEX 和 SQLite 记忆索引可以重建，不能成为另一份可独立覆盖 artifact 的业务真值。SQLite 继续持有原有运行状态、提交台账和产物写出任务；每日文件与长期 artifact 均是必须报告写出状态的一等产物。

### 9.2 每次确认完整保存，应用范围分别判断

clarification hook 接受提交后直接记录问题原文、全部选项、所选 ID／标签或手工原话、确认人、时间、session/run/hook/submission 标识及关联 SQL／计划版本。持久记录不受现有 confirmed 最近 30 条视图或 MemoryManager 工作窗口限制。

同一次提交重试只产生一份证据，不同会话重用 q1 不会相互覆盖。用户改变选择或撤回时增加事件，不能抹掉原确认。

每个临时选择也长期保留证据，但只有明确可复用的业务定义才能进入长期口径。用户日常对话中的明确纠错和口径调整由模型判断并增量提取，不依赖固定关键词清洗，也不要求用户每次另说“记住”。已经明确的定义不重复索要保存许可。

### 9.3 口径版本与翻新

每条口径记录稳定 ID、范围、版本、来源、业务生效区间、系统知晓区间、业务时间依据、替代／纠错关系及最近确认时间。人工规则、指标、项目／渠道例外与个人偏好分开处理。

例如用户在 11 月 12 日说明“从 11 月 1 日起销售额扣退款”，旧规则仍可适用于此前区间，新规则从 11 月 1 日有效，系统知晓时间为 11 月 12 日。“历史一直应该扣退款，之前说错了”则属于追溯更正，不能当成从今天起的业务变化。

历史复现需要区分“按当时口径”“按现在口径重算”和“按当时已知信息”；跨规则切换期且缺少约定时，复用既有澄清机制。只在同范围、重叠有效区间发生实质冲突时问用户，不采用最近一句话无条件覆盖。

首版翻新由新确认、日常明确纠错、相关来源变化及每个项目新工作日首次运行按需触发，复用正常 run/resume 与 MemoryCoordinator；独立 memory refresh CLI 延期。复核日期不是失效日期；最近使用不等于用户重新确认，长期未用也不是自动删除的理由。无新证据不能由模型猜测业务已变。

### 9.4 每日操作 MD

每轮完成、暂停、失败或取消后增量写出，不等到午夜。每日文件包括简短摘要、带稳定事件 ID 的操作记录、口径变化索引和未完成事项；原始证据不被每日摘要覆盖。

短期默认读取今天、最近一个有活动的工作日及仍未完成事项的相关片段；旧每日文件归档而非次日删除。确认原文的长期来源由 decision artifact 保留。凭据、模型内部推理和整表数据不进入记忆。

### 9.5 接入生成与后台

每轮构建同一份 MemoryContext，先按项目／用户／数据源／业务范围／有效时间筛选，再判断相关性。规划、查询生成、SQL 修改和 SP 组合使用同一快照；SQL 版本记录实际使用的口径版本与来源。

YAML 与交互记忆发生实质冲突时核对，不能静默规定某种文件永远覆盖另一种。旧日摘要不得恢复已被替代的规则。未确认候选、模型建议、成功 SQL 或数据库样本不能作为用户确认。

后台翻新产生业务疑问时返回原有 pending checkpoint，由 resume 继续，不能等待终端输入。Linux、Windows、SDK 通过同一个 MemoryCoordinator 和 ArtifactStore 实现，不引入额外 SaaS 或常驻服务。

写出流程复用本地事务台账和稳定事件 ID，跨文件中断可补齐；不得把 SQLite 与多个文件声称为原子事务。并发修改同一口径时保留必要的版本比较，避免最后写入覆盖；不增加 hash 门禁。导出失败明确报告，不能声称已经记住。

### 9.6 研究依据与边界

方案借鉴 MemGPT 的分层上下文、Mem0 的提取与整合、Zep 的双时间、A-MEM 的主题笔记关联，以及 Claude Code、Copilot Memory、Letta 已落地的文件／来源／记忆块机制。论文、官方产品文档与本项目的具体设计判断在配套研究文档中分别标明。

一期用本地 artifact、结构索引与模型选择实现，不要求向量库或图数据库。验收采用真实业务回放，重点检查记忆更新和历史口径选择；不引用论文分数承诺本项目收益。

## 10. 开发拆分与验收顺序

| 阶段 | 主要工作 | 验收结果 |
| --- | --- | --- |
| P0：固定契约 | 14 个必做 CLI 命令及必要 SDK 能力、外围约束／默认值／异常契约、YAML、RuntimeConfig、RunRequest／DebugRequest、结果／事件和记忆产物；明确公共调用方，补齐已有设计评审中的运行／提交／发布语义 | CLI／SDK 共用契约；2 个便利入口可选，延期命令不计入验收；逐项明确约束所在层，排除主体内部规则，保留 Let it crash |
| P1：扫描与配置 | 在新项目迁移并打通 Reader → generate_knowledge → 内存 DD 映射 → convert_dd_to_yaml → 唯一 YAML；修正无取样、schema 和语义损失，抽离 ModelClient 和 DatabaseAdapter | 从用户数据库读表开始自动输出可直接供 Coder 使用的语义 YAML，无原系统依赖；默认无样本／无 LLM 仍走全链路，可选项失败不退回旁路 |
| P2：生成本地化 | 抽共享 Coder 核心、QueryGenerator 和 CTE 结构／依赖构造，移除 AskSQL HTTP 与全局字典依赖 | 可独立生成 SQL／SP，并按目标构造调试 SQL |
| P3：后台运行 | 按收敛契约实现 14 个必做 CLI 命令／必要 SDK 能力，共同应用接口、分段 debug、JSONL、SQLite、ArtifactStore、确认留档、每日 MD、恢复与取消 | 无 TTY 可调用；memory show 覆盖列表／正文／历史，recover 覆盖写出补齐／索引重建；异常链可见、未知异常直接失败、无外围自动重试／降级 |
| P4：口径记忆 | 作用域、双时间版本、日常提取、翻新、同一 MemoryContext 与失败恢复 | 新旧口径、临时例外与跨日会话回放正确 |
| P5：跨平台交付 | Linux、Windows 实际部署验证，驱动分包、示例、安装和调用文档 | 两个平台均完成扫描、生成、修改、恢复和文件输出 |

预计工作量应在 P0/P1 完成后核定；旧版“API 客户端方案”的工期不继续沿用。最大的工作量已变成查询生成器本地化与公共 Agent 解耦，而非 CLI 命令本身。

必要验证集中在：

1. 独立安装环境没有 Django、Redis、我方数据库或域名配置，也可完成完整链路。
2. 以临时真实数据库验证 scan 从读表到 convert_dd_to_yaml 的单一全链路；关闭取样时不读取业务行，仍执行语义分析和最终转换。取样／LLM 补充不改变最终出口。
3. scan 输出直接交给 Coder；关联、规则、虚拟表达式、零值、默认时间和枚举映射到生成提示词完整保留，PostgreSQL public 及限定表名正确。不以手工 YAML 或 mocked 扫描数据替代主链路验收。
4. 密码与模型密钥不进入 YAML、SQLite、日志、事件或产物；并行会话不串配置和语义。
5. 后台暂停点可跨进程继续，SQL 历史和 SP 查询节点依赖保持现有语义。
6. Linux、Windows 下测试无 TTY、中文空格路径、受限目录、导出失败、超时、正常取消和强制终止恢复。
7. 数据库只读能力通过实际数据库角色限制验证；声称支持的数据库与驱动组合逐个验证，不因扫描器有分支就宣称全平台支持。
8. 原 Web 和公共 Agent 的已有自检保持通过，不顺带扩张无关测试。
9. 超过 30 次确认、重复问题 ID 和提交重试不丢证据；临时选择不污染长期口径。
10. 新口径生效、追溯纠错、范围例外、历史重算、旧摘要与并发更新的业务回放正确。
11. daily／artifact 写出失败、跨文件中断、索引重建可恢复；模型无法判断时正确返回 pending。
12. CTE 多层／分叉依赖、多目标结果、UNION、选区坐标、缺参、SP 查询边界、超时取消和版本证据隔离通过实际验证。
13. 同一请求分别经 SDK 与 CLI 执行，核心结果、错误和产物引用语义一致；不经过命令行参数解析也能调用核心，无 input/print/sys.exit 或平台导入副作用。
14. 外部调用方仅凭结构化 pending 与提交内容即可完成澄清／计划恢复；不抓取终端文案，取消、调试及读取产物同样不依赖交互界面。
15. 不安装 Skill／MCP／插件依赖仍可运行全部独立版能力；读取上下文、分段调试和提交真实确认可复用既有接口。无需为了验收而提前实现平台适配器。
16. 已定义适配异常的 cause／traceback 和非零退出可见；未预料异常退出 1，不返回空 SQL／空样本／空记忆，也不自动重试或继续下一个调试目标。
17. 已交付命令与 --help 来自相同命令定义；按 14 个必做命令的完整工作流验收，2 个可选入口不阻塞交付；没有独立 record/refresh/summarize 命令仍能完成确认留档、口径翻新和每日 MD 写入。离线命令不要求外部连接，仅验证输入／异常／状态等有回归风险的集成路径，不为文案与简单参数数量增加重复断言。

新增验证脚本、测试、输出和开发文档全部放 reports/。第一批完整实测建议先覆盖一个明确的数据库类型与驱动组合，再逐步扩展其他类型。

## 11. 交付物

- 独立 Python 发行包，包含 coder CLI 和 Python SDK；按数据库／模型适配器提供可选依赖。
- 可独立使用的数据库扫描到 YAML 模块及示例。
- semantic.example.yaml、runtime.example.yaml、run.request.json 和 resume.request.json，不含真实凭据。
- Linux 与 Windows 后台调用示例、SDK 集成示例及结构化输出说明。
- 与宿主无关的应用接口、请求／结果／事件契约和兼容说明，包含未来 Skill／MCP 的适配边界；不包含平台适配实现。
- 14 个必做 CLI 命令／参数、2 个可选入口及合并／延期清单；外围 G01–G15 约束与资源默认值、异常传播及 Let it crash 验证结果。
- 长期 decision／definition／preference artifact、自动增量写入的每日操作 MD、memory show/forget 及必要 SDK 确认接口；不以维护类 CLI 延期削减自动记忆能力。
- CTE／SQL 分段调试 CLI／SDK、实际调试 SQL 与结果 evidence artifact。
- 记忆研究依据、真实业务回放集与口径变更验证报告。
- 复用清单、公共层兼容说明、必要自检与跨平台验证结果。

本方案中的请求／配置示例属于待实现契约，不是当前命令已支持的功能。

## 追加：完整参数迁移（2026-11-16）

`read_with_samples`、`generate_knowledge` 和 DatabaseKnowledgeGenerator 的完整分析方法及 12 组配置均纳入迁移。配置分为 `scan.reader`、`scan.generator`、`scan.knowledge`，新增可选 `scan.diagnostics`。CLI 明确参数优先于配置，scan 默认 0 行；原 Reader SDK 的 2000 行和 enrich_from_database 的 1000 行默认分别保留。原声明但未读的配置项保留原状态，原关闭的筛选字段分类调用不擅自启用。

完整清单、默认值、启用状态、示例和实现边界见 [参数迁移说明](semantic_extraction_migration_20261116.md)；全量配置位于 `examples/runtime.scan.full.example.yaml`。
