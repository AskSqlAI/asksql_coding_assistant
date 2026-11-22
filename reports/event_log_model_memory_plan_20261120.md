# 方案二优化：同步业务日志与模型操作式记忆更新

日期：2026-11-20。状态：已实施；实际完成范围与 47 项回归结果见 [实现记录](event_log_model_memory_implementation_20261120.md)。替代 event_log_model_memory_plan_20261119.md。

## 1. 本次修订结论

采纳评审中的四个问题，并落实两个新要求：日志改为同步写入；模型使用 modify / add 表达口径文件变化，apply 直接执行这些操作。

| 评审问题 | 核对结果与修订 |
| --- | --- |
| 暂停前写入与不设门禁矛盾 | 成立。提示词只能引导优先写入，不能保证顺序。允许先暂停，resume 是补写窗口；不拦截 publish_plan / request_clarification |
| 近期上下文压缩契约缺失 | 成立。固定最近轮数、事件类别、每类条数和字段；数据进入 user payload，规则保持简短，不再扩充 system prompt |
| 来源字段范围过大 | 成立。现有导入／恢复事件直接排除；SQL 复用 revision.change_metadata.origin；只为计划经 restore 后重新 publish 的路径及其审核 checkpoint 补传 origin |
| 口径变化完全不进日志会断时序 | 成立。apply 成功后记录 memory.updated，daily 只显示条目引用和操作，不复制定义内容 |

用户原文仍遵循工程约定，不 trim、不用正则清洗、不做字符硬截断。固定字符预算只约束程序生成的事件摘要，不能同时宣称用户原文完整且总 prompt 有绝对字符上限。

## 2. 职责与执行顺序

程序识别澄清、计划、SQL 的实际状态并写日志；当前 planner 判断口径／查询约束变化，按需调用 update_memory；工具直接调用重构后的 apply。prepare 保持只读。不存在 FINISH 收尾调用、窗口关闭蒸馏、后台日志线程或独立 evidence 体系。

正常顺序：

`用户提交 → 接受已有 hook 的回答／审核结果 → prepare 只读筛选 → planner 决策 → 业务动作或 update_memory → 同步写入对应日志 → 返回下一步／暂停／完成`

记忆提示词表达为：发现明确的可复用口径变更时，尽量优先 update_memory；允许 publish_plan 或 request_clarification 先发生。恢复时补充一条短指令：

> 若上一阶段有尚未记录的口径或查询约束变更，先 update_memory，再继续本次任务；已经写入的内容无需重复写。

恢复上下文提供上阶段用户提交、已完成的 memory.updated 引用和当前相关记忆，支持模型自行判断。只保留实际写入结果，不新增“模型打算写入”的 pending 标记或来源认证机制。

当前 context.committed 后只允许 reply，需要允许 update_memory，以便 SQL 提交之后仍可写记忆。reply 仍终止本轮；结束后不追加提炼。

如果模型先暂停且用户未恢复，口径可能尚未写入；本方案承认这一边界，不靠新增门禁强行保证。模型决定口径的语义和写入时机，日志的执行顺序由程序确定。

## 3. 日志：同步、事件驱动、只记录已发生的动作

继续使用 daily/<window>/<year>/<month>/<day>.md。正常业务状态／checkpoint 持久化后，同步生成日志并完成本地文件写入，再返回暂停／完成结果。update_memory 成功后，同步记录该批次的口径引用。

不保留异步工作器、日志任务队列或事件循环生命周期管理。复用已有 outbox 与原子文件写出，文件失败就暴露错误，保留实际已经提交的 SQL／计划／记忆状态；recover 只补文件，不重新执行 SQL 或重调模型。不能把“业务已提交、日志写入失败”报告成业务没有发生。

日志内容：时间、轮次、动作、真实状态、必要的澄清内容、成果或记忆引用。SQL／计划全文留在 work_record，口径全文留在原记忆文件。

