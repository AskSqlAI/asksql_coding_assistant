> 2026-11-17 当前修订：0.1.2 按源程序等价迁移，覆盖下文旧版本扩展输出和采样默认说明，见 [当前等价契约](yaml_source_equivalence_20261117.md)。

> 独立项目设计基线副本（2026-11-16）。当前代码完成与验证范围见 [实现记录](implementation_status_20261116.md)；下文设计条目不代表全部已验收。

# 独立 Coder：CLI 全量指令与外围约束

日期：2026-11-14；最后修订：2026-11-16。状态：开发契约，具体实现范围见实现记录。配套开发方案：sql_coder_standalone_cli_plan_v3_20261112.md。

本文是本期 CLI 的完整清单，也是独立程序外围门禁／约束的统一说明。旧方案中的零散命令示意如有差异，以本文为准；不表示这些命令当前已经实现。

2026-11-16 收敛：首版必做 14 个操作命令，2 个便利命令可选；原 25 项中的其他入口分别合并、取消或延期。确认留档、口径自动翻新和每日 MD 写入仍属首版能力，不能因删减命令而删减这些运行行为。本次只调整交付范围及入口，不增加 HTTP／MCP 服务或核心门禁。

2026-11-16 scan 补充契约：只走 AskSQL 读表／语义构建／内存 DD 映射／convert_dd_to_yaml 的单一自动链路，最终输出 tables 语义 YAML。默认仍不取样、不调用 LLM，但语义构建和最终转换必须执行；新项目已贯通此链路，原 AskSQL 未改；当前验证范围见参数迁移说明。

## 1. 范围与 Let it crash

约束范围包括 CLI 解析、配置、数据库／LLM 连接适配、工作区与文件、会话存储、产物写出和外部调用契约。按“排除 Coder 主体代码”理解用户要求：不盘点、不新增、不修改核心规划、工具预算、Plan 覆盖率、SQL 生成／修复判断等内部规则，也不据此清理现有核心行为。

Let it crash 是错误处理原则，不等于遇到无效参数仍继续执行：必要的类型、引用和资源边界只在所属层检查一次；不满足就抛出有原因的异常，不修补输入、不静默降级、不伪装成功。

- SDK：异常向调用方抛出，保留原异常链；不默认将异常转换为可忽略的空结果。
- CLI：只在最外层适配已定义的参数／依赖／写出异常，记录 traceback 和错误类型后以非零退出；内层不层层 try/except。
- 未预料的程序异常直接向上抛出，由 Python 打印 traceback，以 1 退出；不 catch Exception 后返回默认值或继续处理下一个目标。
- 澄清、计划审核和用户取消属于明确状态，不拿异常兜底替代这些业务状态。
- finally 只做资源释放，不标记成功、不隐式重试。错误报告或状态保存本身失败时也暴露异常，不保证任何故障下都能写出结束事件。
- 扫描、查询、文件写出和可选 SDK 缺失，均不自动换驱动、模型、路径、编码、存储或数据源。

## 2. 完整命令清单

### 2.1 首版必做：14 个操作命令

另有顶层及已交付命令的 --help、顶层 --version。编号沿用原清单以便追溯，不代表开发顺序。下表为首版必做范围；第 2.2 节可选项不阻塞交付，第 2.3 节延期入口不提前实现或预留空命令。

