> 2026-11-20 最新修订：daily 在澄清完成、计划生成、计划修改／批准、SQL 正式提交这些原有业务时机同步调用模型总结，按 `<日期>.md` 只追加写入；口径更新保留一行引用。见 [Daily 模型总结与追加写入](daily_model_append_20261120.md)。
>
> 2026-11-20 当前修订：删除每轮 FINISH，接入 planner 按需调用的 update_memory；apply 直接执行 modify / add，业务事件同步写 daily，导入／恢复排除。工作区格式 v4，47 项回归中 40 项通过、7 项 MySQL 跳过，见 [操作式记忆与同步日志实现记录](event_log_model_memory_implementation_20261120.md)。真实模型效果待后续对话观察。
>
> 2026-11-19 修订：prepare 收敛为只读口径／查询约束筛选，列明有效期间交给 planner 判断；移除独立 evidence 运行链路、来源证明校验和记忆澄清门禁。旧 distill 写入及 v3 契约已由上述 2026-11-20 修订替代，历史记录见 [只读 prepare 实现记录](prepare_readonly_memory_20261119.md)。
>
> 2026-11-18 修订：0.2.0 已落地记忆模块优化，daily 为每轮模型摘要，长期知识支持四类，artifact 仅收录显式确认约束；SQL/plan/debug 改为工作记录。新版契约、迁移及 50 项回归结果见 [记忆模块实现记录](memory_module_implementation_20261118.md)。
>
> 2026-11-17 历史修订：0.1.2 按源程序等价迁移，覆盖下文旧版本扩展输出和采样默认说明，见 [等价契约](yaml_source_equivalence_20261117.md)。

# SQL Coder 独立项目：首轮迁移与实现记录

日期：2026-11-16。项目：`C:/Users/dell/PycharmProjects/sql-coder-cli`。状态：已建立独立项目并完成首轮可运行实现；尚不宣称主方案的全部生产验收通过。

同日后续需求修订：scan 已确定只走“读表 → AskSQL 既有语义构建 → 内存 DD → convert_dd_to_yaml → 语义 YAML”的自动单链路，详见 `convert_dd_to_yaml_reuse_plan_20261116.md`。以下物理 scanner 实现和原 11 项测试是首轮迁移历史，尚不能作为满足此新要求的证据；本次仅更新方案，生产代码未切换。

## 1. 原工程隔离与复制顺序

先创建同级新项目，再复制原始 Coder 核心及其依赖基线到 `reports/upstream_snapshot/20261116/`，之后仅在新项目适配。复制清单见 `source_copy_manifest_20261116.json`。没有修改原 AskSQL Coder、公共 Agent、数据库扫描器或 Web 接口，没有向原工程安装新项目。

已按原始字节逐一核对 21 个来源文件与复制基线，原文件均未变更；原工程 Git 工作区也另行检查。该核对是迁移验证，不是运行时 hash／指纹门禁。复制快照不进入安装 wheel，运行包中不存在 asksql、Django 或 Redis 导入。

## 2. 复用与适配

| 部分 | 本次处理 |
| --- | --- |
| CoderPlanner / CoderPolicy / CoderAgentSession | 从原核心复制；保留 ordinary/plan、general/sp、工具选择、草稿组合及修订逻辑 |
| 澄清与 Plan hooks | 复制后复用问题规范、提交解析与后钩子；Runtime 调用同一 resolver，没有另建一套计划批准判断 |
| SmartAgent | 抽取已有规划—工具—后钩子路径，保留 Step 与策略接口；未引入分析报表工具、Redis 和 Web 会话代码 |
| SQL 历史 | 复用版本引用与差异元数据算法，原 ORM 读取替换为本地仓储 |
| CTE／UNION | 复用原 lexical span、依赖分析和依赖闭包算法，新增面向 CLI 的目标及坐标适配；不调用原 Web 调试入口 |
| 数据扫描 | 迁移 read_with_samples、generate_knowledge、25 个分析方法及全部 12 组配置；单一 DD／convert_dd_to_yaml 出口；无采样不访问业务行、保留 public、不导出连接串 |
| 模型 | 使用用户配置的 Chat Completions；无我方 API、账号、模型配置库或自动重试。旧 AskSQL SQL 生成失败后的 writer fallback 不再位于运行路径 |
| 身份与 schema | 运行上下文改为 source_id、actor_id、session_id，移除原 customer/user/subject ID 依赖；语义直接加载 YAML |