### 3.1 事件类型、来源字段和写入方

下表中的“新增”仅表示在现有 Workspace.event 中增加明确事件类型，不新建事件总线或存储模块。新事件通过既有 emit／event 路径发出，避免重复记账。

| event type | 当前状态 | 必要字段／来源判别 | 写入方与时机 | daily |
| --- | --- | --- | --- | --- |
| work_record.committed | 已有 SQL 提交事件 | revision.id / version；来源复用 revision.change_metadata.origin，restore / import 排除 | commit_sql_revision 在 SQL 实际提交后发出 | 正常生成／修改计入 |
| plan.published | 新增 | plan_ref、version、checkpoint_id、origin | CoderPlanReviewHook 完成版本和 checkpoint 持久化后发出 | origin=generated 计入，restore 排除 |
| clarification.requested | 新增 | checkpoint_id、结构化 questions | CoderClarificationHook 完成 checkpoint 持久化后发出 | 计入 |
| clarification.resolved | 新增 | checkpoint_id、结构化 questions / answers | runtime 接受 resolve_submission 结果并保存 context 后发出 | 计入 |
| plan.reviewed | 新增 | plan_ref、checkpoint_id、status、origin | runtime 保存批准／要求修改的审核结果后发出，origin 来自该 checkpoint | restore 排除 |
| memory.updated | 新增 | batch_ref、items:[{collection,logical_id,record_id,op}] | apply 一批操作完成且文件已发布后发出 | 只记引用与动作 |
| work_record.imported | 已有 | kind / version | runtime.import_file 保持现有事件 | 排除 |
| work_record.restored | 已有 | kind / version | runtime.restore 保持现有事件 | 排除 |
| tool.started / tool.finished、message.*、reasoning.*、debug.result | 已有技术事件 | 保持已有字段 | 原链路 | 排除 |

直接 import_file / restore 已有明确事件和入口，无需为所有业务事件加全局 origin 字段，也不把日志写入钩在通用 repository.commit 上。

需补的来源仅在计划恢复链路：

- 正常 publish_plan 产生的 candidate / checkpoint 中 origin=generated。
- Agent 工具 restore_revision(kind=plan) 内部调用 publish_plan 时，由程序传 origin=restore；该值进入 candidate，再由 CoderWorkspaceHookStore 复制到 checkpoint 和 plan.published。
- runtime.restore(kind=plan) 直接创建 checkpoint 时也填 origin=restore，后续 plan.reviewed 从 checkpoint 继承。
- 上述 origin 由内部调用方设置，不作为模型工具参数。后续用户真正要求修改并重新生成计划时，新 candidate 明确写 generated，避免继承恢复来源。

SQL 的模型内 restore_revision 已把 origin=restore 放在草稿 provenance，提交事件可直接通过 revision.change_metadata.origin 排除，无需增加第二套来源字段。

### 3.2 口径日志例子

```text
10:30  口径已更新 memory 条目 gmv（modify：memory_gmv_001；add：memory_gmv_002）
10:32  计划已发布 plan_v3，待审核
10:35  SQL 已保存 sql_v4，未执行验证
```

同一个 memory.updated 批次只产生一条日志，可包含多个条目引用。来源是 apply 的实际结果，不要求日志程序判断规则含义。

## 4. 近期上下文固定契约

新的 conversation_context / turn_index 不再依赖每轮 distill 的 daily_entry，按当前窗口的真实用户提交组织最近三轮。事件放在 user payload 的 recent_context，同一份近期上下文供 prepare / planner 使用；不再同时注入原始事件列表和 daily 全文。

### 4.1 每轮的固定字段与配额