| 编号 | 命令 | 关键入参／模式 | 结果与副作用 |
| --- | --- | --- | --- |
| C03 | coder scan | --config FILE --output FILE；可选 --schema NAME（可重复）、--table NAME（可重复）、--sample-rows N、--enrich、--overwrite | 自动完成读表 → AskSQL 既有语义构建 → 内存 DD 映射 → convert_dd_to_yaml → 唯一 tables YAML；默认无取样／无 LLM但不跳过语义构建，--enrich 仅增加模型候选 |
| C04 | coder chat | --config FILE；新会话 --semantic FILE，继续会话 --session ID；可选 --mode、--coding-profile、--language | 交互式终端，底层仍调用 run/resume；不另建记忆或状态机 |
| C05 | coder run | --config FILE；业务问题位置参数或 --request FILE/- 二选一；位置参数模式新会话 --semantic FILE、继续会话 --session ID，可选 --mode、--coding-profile、--language | 一次生成／修改／解释任务，返回结果或 pending；运行中不等待终端输入 |
| C06 | coder resume | --config FILE --request FILE/- | 根据 session、checkpoint 和 action 回答问题、批准／修改计划或取消待确认项 |
| C07 | coder status | --run ID 或 --session ID 二选一 | 读取运行／会话状态、pending 和已提交产物引用；不连接业务数据库或 LLM |
| C08 | coder cancel | --run ID | 向指定运行提交取消请求；只回执 requested，不提前声称数据库／运行已停止 |
| C09 | coder debug | --config FILE；--sql-file FILE 或 --session ID [--sql-version N]；目标及其他参数见第 5 节 | 列片段、预览或执行只读目标；结果关联版本并记录证据 |
| C10 | coder history | --session ID；可选 --kind sql/plan、--version N | 列出不可变历史或读取指定版本及差异／来源；无网络调用 |
| C11 | coder restore | --session ID --kind sql/plan --version N | 从历史创建新当前版本，不倒写历史；恢复 Plan 沿用原审核流程 |
| C12 | coder import | --session ID --kind sql/semantic --input FILE | 显式导入已有 SQL 或替换会话语义快照；建立新版本，语义变化交既有流程判断影响 |
| C13 | coder export | --artifact ID --output FILE；可选 --overwrite、--newline lf/crlf | 导出指定 SQL／计划／调试证据／查询结果；不推断“最近的文件”或重新生成 |
| C14 | coder recover | --run ID 或 --memory-index，二选一 | --run 对已停止运行补齐台账中未完成的产物写出并修正中断状态；--memory-index 仅重建当前工作区的派生记忆索引。两种模式均不执行 SQL 或调用 LLM |
| C16 | coder memory show | 可选 --artifact ID、--type decision/definition/preference、--query TEXT、--history、--revision ID、--as-of TIME、--known-at TIME；模式见下文 | 无 ID 时列出／检索当前项目可见记忆，有 ID 时读取正文、来源或修订链；不更新“确认时间” |
| C22 | coder memory forget | --artifact ID 或 --request FILE/- 二选一 | 明确永久遗忘目标与其派生引用，返回已清理和未能清理的范围；失败立即暴露，不作全库模糊删除 |

memory show 的模式：不指定 --artifact 时返回引用与范围列表，支持 --type／--query 筛选和 --as-of／--known-at 时点；指定 --artifact 时读取正文、指定修订或时点视图，--history 改为读取该 artifact 的修订链与替代／纠错证据。--type／--query 仅用于列表，--history／--revision 必须有 --artifact；--history 不与 --revision／--as-of／--known-at 混用。文本检索本身不调用 LLM，也不自动更新口径。

recover --memory-index 复用原索引重建能力，只读取已发布 artifact 及既有遗忘记录，不改写确认、定义、每日 MD 或发布状态，不恢复已遗忘内容。它不能代替基于新证据的口径翻新；索引损坏时直接报错并由用户显式调用此入口，不在普通读取时自动兜底重建。

各命令均按所需依赖加载：history、export、status、memory show、recover 等离线操作不能因为未配置 LLM 或数据库连接而拒绝工作。

scan 的链路、复用模块及验收以 [convert_dd_to_yaml 单链路方案](convert_dd_to_yaml_reuse_plan_20261116.md) 第 5–7 节为准。用户仅提供自己的数据库／模型配置和目标范围，不需先准备原 AskSQL 导出的 YAML 或字典快照。不开 --enrich 不代表跳过确定性的语义抽取；不设物理 YAML、旧导出器或失败降级出口。数据读取、语义分析、映射、转换或写出任一步失败，整次 scan 非零退出。

### 2.2 可选：2 个便利命令

已有样例文件和配置解析可完成初始化及必要检查；以下入口只改善使用便利性，复用同一实现，不阻塞首版验收。

| 编号 | 命令 | 关键入参／模式 | 结果与副作用 |
| --- | --- | --- | --- |
| C01 | coder init | --directory DIR | 创建工作区、目录和不含密钥的配置／请求样例；已有目标不覆盖 |
| C02 | coder config check | --config FILE；可选 --connections database 或 llm | 默认离线检查配置结构；指定探测对象才真实连接，不启动全流程自检 |

