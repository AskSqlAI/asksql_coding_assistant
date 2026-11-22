# Codex、Claude Code 记忆机制与本系统对照

核对日期：2026-11-18。依据：OpenAI/Anthropic 官方文档、openai/codex 公开 main 分支的记忆模板、本项目当前源码。公开 main 不等于本机安装版本；Claude Code 未确认公开的内部提炼提示词不作推断。本文未改运行代码。

本文描述核对时的代码与术语。用户后续明确：SQL 版本、计划、debug 不作为 artifact；新设计以 [记忆模块优化方案](memory_module_optimization_plan_20261118.md) 为准。

## 1. 先统一概念

**artifact 是可保存、引用的产物；long-term memory 是被选择用于未来任务的知识。两者不是互斥类别。** 长期记忆可以用 artifact 保存；SQL、计划、debug 证据也可以是 artifact，但不会因此自动成为长期规则。

本系统实际关系：

```text
artifacts/
  sql/、plan/、debug/        工作成果与执行证据
  memory/decisions/          用户提交与确认来源
  memory/definitions/        长期定义、偏好及修订
daily/                       按日组织的派生视图
```

daily 当前不是由 artifact_id 注册的产物；它是通过同一文件队列发布的每日文件。概念上可以称派生产物，但不能把现有注册行为说成已实现。

依据：[memory.py](../src/sql_coder/memory.py)、[store.py](../src/sql_coder/store.py)。

## 2. Codex：先提炼会话，再整理读取入口