| 字段 | 每轮数量 | 内容 |
| --- | --- | --- |
| turn_ref、submission_ref | 各 1 个 | 现有轮次与提交引用 |
| user_input | 1 份 | 该次用户原话，保持完整；选项提交使用已解析的真实问题和回答 |
| clarification_ref / status | 最近 1 个相关 checkpoint | questions / answers 已作为该轮 user_input 表达时，不在这里重复文本 |
| plan_ref / status | 最近 1 个 | 版本引用和发布／审核状态，不含计划正文 |
| sql_ref / status | 最近 1 个 | 版本引用和保存／验证状态，不含 SQL 正文 |
| memory_batch_ref / item_refs | 最近 1 个批次 | 批次引用；最多展示 2 个条目引用，多出的只给总数，由批次引用定位 |

上限为三轮、每轮四类事件各一条，共最多十二条事件摘要。相同计划的发布／审核合并为该轮最后状态，澄清发出／回答同理；完整时序仍在日志中。没有的字段省略，不用空数组占位。

程序生成的单条事件摘要不超过 100 个显示字符，四类摘要总预算约 1,200 字符，另加轮次／提交引用。过长的元数据只放引用，不截断后伪装成完整信息。该预算不包含用户原话，用户输入长度保持原样。

固定摘要样式：

```text
澄清 <checkpoint_ref>：已回答
计划 <plan_ref>：待审核
SQL <sql_ref>：已保存，未执行验证
口径 <batch_ref>：<item_ref>，共 N 项
```

当前用户问题在 latest_instruction / user_question 保留一份；recent_context 只含此前轮次，避免本轮原话重复注入。当前 confirmed 继续作为当前任务事实，和最近事件引用各负其责。

这不要求程序生成自然语言业务摘要，也不从用户原话猜测变更原因。导入／恢复事件不进入这四类摘要；当前实际 SQL、计划仍通过已有 current_sql / approved_or_draft_plan 提供。

## 5. 模型输出操作，apply 直接修改文件

同意采用 modify / add。直接修改 apply 的参数和内部实现，不再沿用 finish 的 memory_changes / artifact_actions 包装，也不增加适配层。

工具契约：

```json
{
  "operations": [
    {
      "op": "modify",
      "collection": "memory",
      "target_id": "memory_gmv_001",
      "changes": {"valid_to": "2026-11-01"}
    },
    {
      "op": "add",
      "collection": "memory",
      "record": {
        "logical_id": "gmv",
        "type": "definition",
        "definition": "GMV = 总价 - 退款额",
        "scope": {},
        "valid_from": "2026-11-01",
        "valid_to": null
      }
    }
  ]
}
```

这里沿用项目现有 valid_from / valid_to，分别对应业务讨论中的 date_from / date_to，不在存储中同时保留两套日期字段。正式 artifact 的更新使用相同操作结构，collection=artifact。

- modify：通过 target_id 找到已有记录及其受管文件，只更新 changes 列出的业务字段，原文件路径与记录 ID 保留；未给出的字段保持原值。
- add：创建新记录及新文件，记录 ID 和文件路径由程序生成；logical_id 可与旧记录相同，表示同一主题的不同时期。add 和 modify 后返回实际 record_id。
- 模型不提供任意文件路径，不改项目／数据源身份。程序保留记录存在、受管路径和必要数据结构检查，不恢复来源证明或时间冲突门禁。
- 修改后的文件、索引和本轮相关记忆上下文同步更新；后续 SQL 工具立即看到新内容。沿用已有序列化、存储与 outbox，不新增并行数据源。

### 5.1 用户提出的 GMV 场景

已有文件 memory_gmv_001：

```yaml
logical_id: gmv
definition: GMV = 总价
valid_from: null
valid_to: null
```

用户：“从 2026-11-01 起，GMV 改为总价减退款额。”

模型在同一次 update_memory 中输出上面的两项操作。结果为：

| 文件 | 定义 | 生效起点 | 失效边界 |
| --- | --- | --- | --- |
| 原 memory_gmv_001 文件，就地修改 | GMV = 总价 | null，原值保留 | 2026-11-01 |
| 新 memory_gmv_002 文件 | GMV = 总价 - 退款额 | 2026-11-01 | null |