未交付时由文档指导用户创建工作目录、复制样例并填写私有配置，各业务命令仍使用同一配置解析器。不能为实现 config check 增加运行前全量连通测试。

### 2.3 原清单中其他入口的去向

| 原编号／命令 | 首版决定 | 能力承接与开发边界 |
| --- | --- | --- |
| C15 memory list | 合并 | 用 memory show 无 --artifact 的列表／检索模式 |
| C17 memory history | 合并 | 用 memory show --artifact ID --history |
| C23 memory reindex | 合并 | 用 recover --memory-index；只重建派生索引 |
| C24 daily show | 取消独立命令 | 每日 MD 是普通文件，直接用编辑器或文件工具读取；日常写入与读取上下文的能力保留 |
| C18 memory record | 延期 CLI | 首版通过 run/resume 自动记录确认；MemoryCoordinator／SDK 的真实用户事件接收能力保留，供宿主与后续适配复用 |
| C19 memory refresh | 延期手动批量维护入口 | 每轮交互、新确认、明确纠错、相关来源变化及新工作日按需翻新仍必做；不另建维护循环或后台调度器 |
| C20 memory import | 延期 | 首版口径调整通过 run/resume 进入同一确认与版本流程；不承诺编辑受管文件后自动接入或跨工作区导入 |
| C21 memory export | 延期 | 首版 artifact 可直接阅读、复制，并随工作区备份；可移植包、来源／版本打包及跨工作区迁移后续评估 |
| C25 daily summarize | 延期手动重摘要入口 | 每轮增量写入每日摘要、事件、口径索引和未完成事项仍必做；不先做历史日期批量重摘要 |

SDK 不因旧清单而为每个延期 CLI 增加等价公开方法；首版保留实际运行需要的确认记录、口径提取、按需翻新和索引重建应用能力。后续按真实宿主需求增加薄入口，不在核心内预建插件平台。

### 2.4 用工作流验收入口是否足够

| 场景 | 使用路径 | 必须保留的能力 |
| --- | --- | --- |
| 首次接入、生成与确认 | 复制样例配置（或可选 init/config check）→ scan → chat；后端使用 run → status → resume，需中止时 cancel | 使用自己的数据库／LLM；确认自动留档，无需另调 memory record |
| 修改已有 SQL、定位错误、回退交付 | run 携带 input_sql_file 建新会话，或 import 更新已有会话 → debug 列片段／预览／执行 → run 修改 → history → 必要时 restore → export | CTE 分段调试、版本与证据复用同一运行时 |
| 跨天口径变化与存储故障 | run/resume 提交新口径 → 自动更新长期 artifact 与每日 MD → memory show 检索／读历史；明确遗忘用 memory forget；写出中断用 recover --run ID，索引需重建用 recover --memory-index | 自动翻新与持久写入不依赖手工维护命令；恢复不重新调用模型、不重跑 SQL |

### 通用选项

| 选项 | 适用范围与规则 |
| --- | --- |
| --help | 顶层、已交付命令及 memory 分组；实现可选 config check 时包含 config 分组；展示本层完整参数，不连接外部服务 |
| --version | 仅顶层，返回发行包版本，不做更新检查 |
| --config FILE | 需要运行配置的命令显式给出；也可由 CODER_CONFIG 指向。显式参数优先；两者都没有时不猜测多个配置文件 |
| --workspace DIR | 访问本地状态／产物的命令需要；可替代仅为提供 workspace 而加载配置。两者都提供时显式值优先 |
| --format text/json/jsonl | chat 为 text；其他操作默认 json，可选 text；run/resume/scan/debug/recover 才额外支持 jsonl，不支持的组合直接报参数错误 |
| --request FILE/- | 仅清单标注的命令；- 表示标准输入的一个完整 UTF-8 JSON 对象，不是交互式逐行问答 |

chat／run 位置参数模式的 --mode 为 ordinary/plan，--coding-profile 为 general/sp，--language 为 chinese/english；省略时取已有会话或新会话的 RuntimeConfig。--request 模式的这些业务选项写在 JSON 中，与 CLI 覆盖项互斥。resume 不改模式或编码类型；改变工作目标使用正常 run。