SQLite 本地仓储、文件产物、模型／数据库适配器是新模块：原实现依赖 Django ORM、Web 用户／subject、缓存与项目全局配置，不能直接复用这些运行环境。新增模块只承担替换外围依赖的职责。

## 3. 当前可运行范围

- 14 个 CLI 入口及共享 Python SDK；init/config check 可选项未实现，延期维护命令没有占位实现。
- SQLite 元数据扫描与可选采样，语义 YAML 加载；PostgreSQL psycopg2 适配代码和 SQLAlchemy 扫描路径已加入，但未连接真实 PostgreSQL 验证。
- 本地模型调用、SQL 生成／修改／解释、澄清与计划确认、不可变 SQL/Plan 版本、导入导出。
- CTE／UNION／主查询／坐标选区的只读调试与预览；多目标首个错误即终止，保留已完成部分的证据。
- 明确区分 session、operation 和 run；跨进程 checkpoint、提交身份与回执、持久事件及分页读取；同一会话 OS 单写锁。
- 单进程内短事务串行及 SQLite WAL，避免取消观察线程与本进程写入互相碰撞；跨进程真实冲突直接暴露，不循环等待或自动重试。
- 配置绑定保存非敏感数据库目标，恢复时核对原绑定；数据库／模型凭据不进入语义、持久上下文或提示词。
- 每次用户提交的原始问题、完整选项、选择／手工原话及来源保存在长期 decision artifact；近期 confirmed 仍是核心工作视图，不能替代持久证据。
- 定义版本保留业务生效时间、记录时间、范围、动作及来源；新增口径进入新版本。按业务时间和知晓时点查询，局部范围优先于同主题的全局定义。
- 每轮口径提取与按需翻新、每日 MD 增量写出及最近活动日读取；语义或口径实质冲突复用 pending。
- immutable definition 文件原子写出为该修订的发布点，SQLite 索引可显式重建；受管产物 outbox 中断后显式 recover，既有 SQL/LLM 工具不重放。
- CLI 已知异常只在外层呈现；SDK 继续抛出 cause；未知异常不返回空值。错误路径记录失败不会再次偷偷尝试失败的 SQL 产物写出。

## 4. 实测与产物

在 Windows / Python 3.12.5 下完成独立 wheel 构建，并将 wheel 安装到全新虚拟环境。测试从 reports/ 运行，使用安装包而非 editable src，验证包中没有原工程运行依赖。

原有 11 个核心集成用例覆盖：

1. 生成、版本保存、恢复新版本、文件导出及离线 CLI 状态读取。
2. CTE 依赖补齐、UNION、CRLF 源文件和只读执行。
3. 澄清跨轮恢复、原始手工回答与选项完整保存、同提交幂等。
4. 计划审核、批准实现及历史 Plan 恢复后重新审核。
5. 新旧业务生效日期、口径修订链、索引重建及遗忘后不从索引恢复。
6. 数据源绑定改变时明确失败。
7. 真正 CLI 子进程 → 本地 HTTP SSE 协议桩 → 模型适配器 → 原核心的生成链路。
8. 多目标调试第二个目标失败时保留第一个证据，不执行后续目标。
9. 取消观察路径实际中止正在执行的 SQLite 递归查询。
10. SQL 版本提交后的文件写出故障、显式补写及继续任务，不重复提交 SQL 版本。
11. 任务执行中重投相同提交身份，返回原接受状态，不创建第二个会话／尝试。

证据文件：