采用半开区间 [valid_from, valid_to)：11 月 1 日以前适用旧口径，11 月 1 日起适用新口径。旧值的 null 不阻碍模型输出 modify，也不需要先补一个虚构起始日期。程序不自行推断旧口径是哪一条，由模型结合 prepare 提供的具体记录选择 target_id。

只声明旧口径失效、未提供新口径时，输出 modify 即可；没有依据就不 add 新定义。只更正某条记录的日期时也只 modify，不为每次修改额外生成文件。用户明确新增替代规则时使用 modify + add。

### 5.2 有效时间提示词

- 及时识别用户对生效、失效、替换、追溯更正的表述，修改相应字段；不要仅更新定义文字或 SQL。
- 暂停前尽量完成，未完成时在 resume 后补写；不给模型顺序保证赋予程序门禁含义。
- 修改已有记录未涉及某日期字段时，保留该字段，包括 null。
- 新增规则没有明确起点时，默认起点为本轮配置时区下当前日期向前十个日历年；没有截止时间则 null。默认只用于新记录，不在读取或修改旧记录时滚动重填。
- 用户给出明确日期时优先使用该日期；“统计近一年”等查询区间不等于规则有效期。
- 用户说“某日起不再采用”时失效边界就是该日；说“有效截至某日、含当天”时按半开区间设置到下一日。
- 只关闭被替代记录的相同适用范围。仅某渠道改变规则时，不截断覆盖其他渠道的全局规则，交给模型选取或新增相应范围的记录。
- 程序提供本轮接收时间和时区，不让模型自行猜测当前日期；缺省起点创建后固定保存。

### 5.3 DISTILL_MEMORY 提示词的接入方式

这里的 DISTILL_MEMORY 指当前工作模型按需提炼并更新记忆的规则，替代旧 FINISH 中的记忆提炼部分。它作为 planner 的简短规则和 update_memory 工具说明使用，不恢复每轮结束的独立 distill 调用。

运行时只加入下方“核心提示词”和工具参数说明。完整案例保留在方案／回归样例中，不在每次 planner 决策时重复注入。

供模型判断的数据复用已有 user payload：当前用户原话／已解析的澄清回答、系统提供的本轮时间和时区、当前相关记忆记录、近期上下文与实际完成的 memory.updated 引用。相关记忆须带具体 id、logical_id、collection、定义、范围、有效起止时间；保留 null，让模型能够定位和修改旧记录。不再次复制整段对话或全部事件。

### 5.4 可直接采用的核心提示词

```text
【业务记忆更新】
根据用户本轮表达，及时识别需要跨会话保留或更正的口径、查询约束及其有效时间。
有明确变化时调用 update_memory。没有变化或已经成功写入时，继续当前任务，不重复写入。
普通提问、模型建议、SQL／计划生成或审核通过，本身不构成长期规则变更。
“本次／当前窗口”的条件保留在当前任务；跨会话可复用的规则才写记忆。

采用 operations 中的 modify / add：
- modify 按已有记录的 id 定位，只列出需要改变的字段；其他字段保持原值，包括 null。
- add 创建新记录；沿用相同业务主题的 logical_id，文件路径和新记录 id 由程序生成。
- 新口径替代旧口径时，在同一次调用中 modify 旧口径失效日期，并 add 新口径及生效日期。
  保留旧定义的文字，不把旧口径直接改写成新口径后丢掉原有业务期间。
- 仅更正已有日期、内容或声明失效时，按用户意图 modify；没有新规则就不 add。

有效时间优先遵循用户明确表达，采用 [valid_from, valid_to) 区间。
“从 D 起改用新规则”：旧规则 valid_to=D，新规则 valid_from=D。
“从 D 起不再采用”：valid_to=D；“截至 D 当天有效”：valid_to=D 的下一日。
旧记录未涉及的日期保留，包括 null；不能为关闭旧口径而顺手补写其起点。
仅在 add 且未说明生效起点时，默认 valid_from 为系统提供的本轮日期前十个日历年。
未说明截止日期则 valid_to=null。读取或 modify 时不重新套用默认时间。
相对时间按系统提供的当前时间和时区理解；查询期间不等于口径有效期间。
范围变化只作用于对应渠道／场景，不截断其他范围仍适用的规则。

沿用已有条目的 collection。新可复用定义写 memory，明确的正式规则／约束写 artifact；
同一条规则不在两个集合中重复创建。保留条件、否定、粒度、单位和例外。
只选择已知的目标记录 id，不猜测文件路径，不要求来源证明、确认引文或额外保存确认。
尽量在后续生成／发布／答复前写入；允许先暂停，恢复后检查并补写尚未完成的变化。
仅根据工具成功结果认定已写入，不把计划中的修改当成已完成。
```

