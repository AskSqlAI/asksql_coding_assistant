# Prepare 只读筛选与 evidence 移除

日期：2026-11-19。此记录覆盖同日早先的上下文精简方案。SQLite 工作区格式升级为 3。

## 最终职责

`用户问题 → prepare 筛选口径与查询约束 → planner 决定如何使用 → 执行 → distill 写 daily / longterm / artifact`

复用现有 MemoryCoordinator、turn / daily、submission、口径版本台账、outbox 和执行器，没有新建执行链路。

prepare 模型输入只有四个字段：

| 字段 | 内容 |
| --- | --- |
| user_question | 本轮问题；澄清提交使用已有 hook 解析后的问题，不裁剪或清洗用户文字 |
| longterm | 当前身份可见的长期口径及历史版本，不按今天是否生效提前过滤 |
| artifact | 已沉淀的正式口径和查询约束及历史版本 |
| daily | 当前窗口最近 3 轮 distill 摘要 |

输出只有 `definitions` 和 `query_constraints` 两个数组，直接包含选中的内容。每项保留原有效时间、范围及业务时间依据，模型用 `applicability` 说明与问题期间的关系。缺失时间、覆盖不全、跨版本和重叠由 planner 判断，prepare 不调用时间解析器、不抛出业务时间冲突、不另起澄清。

取消了“未注明开始时间时默认今年起、有效十年”的规则。日期未注明就保留未注明。memory show 的显式历史版本／时间查询继续复用既有解析器，执行前 prepare 不再依赖它。

planner 和 SQL 生成端继续复用 schema 中的 `business_memory` 字段传入口径，另带 `query_constraints`。近期对话只在 conversation 出现一次。原 memory_view、guidance、task_overrides、daily/work 选择均退出 prepare 契约。

## 移除的职责与校验

- prepare 不再调用 apply，不写 longterm / artifact，不提取反馈，不声明 SQL 修改意图。
- 删除 allowed_sources、user_statements、selectable_ids，以及来源 ID 集合校验、确认引文子串比对、confirmation_evidence_id 检查。
- 删除 prepare_basis、并发修订重提取和重试、daily/work 选择引用校验、restatement 门禁、memory_conflict 自动澄清。
- 删除模型 adopted_memory_refs 声明与合法域校验。保留 memory_refs 作为提供给本轮的普通引用记录，不将其声称为模型实际采纳证明。
- 口径变化交给 planner 决定是否重规划；实际计划审核与执行工具的既有约束保留。
- distill 统一写 daily、memory_changes 和 artifact_actions。程序把新写入的 source_refs 关联到当前 daily 轮次，确认语义由 distill 判断。

写入仍保留现有的幂等发布、短事务、outbox、受管路径约束和显式恢复；未用静默兜底掩盖存储或模型调用错误。

## Evidence 模块已整体删除

代码中不再存在 evidence 记录类型、文件目录、索引、待写 outbox 或任何迁移分支。存储层只保留 memory、artifact、memory_support、work_record 等现有类型；prepare 与 distill 均不创建、读取或发布 evidence。

- 当前轮次只引用已有 submission 接收台账，供 distill 理解当前提交；澄清问题／选项／回答复用现有 clarification 上下文。
- 知识来源统一为 daily 轮次，`source_refs` 直接指向 turn；历史知识版本仍由 memory / artifact 自身的 revision 台账表达。
- 遗留的 `content/evidence/` 历史文件已删除；`content/state/runtime.sqlite` 中的 evidence 记录、引用登记和待写 outbox 也已清理，turn 上的 `evidence_id` 等旧字段不复存在。
- v1 旧工作区的文件归类迁移保留，但不再产生 evidence：decision／definition／preference 统一归入 memory，`source_refs` 为空，不补造来源。v2／v3 工作区只写版本标记，不再有 evidence 清理迁移。
- 数据库版本号仍为 3，表示当前存储格式；打开工作区不再执行任何 evidence 相关迁移。

## 验证范围

完整回归 55 项：48 项通过，7 项 MySQL 集成测试因未配置 `CODER_MYSQL_TEST_CONFIG` 跳过，无失败。

覆盖只读 prepare 的四类输入与两类输出、近期轮数、历史有效期、查询约束、澄清到 distill 的信息传递、口径版本与遗忘、v1/v2 迁移及发布中断恢复，以及 CLI / SDK / HTTP 协议桩链路。

使用脚本模型和隔离 SQLite 工作区，未调用真实 LLM 或生产数据库。此次未打开或升级用户的 content 工作区；实际升级在下次正常启动时执行。