没有 CLI 参数时显示帮助并退出 0，不暗中进入 chat；进入交互必须显式使用 chat。--help/--version 不要求工作区或配置。chat 在无 TTY 环境直接拒绝，不自动改成 run。

配置中的相对路径以配置文件目录为基准；CLI 显式路径以启动时的 cwd 为基准并在入口解析；产物请求中的相对路径以解析后的 workspace 为基准。SDK 由宿主明确传 base directory。

不提供明文 --password/--api-key；配置按原方案使用私有文件引用、环境变量或 SDK 对象。项目、数据源、用户和时区从同一 RuntimeConfig／宿主上下文读取，不为每个命令另造一套身份开关。

### 不另设的重复入口

- 不设 approve：计划批准通过 resume 的 approve_plan action。
- 不设 fix/explain：使用 run 的 instruction 或结构化 request_intent。
- 不设 query/test：整条只读查询使用 debug 的 main 目标；同一个执行器返回查询数据。
- 不设 save：SQL 提交由既有运行逻辑负责，外部文件写出由 export 负责。
- 不设 retry-all/force-continue：失败不会自动继续；recover 只处理台账写出／中断状态或派生记忆索引，不重跑 SQL／LLM。
- 不设 serve/mcp/plugin-install/login/publish：不扩大本期平台适配范围。

## 3. run / resume 与输入优先级

run 的自然语言位置参数与 --request 互斥。位置参数不做 trim、正则、截断或改写；空白等表达由模型理解。结构化请求缺少 instruction 或类型错误属于契约错误，与“模型认为问题不明确”不同。

新会话需要语义文件；继续会话默认使用其保存的快照。--session 与 --semantic 同时出现时明确报参数冲突，替换语义统一走 import --kind semantic，避免一次普通请求暗中改口径。

业务问题可在 --request 中携带 session_id、input_sql_file、output 和 request_intent；已经用 --request 时，CLI 不再提供另一套 --session/--semantic/--mode 等业务覆盖项。首次请求的 semantic_file 写在请求中，CLI --semantic 只服务位置参数模式。配置位置、workspace 与输出格式属于调用外层，仍可显式传入。

```json
{
  "request_id": "job-001",
  "instruction": "统计本月各区域销售额",
  "semantic_file": "semantic.yaml",
  "session_id": null,
  "request_intent": "auto",
  "output": {"sql_file": "artifacts/sales.sql"}
}
```

resume 示例：

```json
{
  "session_id": "session_1",
  "checkpoint_id": "hook_1",
  "action": "answer",
  "answers": [
    {"question_id": "q1", "answer_type": "choice", "option_id": "option_2"}
  ]
}
```

action 为 answer、approve_plan、revise_plan、cancel_pending。approve_plan 必须带 plan_version；revise_plan 带用户原始 instruction。action 对应的原有 hook／Plan 内部规则不在本文新增或修改。

首版口径自动翻新发生在 run/resume 或 SDK 对应运行流程内，实质冲突使用同一 session_id、checkpoint_id 与 pending 契约，由 resume 继续。以后增加手动翻新入口时再复用此契约，不在本期为延期命令新增 operation 或恢复状态机。

同一提交重试沿用原 submission/request 身份，用原有事务引用避免重复提交；不追加内容 hash 门禁，也不因问题文本相同就忽略新请求。缺字段、未知 ID、已消费的 checkpoint 等契约问题在所属边界报错，不换一个 pending 猜着恢复。

## 4. CLI 与错误的统一出口

| 退出码 | 意义 | 错误处理 |
| --- | --- | --- |
| 0 | 本次命令成功完成，或帮助／版本输出 | 不能用来表示 pending、失败或部分调试成功 |
| 1 | 未预料的程序异常 | 原异常继续抛出，stderr 保留 traceback；不套成业务空结果 |
| 2 | 已定义的 CLI／配置／输入契约错误 | 参数解析错误显示用法；文件解析／配置异常保留原因与异常链 |
| 3 | 等待澄清或计划审核 | 返回 pending 与恢复引用，是明确业务状态 |
| 4 | 已定义的数据库／LLM 适配异常 | 外层记录一次 traceback，报告错误类型后退出，不自动重试或降级 |
| 5 | 已定义的本地存储／产物写出失败 | 报告已提交的版本与失败范围，然后退出；不改写成功状态 |
| 130 | 用户主动中断／完成协作取消 | 有条件释放资源；仅取消请求回执不冒充已取消执行 |