这段文字指导模型做业务判断，不对应新的程序门禁。当前工具对记录存在、文件路径和数据结构的必要检查继续由 apply 承担。

### 5.5 update_memory 工具说明与 resume 短提示

工具说明可直接采用：

```text
update_memory：同步执行已明确的口径或查询约束变更，并返回实际修改／新增的记录引用。
参数只有 operations 数组。每项为以下一种形式：
modify：{op:"modify", collection:"memory"|"artifact", target_id:已有记录ID,
         changes:{仅需要修改的业务字段}}
add：{op:"add", collection:"memory"|"artifact", record:{logical_id:稳定主题,
      type:"definition"|"constraint", definition:简洁定义, scope:适用范围,
      valid_from:日期或null, valid_to:日期或null, time_basis:已明确的业务时间依据或null}}
memory 中使用 definition；正式查询约束使用 artifact 中的 constraint。
一项口径替换的 modify 和 add 放在同一次调用中。未改字段不要重复提交。
不提交 daily_entry、memory_changes、artifact_actions、source_refs、确认引文或文件路径。
无需更新时不调用本工具，不为交差提交空操作。
```

这描述的是 update_memory 的工具参数，不替换 planner 外层已有的下一步决策 JSON。

resume 时只追加以下一句，不再附一套长提示词：

```text
若上一阶段有尚未记录的口径或查询约束变更，先 update_memory；结合当前记忆和已成功写入的引用判断，避免重复更新，然后继续本次任务。
```

### 5.6 提示词配套样例与预期操作

| 已有信息及用户表达 | 预期操作 |
| --- | --- |
| GMV=总价，起止均 null；用户说“从 2026-11-01 起改为总价减退款额” | 同一次调用 modify 旧 valid_to=2026-11-01，add 新定义、valid_from=2026-11-01、valid_to=null；旧 valid_from 保留 null |
| 用户说“刚才日期说错了，是 11 月 5 日切换” | 定位这次替换涉及的两条记录，modify 旧 valid_to 和新 valid_from 为同一天；不再 add 第三条口径 |
| 用户只说“旧 GMV 从 11 月起不再采用”，未给出替代规则 | modify 旧 valid_to；不编造新公式，不自动 add |
| 用户说“本次不查城市”或澄清选择“最近一年” | 更新当前任务条件，不改项目记忆及口径有效时间 |
| 本轮日期 2026-11-20；用户确立一条新规则且未给起点 | add 时默认 valid_from=2016-11-20；未指定截止则 valid_to=null |
| 旧规则日期为空；用户只更正该条规则的单位 | modify 单位／对应定义字段，原日期保持 null，不补十年前的起点 |
| 用户问“现在 GMV 是什么口径”，或模型刚生成了含新公式的 SQL | 仅提问／生成结果不构成规则变更，不调用 update_memory |
| 上阶段已暂停，原话含明确口径变更且没有成功写入引用 | resume 后优先调用 update_memory；上阶段已经成功写入且内容未变则不再调用 |