- `verification_output/integration_20261116.txt`：隔离 wheel 环境的执行输出。
- `verification_output/source_isolation_20261116.json`：原文件比较、运行时导入及 wheel 快照排除检查。
- `dist/sql_coder_cli-0.1.0-py3-none-any.whl`：本地构建包，不表示完成所有平台／数据库验收。

这些用例验证行为与协议，不证明真实 LLM 的 SQL 正确率或业务口径识别效果。

## 5. 实现边界与待完成验收

| 项目 | 当前边界／后续工作 |
| --- | --- |
| 真模型与真业务库 | 未使用任何用户密钥或生产数据库；Chat Completions 实测为本机 HTTP 协议桩。需要按用户实际模型、数据库和任务完成业务回放 |
| scan 唯一语义链路 | 已在新项目贯通 Reader、generate_knowledge、内存 DD 及 convert_dd_to_yaml；原物理 YAML 旁路已移除。同步 scan 尚无分阶段进度或持久扫描取消；真实 PostgreSQL、生产人工语义回放待验收 |
| PostgreSQL／Linux | 已提供适配与调用样例，但尚未进行真实连接、取消及 Linux 部署验证；其他数据库明确不支持，不偷偷更换驱动 |
| memory forget | 已删除目标记忆／派生索引及相关 outbox，清理活动上下文和关联每日投影并保存遗忘记录；原始交互审计、历史 SQL 和外部副本未被抹除。当前明确返回 partial、退出 5，不能当成彻底的数据擦除成功；完整审计擦除仍需单独完成 |
| 记忆效果 | 已实现基本提取、双时间视图和局部范围选择；复杂追溯更正、多来源冲突、跨版本候选、到期复核与新工作日摘要质量仍需固定业务集回放完善。没有使用论文成绩替代验收 |
| 存储规模 | 当前 records 是简单本地 SQLite JSON 台账，部分读取按类别扫描；大规模事件分页和记忆检索应基于实测再优化，不预建向量库／分布式服务 |
| 外部导出失败 | 已提交 SQL 仍可通过 export 显式重导出；recover 负责受管 outbox，不承诺任意外部编辑器文件的自动修复或双向同步 |
| 用户输出与取消 | 已测机器输出、无 TTY 调用及 SQLite 执行取消；真实模型阻塞读和 PostgreSQL 取消的时效仍须实测，requested 不冒充执行已经停止 |
| 长期升级 | 格式版本已固定，不支持的版本直接失败；旧版工作区升级策略需在首次格式变更时明确，实现中没有隐式迁移／回退 |

原方案中的 Skill／MCP／HTTP／插件安装、可移植记忆包、历史日报重摘要不在本轮实现范围。全部后续工作继续在此新项目进行，原 AskSQL 不回写。

## 追加：完整抽取迁移已落地

新增 `extraction/data_source.py`、`knowledge.py`、`defaults.py`、`settings.py`、`helpers.py`、`dd_export.py`，替换 scanner 编排，适配原生 tables 消费端和 CLI 发布。全部构造参数与配置层均可见于 [迁移说明](semantic_extraction_migration_20261116.md) 和 `examples/runtime.scan.full.example.yaml`。

新增 9 个语义抽取／发布边界用例，与原 11 个集成用例合计 20 个。`verification_output/extraction_parameters_20261116.json` 对照原配置的 12 组默认值及 25 个方法。完整结果在隔离 wheel 环境重跑，证据输出沿用 `verification_output/integration_20261116.txt`。

原声明但未读的配置项和原关闭的筛选分类调用未擅自激活。原 AskSQL 源文件与复制基线保持一致。真实 PostgreSQL／Linux／真实 LLM 及生产体量扫描尚未验收。

## 2026-11-17：MySQL 增量更新

0.1.1 已新增 MySQL 业务库连接、元数据扫描、样本观测、CTE 调试、只读超时与取消，安装入口为可选依赖 `[mysql]`；本地 memory 仍使用 SQLite。此前“其他数据库明确不支持”是 0.1.0 的历史边界，当前 MySQL 支持范围和 27 个回归用例证据见 [MySQL 接入记录](mysql_support_20261117.md)。原 AskSQL 未修改。