SDK 不使用退出码，直接抛出对应异常；CLI 的已定义异常映射仅位于最外层。若输出或状态存储本身故障，不能保证完整 JSON／结束事件，此时宿主结合非零退出与 stderr 判断失败；缺少结束事件不代表没有发生提交，先查 status／提交台账再决定后续动作。

有限的机器错误回执属于异常的外部呈现，不是吞错：原 traceback 和 cause 不能丢弃，不把错误结果交回通用业务循环当成“可以继续”。未知异常不被笼统改成 4/5。

debug 多目标中任何解析、连接或执行异常立即终止本次命令，不为收齐所有结果而继续执行后面的目标。已经完成的片段保留 partial 标记和证据引用，整次命令仍失败；正常返回零行属于成功查询，不是异常。

## 5. debug 的完整选项

- SQL 来源：--sql-file FILE 或 --session ID [--sql-version N]，二选一；会话不指定版本时在命令启动时固定当前版本。
- 定位：--cte NAME（可重复）、--branch N（可重复，一基）、--range START_LINE:START_COL-END_LINE:END_COL、--main，四组选一。--range 为一基 Unicode 码点行列、尾端不包含，保持原文／CRLF 的位置映射；同名 CTE 无法唯一定位时返回明确候选错误。
- --list-segments：只列结构，不接受定位／执行选项，不连接数据库。
- --preview：有明确目标时只构造 SQL，不执行；不与 --list-segments 叠加。
- --results last/all：仅多个 CTE 目标有效，默认 last，保留已有选择语义；all 对每个目标返回结果。
- --params FILE：UTF-8 JSON 参数对象；无参数的查询可省略，缺少必需测试参数立即报错，不编造值。
- --row-limit N、--timeout-seconds N：显式覆盖当前命令的返回行数和数据库语句超时，正值；不永久修改配置。

选择位置不合法、不支持的结构、方言缺能力、缺参均失败，不改跑整条 SQL，不偷偷内联／改写成另一种结果语义。已有 CTE 构造算法的内部判断仍在其原模块，本文只定义外围如何暴露结果与异常。

## 6. 外围门禁／约束清单

这是一份必要约束清单，不是再叠一套准入系统。实施时以此对照：不在各层重复校验同一内容，不增加未列出的外围门禁来迁就新平台。

### 必要的输入、存储和调用边界