样例中的月份和相对表达须结合实际对话年份、当前时间与用户语义理解，不能把样例日期当作运行默认值。

## 6. 一次调用的持久化和语义取舍

旧文件失效和新文件新增应在同一次工具调用中提交，程序成组执行，不让模型分两次请求。复用当前 memory 锁、短事务、操作标识和 outbox：

1. 以现有 run / step 的持久调用标识关联整个批次，按操作序号区分写入。
2. 将本批次的数据变更和对应文件写入任务在同一数据库事务内登记；文件逐个原子替换，不宣称多个文件具有文件系统级原子性。
3. 所有文件写完后返回工具成功，更新本轮上下文，产生 memory.updated 并同步写 daily 引用。
4. 中途失败暴露真实错误，依据已登记操作补完文件；不重复推断业务含义、不重放 SQL，也不因重试把 add 再创建一遍。

就地 modify 与当前“历史文件不可变、每次变化生成新修订文件”不同。本方案明确采用用户要求的源文件修改语义，保留创建时间并记录更新时间；业务有效期查询仍可依据旧／新记录的区间进行。

这也意味着不能继续声称仅靠当前文件和记录就能精确恢复“修改前某个知晓时点的原始内容”。daily 的引用行保留操作时序，不保存修改前全文。此项取舍应在实现说明中写清，不为弥补它重新引入 evidence 或另一套审计存储。

## 7. 代码调整范围

| 位置 | 计划调整 |
| --- | --- |
| core/sql_coder_engine.py | 注册 update_memory；补充优先写入和 resume 补写短提示；SQL 提交后允许更新记忆；计划恢复调用内部传递 origin |
| core/sql_coder_hooks.py | 复用已有持久化后回调发出 plan.published / clarification.requested；计划 checkpoint 保存来源 |
| runtime.py | 持久化澄清／审核结果后发出明确事件；同步写 daily；删除 FINISH 收尾和相关失败状态；直接恢复计划 checkpoint 标记来源 |
| memory.py | 直接重构 apply 执行 operations；modify 更新原文件，add 新文件；daily 按固定事件表投影；移除 finish 专用结构 |
| memory_content.py | 删除 FINISH；采用 §5.4 的 DISTILL_MEMORY 核心规则及 §5.5 工具说明／短恢复提示，不新增独立 distill 调用；近期上下文改为固定结构 |
| store.py | 复用已有事件、索引、事务与 outbox；支持同批次修改／新增登记，不全局扩展 origin |

不新增日志线程、消息队列、强制 memory 检查、来源认证、hash 指纹或窗口关闭任务。旧 daily 作为历史记录保留，不重蒸馏。

## 8. 验收场景

1. planner 第一步 publish_plan 或 request_clarification 可以正常暂停；resume 上下文含原提交与写入引用，模型能够在恢复后补写，不存在强制先写门禁。
2. 新版日志操作为同步调用；成功返回暂停／完成时，对应事件已写入 daily。文件失败可见且可显式恢复，不回滚或重放已提交业务。
3. 近期最多三轮、四类事件各一条；不含原始工具事件列表、SQL／计划正文，不重复当前问题；用户原话完整。
4. 直接导入、直接恢复、模型工具恢复 SQL、恢复计划再 publish / review 均不新增对应 daily 条目；后续真正的新修改正常记录。
5. 仅修改口径也产生一条 memory.updated 引用日志；不复制口径内容，不由日志程序判断业务含义。
6. GMV 原起止均 null：单次调用 modify 旧 valid_to 并 add 新文件，旧 valid_from 保持 null，新 valid_from 使用明确切换日。
7. 修改某字段不重写其他日期；新增无明确起点默认十年前，已有记录不随当前日期漂移。
8. 批次写入中断后 recover 补写，不产生重复 add，不重跑 SQL；成功后模型上下文与文件／索引一致。

本文件保留设计依据；实际行为、存储升级和验证边界以实现记录为准。
