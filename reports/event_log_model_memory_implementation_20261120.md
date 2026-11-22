> 同日后续修订：daily 已恢复在业务触发点调用模型总结，并改为 `<日期>.md` 只追加；下文“程序投影”“不调用模型恢复”属于此前实现，当前行为见 [Daily 模型总结与追加写入](daily_model_append_20261120.md)。

# 同步业务日志与操作式记忆更新：实现记录

日期：2026-11-20。实现依据：event_log_model_memory_plan_20261120.md。工作区 SQLite 格式：4。

## 已实现行为

- 删除 FINISH 常量、MemoryCoordinator.finish、runtime.finish_memory 和每轮收尾提炼调用；不启动后台日志线程，也不在窗口关闭时蒸馏。
- prepare 继续只读，输入为当前问题、longterm 候选、artifact 候选、最近三轮上下文；输出 definitions / query_constraints。
- 新增 planner 可调用的 update_memory，直接调用重构后的 apply(run_id, call_id, operations)。modify 按记录 ID 更新原文件指定字段；add 新建记录与文件。文件路径由程序生成或从既有记录定位，模型不提交路径。
- 替换口径可在一次调用中 modify 旧失效日并 add 新定义。没有日期变更的字段保持原样，包括 null。只有 add 未注明起点时默认本轮日期前十个日历年；缺省截止为 null。
- DISTILL_MEMORY 规则和工具参数说明已接入 planner；恢复阶段追加 RESUME_MEMORY 短提示。没有“暂停前必须写 memory”的程序门禁，SQL 提交后仍允许更新记忆。
- 写入成功后同步更新执行 schema、session.memory_refs 和本轮 prepare 缓存，后续 SQL 生成及技术续跑使用新规则。

## 日志落点

日志由现有业务事件同步投影到 daily，写完才返回暂停／完成结果：

| 事件 | 触发落点 |
| --- | --- |
| work_record.committed | SQL 正式提交后，读取既有 change_metadata.origin，排除 import / restore |
| plan.published | 计划 hook 完成版本／checkpoint 持久化后；排除 restore |
| clarification.requested | 澄清 checkpoint 持久化后 |
| clarification.resolved | 回答被接受并保存上下文后 |
| plan.reviewed | 审核结果持久化后，从 checkpoint 继承 origin，排除 restore |
| memory.updated | 记忆批次文件全部发布后，只记录 collection / logical_id / record_id / 操作引用 |

已有 imported / restored 事件、技术工具事件、消息流和调试事件不进入 daily。直接恢复计划、模型工具恢复计划再发布／审核、两种 SQL 恢复路径均已验证。计划来源由内部调用传递到 candidate、checkpoint；版本记录保存相同来源，供文件故障恢复定位，不由模型提供。

普通问答没有业务事件时不新增 daily 文件，原会话提交仍保留。旧 distill 摘要仍可作为历史内容保留，不再生成新的逐轮摘要。

## 近期上下文

按原始轮次取当前窗口最近三轮，排除本轮当前问题。每轮用户输入保留原文，事件只保留澄清、计划、SQL、记忆四类各最后一条状态摘要。程序摘要限制为 100 字以内，过长的机器元数据使用事件引用，SQL／计划正文不重复进入近期上下文。

planner 使用 recent_context 字段，SQL 生成／答复沿用已有 conversation 上下文属性接收同一份简洁数据。用户原话不 trim、不作正则清洗、不按字符截断。

## 写入、故障恢复和旧数据

一批记忆操作在同一 SQLite 事务内登记记录变更、文件 outbox 和调用回执 memory_batch。回执是工具调用的持久化结果，不是新的证据／确认存储。复用现有 run / step 生成调用标识，不添加 hash 门禁。

多个文件逐个原子替换，全部写完后才返回工具成功并记录 memory.updated。中途失败会暴露错误。recover 补写文件、恢复记忆上下文和缓存、补日志，不调用模型，不重复创建 add 文件，不重放 SQL。

SQL／计划版本已提交但文件发布失败时，恢复从已有版本补齐缺失的提交事件；重复恢复不重复记账。尚未完成的业务任务仍保留实际状态，不因修好了文件就假称整个执行任务完成。

工作区从 v1/v2/v3 打开时升级到 v4，移除旧 finish 的缓存输入／输出和状态，保留旧 daily_entry、口径、工作记录和原始提交。未对用户 content 工作区进行试运行或迁移；实际升级发生在后续正常启动时。

modify 采用源文件就地修改语义。业务有效期仍由旧／新记录表达；不能依靠修改后的文件精确回放修改前某个知晓时点的原始内容，不为此新增审计体系。

## 验证

命令：`python -m unittest discover -s reports -p 'test_*.py' -v`。

完整结果：47 项，40 项通过，7 项因未配置 CODER_MYSQL_TEST_CONFIG 跳过，无失败。旧 finish 专用测试按新契约替换，保留相关集成、版本、遗忘、CLI 和提取等回归。

重点验证 GMV 原起止均 null 的 modify + add、缺省起点、修改保留旧日期、生成上下文刷新、提交 SQL 后写记忆、先暂停再恢复补写、真实澄清回答、近期三轮、导入／恢复排除、部分文件失败恢复、daily 失败保留 checkpoint、无重复事件，以及旧工作区退出 finish 状态。

使用脚本模型、本地 HTTP 协议桩和隔离 SQLite 工作区；未调用真实模型或生产数据库。自然语言理解和自主选择更新时机的效果仍需真实对话观察。