| ID | 约束／适用命令 | 默认／是否可改 | 所属层与失败行为 |
| --- | --- | --- | --- |
| G01 | 命令、参数类型、互斥选项、正值资源参数；全部 CLI | 本文契约，不设绕过开关 | CLI 解析一次；错误退出 2，不修补参数 |
| G02 | 所需配置字段、秘密引用与指定驱动／模型协议；使用这些依赖的命令 | 只检查该命令依赖；不强制全量配置 | 配置解析／适配器一次；缺失直接抛错，不默认连我方或换模型 |
| G03 | JSON／YAML 结构与契约版本；run/resume/import 及 SDK 确认事件 | 支持的版本明确；无自动猜格式 | 文档解析层失败即停止，不试多种编码或把错误内容当自然语言继续 |
| G04 | 产物、会话、checkpoint、SQL／记忆版本引用；状态／运行／恢复命令 | 原有身份／版本关系，不设 hash | 仓储和已有恢复入口检查；找不到或冲突就报错，不替用户挑最近一个 |
| G05 | workspace、项目／用户／数据源作用域；访问状态与记忆的命令 | 来自用户配置／宿主，不由模型提升 | 入口上下文和仓储约束；不跨项目默认搜索或替换身份；不另造账号／许可服务 |
| G06 | 输出路径、目录权限、显式外部目标；写出命令 | 模型相对路径留在 workspace；用户可显式指定外部文件 | ArtifactStore 解析真实路径并执行原生 I/O；权限等失败退出，不退回 temp 或桌面 |
| G07 | 用户导出文件不静默覆盖；scan/export 及可选 init | scan/export 允许 --overwrite；若交付 init 则已有目标不覆盖 | 文件层一次检查；冲突抛错，不交互询问。内部受管 artifact 的版本更新走既有原子替换，不套用户导出规则 |
| G08 | 同一会话单写、同一记忆修订的并发冲突；修改类命令 | 本地事务／必要短锁；不加 Redis 租约 | 仓储层失败立即返回冲突，锁忙不做程序级循环重试；模型调用不持长事务 |
| G09 | SQL／Plan／记忆旧版本不可原地覆盖；restore/import/run/resume 及 SDK 确认写入 | 新版本引用旧版本，沿用已定状态语义 | 仓储／ArtifactStore 失败抛出；不篡改旧证据，不发明新的核心审批条件 |
| G10 | 正式只读数据库角色／连接；scan/debug/取样 | 本期只读边界，不提供 --unsafe／写库 execute | DatabaseAdapter 使用用户只读连接及支持的数据库只读机制；能力不明或失败即报错；不能只看 SELECT 首词就宣称只读 |
| G11 | 固定选区、缺参、方言能力；debug | 第 5 节规则，无改跑整条查询开关 | 目标适配／构造接口一次失败；不生成替代参数，不自动试跑其他查询 |
| G12 | 凭据不进入参数、提示词、产物与日志；使用配置／事件的命令 | 始终成立 | 凭据分层持有，输出仅脱敏已知敏感字段；保留异常链和堆栈，不改用户业务输入 |
| G13 | stdout 结构化输出、pending 非交互、日志 stderr；后台命令 | chat 单独 text；不自动读取终端 | CLI 外层负责；管道／写出失败直接暴露，不回退成普通 print 或空 JSON |
| G14 | 实际用户确认与来源引用；run/resume 及 SDK 确认事件 | 使用已有确认身份，不加“保存记忆再确认” | 结构／来源身份在入口校验；自然语言口径由既有 MemoryCoordinator 判断。本文不扩展其内部冲突决策 |
| G15 | 跨文件写出真实回执；run/resume/recover/记忆写入 | SQLite 与多个文件不宣称同一原子事务 | 失败保留原提交台账并抛错；后续显式 recover 补写，不能后台无限自愈或称已记住 |

G04/G08/G09/G14 只描述外围对已有身份、版本与确认接口的必要使用，不重新设计 Coder 主体的 Plan 审核、工具策略或记忆语义判断。

### 用户可配置的资源与使用约束

| 配置项 | 默认值 | 覆盖方式 | 失败／达到边界的行为 |
| --- | --- | --- | --- |
| database.connect_timeout_seconds | 10 秒 | 配置文件／SDK | 驱动连接失败抛出；不自动换库或重连 |
| database.statement_timeout_seconds | 30 秒 | 配置／SDK，debug --timeout-seconds | 使用已支持的驱动／数据库取消机制；超时抛出，不以宿主超时伪装数据库已停止 |
| llm.timeout_seconds | 120 秒，包含适配器定义的完整调用截止时间 | 配置／SDK | 超时失败；流结束前不能以部分 SQL 提交成功 |
| 外围连接／请求自动重试 | 0 次 | 本期无 CLI 开关；显式配置 SDK／HTTP 客户端关闭其自动重试 | 数据库／LLM／文件失败直接抛出；不影响现有核心内部明确的模型决策规则 |
| data_access.max_rows | 100 行 | 配置／SDK，debug --row-limit | 有界读取 N+1 识别截断，结果注明 truncated 与返回行数；不伪装总行数 |
| data_access.max_result_bytes | 1048576 字节 | 配置／SDK | 在序列化后的结果数据载荷达到预算时停止读行并标明截断；单行放不下可返回 0 行并说明，不把执行异常当作截断 |
| data_access.sampling_enabled | false | 配置／SDK；scan 的 reader.sample_size 或显式 --sample-rows N>0 授权该次取样 | 未启用时只读取结构与注释等元数据，不读取业务行；同一语义构建／转换链路仍执行，不伪造枚举／样本 |
| scan 的取样／模型补充 | sample-rows=0，enrich=false | scan.reader.sample_size、scan --sample-rows N、--enrich | 默认已有注释语义分析与 convert_dd_to_yaml 必须执行；显式取样／模型补充失败直接退出，不切回物理 YAML 或把候选当确认 |
| memory.enabled | true | 配置／SDK | 用户关闭时明确显示关闭且不写长期／每日记忆；启用后写出失败不能自动关闭记忆继续 |
| memory.review.default_interval_days | 30 天，仅复核提醒 | 配置／每条口径设置 | 不作为自动失效／删除 TTL，不因超期追加本次运行门禁 |
| memory.embeddings | disabled | 后续显式配置用户服务；不是本期必选项 | 启用后依赖失败就报错，不悄悄换我方或另一种检索实现 |
| memory.timezone | 必须由项目配置／宿主提供 | 配置／SDK；示例 Asia/Shanghai 不是所有用户的默认 | 时区非法直接报错，不用服务器时区猜业务日期 |
| 导出文本换行 | lf | export --newline lf/crlf | 仅导出时转换；调试定位使用未转换的 SQL 快照 |