启用后，Codex 从符合条件的历史会话后台生成记忆，等待空闲，不保证会话一结束立即更新。当前公开文档区分 memories/ 与 memories_v2/；客户端与迁移状态影响实际使用版本，不能把一种目录结构推广到所有安装。[官方说明](https://learn.chatgpt.com/docs/customization/memories)

### V1

原始 rollout 中筛选后的会话内容作为模型输入，生成 raw_memory、rollout_summary、rollout_slug，再整理到 MEMORY.md、memory_summary.md 和可选 skills。原始会话、单次摘要、长期手册与读取索引各有职责。[输入模板](https://github.com/openai/codex/blob/main/codex-rs/memories/write/templates/memories/stage_one_input.md)、[整理模板](https://github.com/openai/codex/blob/main/codex-rs/memories/write/templates/memories/consolidation.md)

### V2

单次提炼输出 rollout_summary 与 rollout_slug，保存任务的意图、结果、来源、未完成事项和不确定性；跨会话整理直接更新精简 memory_summary.md。该整理模板不要求生成 V1 式 MEMORY.md 手册。索引按项目与日期指向相关会话摘要。[V2 提炼模板](https://github.com/openai/codex/blob/main/codex-rs/memories/write/templates/memories/stage_one_system_v2.md)、[V2 整理模板](https://github.com/openai/codex/blob/main/codex-rs/memories/write/templates/memories/consolidation_v2.md)

精炼要点：用户原话与纠正优先；区分观测、建议、实施和验证；一次任务要求不得擅自泛化为长期偏好。V1 明确允许无新增内容；V2 索引要求整体保持在 10,000 UTF-8 字节以下，细节由引用承载。容量约束针对入口，不能据此把原始证据裁掉。[V1 提炼模板](https://github.com/openai/codex/blob/main/codex-rs/memories/write/templates/memories/stage_one_system.md)、[V2 整理模板](https://github.com/openai/codex/blob/main/codex-rs/memories/write/templates/memories/consolidation_v2.md)

读取时先用索引；细节会改变结论时才查看相关摘要。历史记忆不能证明当前代码行为，必要时回到实际来源复核。[V2 读取模板](https://github.com/openai/codex/blob/main/codex-rs/ext/memories/templates/memories/read_path_v2.md)

## 3. Claude Code：分类笔记、短索引与按需读取

官方区分人工项目指令与 auto memory。当前 auto memory 包含 user、feedback、project、reference 四类，存为主题文件，由 MEMORY.md 每项一行索引；索引启动加载上限为前 200 行或 25KB，主题正文按需读取。其保存重点包含用户纠正、偏好与不能直接由代码推导的项目上下文；不会每轮都写。[官方记忆文档](https://code.claude.com/docs/en/memory#auto-memory)

这是模型在工作中选择和更新笔记的机制。官方资料没有在这里给出可照搬的内部多阶段合并算法，不能将 Codex 的两阶段流程归给 Claude Code。

会话 transcript 单独保存消息、工具使用和结果等记录。会话压缩用于延续当前上下文，auto memory 用于跨会话知识，两者不能视为同一个存储层。[会话数据](https://code.claude.com/docs/en/sessions#where-transcripts-are-stored)、[上下文压缩](https://code.claude.com/docs/en/how-claude-code-works#when-context-fills-up)

Claude 的 artifact 产品承载生成的文档、设计、交互工具等成果。它与 auto memory 的用途不同；当前核对的资料没有说明所有 artifact 会自动转为长期记忆。[官方 artifact 定义](https://support.claude.com/en/articles/17153992-what-are-artifacts-and-how-do-i-use-them)

## 4. daily memory 到底对应什么

本轮核对的官方记忆路径中，未发现两者都采用“每天一份完整事件日志，读取最近两天全文”的通用原生机制。

- Codex 接近的机制是每会话摘要与按项目/日期组织的近期检索入口；日期分组不是每日重新生成一份完整日志。[V2 整理模板](https://github.com/openai/codex/blob/main/codex-rs/memories/write/templates/memories/consolidation_v2.md)
- Claude Code 接近的能力是保存会话、恢复会话与上下文压缩；这些机制按会话工作，不能直接称为日记。[会话文档](https://code.claude.com/docs/en/sessions)

因此，本项目 daily 应作为产品自己的任务交接视图：按日呈现任务增量，连续性依靠稳定任务身份与当前状态。不能宣传为照搬两家已有 daily 实现。

## 5. 本系统的数据究竟来自哪里

| 内容 | 当前真实来源 | 当前形成方法 | 使用边界 |
| --- | --- | --- | --- |
| decision artifact | 原始 run/resume 请求、提交 ID、pending checkpoint、问题与选项 | 程序直接留档，不由模型概括 | 保存证据，不表示整条请求都是长期决定 |
| 长期 definition/preference | 本轮 instruction、当前 scope、已有定义快照、当天日期 | model.json 提取变化；程序附 evidence_ids 并发布修订 | evidence_ids 是来源指针，提炼器没有自动读对应证据全文 |
| 澄清后的提炼文本 | answers 经 hook 结合 questions 规范化后形成 instruction | 已存在于当前链路 | 不等于提炼器直接收到了原始结构化问答 |
| daily 文件 | 当天持久 event.payload、当天记忆变化、当前 session.pending | 程序拼接 Markdown 与 JSON；没有模型精炼 | 尚非任务交接摘要；当前读取最近两份文件全文 |
| SQL/plan artifact | 模型生成/修改、文件导入、版本恢复等现有发布路径 | SessionRepository 保存正文、版本、来源及变更元数据 | SQL 变更摘要主要来自文本 diff，不等同于业务语义提炼 |
| debug artifact | 对指定 SQL/CTE/分支的实际数据库查询 | 保存目标 SQL、返回列、有限结果行、耗时、截断标记与状态 | 执行证据；不是完整对账，也不能证明业务口径正确 |
| semantic.yaml | 用户提供的语义文件；scan 时由元数据/样本经现有抽取链路生成 | SemanticCatalog 读取、scan 发布 | 结构及扫描事实；不等同于用户确认的业务政策 |

源码入口：[decision/extract/daily](../src/sql_coder/memory.py)、[运行接入与 debug](../src/sql_coder/runtime.py)、[澄清 hook](../src/sql_coder/core/sql_coder_hooks.py)、[版本存储](../src/sql_coder/store.py)、[SQL diff 摘要](../src/sql_coder/core/sql_coder_history.py)、[数据库返回值](../src/sql_coder/database.py)、[扫描](../src/sql_coder/scanner.py)。

目前没有执行结束后的统一提炼链路，把 SQL、debug、失败与用户后续反馈一起转成可复用经验。现有原料已部分具备；不能把“已经留档”说成“已经提炼并用上”。

## 6. artifact 与长期 memory 的具体差别

| 维度 | 工作成果/证据 artifact | 长期 memory |
| --- | --- | --- |
| 问题 | 做过什么、产出了什么、依据是什么 | 未来遇到什么情况，应采用什么知识 |
| 内容 | SQL 正文、计划、debug 数据、原始确认等 | 有范围、条件、时间及来源的短结论 |
| 形成 | 执行动作或接受提交就可以产生 | 从相关证据中选择、提炼并合并 |
| 变化 | 新成果版本与验证证据 | 规则变更、更正、局部例外、撤销 |
| 读取 | 需要继续工作或核验证据时读正文 | 当前任务相关时，先读短结论 |

示例：SQL v7 和样本结果 D3 是成果与证据；“订单与退款先分别聚合再关联，适用订单粒度汇总，当前仅完成样本核对”是经验；“净销售额从 11 月起扣退款”则需要用户定义及业务生效日期作为来源。

因此不能把所有 SQL 提炼成规则，不能从“执行成功”推导业务口径，也不应在 memory 中复制完整 SQL。

## 7. 对现有方案的修正与收敛

1. **执行前处理口径，执行后提炼经验。** 前者读取用户定义/纠正与相关旧版本；后者读取任务目标、相关 SQL、debug 证据和实际反馈。分清证据性质。
2. **每轮产生一份任务增量，按日汇集成 daily。** 以它更新任务卡和成果索引；没有新增经验就不写长期记忆。
3. **入口短、来源完整。** 日报/索引只留用途和引用；长期规则留条件与结论；SQL 与执行细节继续存在原产物。
4. **检索优先按项目、主题、范围、业务期间选择。** 不把最近两份日报整份注入；业务日期早的规则也可能与当前查询最相关。
5. **显式保留来源身份。** 用户规则、数据库观测、模型推测分别处理。样本支持的是限定观测，不自动升级为全库事实。

建议的精简内容契约：

```text
任务增量：目标｜当前成果引用｜未决问题｜下一步
长期知识：适用范围/条件｜结论｜必要例外｜来源
成果索引：用途｜输入/输出粒度｜验证范围｜版本引用
口径修订：定义｜业务生效区间｜业务时间依据｜获知时间｜替代关系｜来源
```

这些是本项目设计建议，不是两家产品共同公开的存储协议。

## 8. 时序能力需要本项目自己补齐

本轮资料没有确认两家通用记忆对业务指标提供可直接复用的双时间、区间拆分或历史重述引擎。Claude 的 modified 或 Codex 摘要日期表达记录新鲜度，不能替代业务生效日期。

本系统已有 valid_from/valid_to 与 recorded_at/known_at 的初步支持，但 snapshot 当前以单一 as_of 筛选，并按 logical_id 选择一条修订。它不等于已实现跨期多版本口径解析，也没有自动将新版本起点解释为旧版本适用范围的终点。

下一步须完善：同主题范围内的业务时间段、后续更正对历史认知的影响、跨期按期统计与指定修订重述的区别。只有这样，内容精简后仍能正确计算，而不是把新旧口径压成一句无时间条件的“统一定义”。

实现建议与前一版方案配套阅读：[内容提炼优化方案](memory_content_refinement_plan_20261118.md)。