参数范围只检查类型／正值和当前驱动明确支持的能力，不额外发明最大命令长度、表数量、确认数量或用户文本长度上限。结果有界是已声明的输出契约，和截断用户自然语言、吞掉错误不同。

## 7. 明确不增加的机制

外围不增加：运行前全库扫描／全模型连通测试、Git clean／commit 门禁、文件内容 hash／指纹审批、每次调试重新审批、记忆置信度分数门禁、自动改字段／重写问题、猜编码、多数据源回退、自动创建临时数据库、自动切模型和自动发布插件。

不为简单命令参数加多套守卫，不从外围重做核心 SQL／Plan 的语义验证。程序员错误不能通过默认值、空字典、空 SQL、空样本或“继续下一条”藏起来。

人工接管只用于本来就需要用户决定的口径、计划和身份冲突，复用原 pending；外部调用失败不转成“请用户随便点确认就继续”。

## 8. 验收与文档一致性

P0 固化 14 个必做命令、必要 SDK 能力及参数／异常契约，P3 做必要集成验证；2 个可选入口不阻塞验收，延期入口不计入首版交付。实现完成后从同一个命令定义生成 --help／命令参考，不能另维护一套只为测试通过的参数镜像。

只验证真正存在回归风险的路径：异常原链可见、退出码与 pending 区分、无自动重试、离线命令不连网、互斥输入不歧义、取消不谎报完成、并发不覆盖、recover 不重跑 SQL，以及启用记忆时写出失败不伪装成功。说明性参数和帮助文案不专门增加断言凑覆盖率。

按第 2.4 节工作流验证原功能覆盖：memory show 的列表／正文／历史模式、recover 的写出补齐／索引重建，以及无需独立 record/refresh/summarize 命令即可保存确认、更新口径和每日 MD。命令收敛不表示此前设计评审中的运行恢复、提交身份或 artifact 发布一致性问题已解决，仍按该评审在 P0 补齐。

scan 主验收必须从真实临时数据库读表开始，经过知识构建、内存 DD、convert_dd_to_yaml 后生成文件，再直接交给 Coder。默认、显式取样和模型补充三个用法共用一个出口；对转换失败验证非零退出且无成功产物，不能只测手工 YAML 加载或模拟 Reader。

本次只更新 reports/ 中的方案和契约，不新增实现代码／测试，不声称 CLI 或这些配置已经可用。

## 追加：scan 参数契约（2026-11-16）

不增加 CLI 命令。`--sample-rows` 未传时读取 `scan.reader.sample_size`，均未配置则为 0；显式 0 覆盖配置中的正数。`--schema`／`--table` 优先于 reader 内的范围。`scan.generator` 承接 language、model_name、model_ai_name、model_description；`scan.knowledge` 承接 12 组原配置，缺项使用原值，0／false／空列表保留。可选 diagnostics 路径以配置文件目录解析。

原程序的未读配置和关闭的分类分支继续保留，不将调整后没有效果的项描述为已启用能力。完整清单见 [参数迁移说明](semantic_extraction_migration_20261116.md)。全部读取和转换失败直接向外抛出，不新增重试、指纹或第二导出器。
