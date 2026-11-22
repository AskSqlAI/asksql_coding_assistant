# Memory 模块代码架构与执行流程（审批稿）

> 此文保留同日早先架构快照。后续已按用户方案移除 evidence 运行链路和 prepare 写入／来源校验；当前实现见 [只读 prepare 实现记录](prepare_readonly_memory_20261119.md)。

日期：2026-11-19　主体：`src/sql_coder/memory.py`（本轮只改了这个文件的三处）

## 1. 边界

Memory 负责「跨轮 / 跨会话的知识（definition / preference / data_experience / troubleshooting / artifact 规则）」
与「当日摘要（daily）」的写入、校验、读取和遗忘；**不执行 SQL、不生成业务答复**。
SQL 生成、计划、执行都在 `core/sql_coder_engine.py` 里，Memory 只在两端插入：执行前 `prepare`、执行后 `finish`。

## 2. 文件构成

| 文件 | 职责 |
| --- | --- |
| `memory.py` | `MemoryCoordinator` 编排类；所有写入校验都在这一个类里 |
| `memory_content.py` | `PREPARE` / `FINISH` 两段提示词及输出 JSON 契约 |
| `memory_time.py` | `resolve` / `instant`：按业务有效期与 known_at 取有效版本 |
| `store.py` | `Workspace.records(kind,id,data)` 存储、outbox 落盘、`lock` |

## 3. 存储形态

- 单表 `records(kind, id, data)`，memory 相关 kind：`memory`、`artifact`、`memory_support`、`forgotten`、
  `turn`、`turn_summary`、`work_record`、`evidence`、`outbox`、`reference`。
- 每条长期记录都是 `memory/entries/<logical_id>/<key>.md`（正式规则在 `artifacts/rules/...`），
  YAML front matter + 正文；`markdown()` 生成文件，`reindex()` 可纯从磁盘重建索引。
- 当日摘要 `daily/<window>/<yyyy>/<mm>/<yyyy-mm-dd>.md` 是可重建投影，由 `daily()` 重刷。

## 4. MemoryCoordinator 成员表

| 方法 | 职责 | 副作用 |
| --- | --- | --- |
| `visible(row)` | 按配置 scope 过滤可见记录 | 无 |
| `records()` | 当前 scope 下全部 memory + artifact | 无 |
| `begin(run, request, checkpoint)` | 新建 turn + evidence；`action=continue` 时复用已有 turn | 写 `turn` / `evidence` / `operation` / `run` |
| `snapshot(...)` | 按 as_of / known_at / 日期区间解析有效记忆版本 | 无 |
| `index()` | 给模型看的当前定义索引（不含正文） | 无 |
| `work_index()` | 当前 scope 下 SQL/plan 工作产物索引 | 无 |
| `turn_index(window)` | 本窗口有 `daily_entry`、未 forgotten 的轮次索引 | 无 |
| `selectable_ids(turn)` | `turn_index(window) ∪ 本会话 work_record id`（本轮新增） | 无 |
| `prepare(turn_id, instruction, model)` | 执行前读取记忆并产出本轮可用的业务记忆 | 写 `turn.prepare_output` / `memory_view` / `memory_refs`；调 PREPARE 模型 |
| `allowed_sources()` | 合法证据域：evidence ∪ work_record ∪ memory 记录 | 无 |
| `apply(turn, output, phase, basis)` | 唯一的写入闸门：memory_changes / artifact_actions / feedback | 落盘 md、写 memory_support、返回 published ids |
| `finish(turn_id, model, payload)` | 执行后蒸馏 daily + 长期记忆 | 写 `turn.finish_output` / `daily_entry` / `feedback` / `turn_summary`；调 FINISH 模型 |
| `daily(window, day)` | 从各 turn 的 `daily_entry` 重刷当日 Markdown | 写 daily 文件 |
| `publish(run_id, record, collection, path)` | 记录落盘 + 登记 reference（幂等） | 写 outbox / 文件 |
| `show(...)` / `supports_for(...)` | 查询接口（CLI memory show） | 无 |
| `reindex()` | 从磁盘 md 重建 memory 索引 | 删并重建 `records` 中三类记录 |
| `forget(reference)` | 级联遗忘：记录、证据、支撑、turn、daily、关联 run/session | 大量删除 |

## 5. 执行流程

### 5.1 一次 run 的时序

1. `CoderApplication.arun`（runtime.py:209）受理提交（按 `request_id/submission_id` 幂等）。
2. `memory.begin`（runtime.py:252）建 `turn` + `evidence`；`continue` 时复用 turn。
3. 构造 `ModelClient`（runtime.py:254），同一个实例后续驱动 prepare / finish / planner / 生成。
4. 有 pending checkpoint 时先走 hook 解析。
5. `memory.prepare`（runtime.py:288）：
   - 返回 `questions` → 挂 `memory_clarification` checkpoint，本轮结束（不执行）；
   - 否则把 `business_memory` / `task_overrides` / `daily_memory` / `work_records` 注入
     `SemanticCatalog.schema`，再创建 `CoderAgentSession`。
6. 执行阶段（`core/sql_coder_engine.py`）：planner 循环「决策 → 调工具 → 观察」，直到 commit / reply。
7. `finish_memory`（runtime.py:386）组装本轮证据（消息、事件、work_record、SQL 变更），
   调 `memory.finish`（runtime.py:425）落 daily 与长期记忆。

### 5.2 `prepare` 细步（memory.py:109）

1. 读 `turn` 与 `evidence`。
2. `window_turns = turn_index(window)`：本窗口有 `daily_entry`、未遗忘的轮次。
3. `window_work`：本 session 的 work_record。
4. 只有 `prepare_output` 不存在时才调 PREPARE 模型，并缓存 `prepare_output` / `prepare_basis`
   ——同一 turn 重放不重复调模型。
5. 模型要求澄清（`questions`）→ 直接返回，不落任何记忆。
6. `apply(turn, output, "prepare", basis)` 落 memory/artifact 变更；
   仅 `MEMORY_REVISION_CHANGED`（并发写入导致 basis 过期）时清缓存重试一次。
7. `view` 合并请求里的 `as_of / date_from / date_to / known_at / statistics_mode / restate_revision`；
   `scope` 不得覆盖配置身份。
8. `selection.memory_ids` 允许写 record id 或 logical_id，未知报 `Unknown selected memory references`；
   选中一个 topic 会带出它的全部历史版本。
9. `snapshot` 按 `known_at` / `as_of` 取有效版本；`statistics_mode=restate` 必须显式指定 revision。
10. `selection.daily_ids` / `work_record_ids` 必须 ⊆ 第 2、3 步展示的索引，否则报错；
    work_record 正文也在此刻才读。
11. `task_overrides` 校验 `source_refs ⊆ allowed_sources`，赋稳定 id `override_<turn>_<i>`。
12. 若有效记忆里仍有 `requires_clarification` 且本轮没有 override 覆盖它，
    返回 `memory_conflict` 问题（于是本轮进入澄清 checkpoint）。

返回：`{questions, business_memory, memory_view, selected_topics, task_overrides, daily_memory, work_records}`。

### 5.3 `apply`：写入的唯一闸门（memory.py:212）

- 幂等：`key = {collection}_{turn_id}_{phase}_{index}`；已存在 / 已有 support / 已有 pending outbox 直接跳过。
- `logical id` 必须匹配 `[A-Za-z0-9_-]+`；已 forgotten 的主题拒绝复用。
- type 白名单：memory = definition / preference / data_experience / troubleshooting；
  artifact = definition / constraint。
- `source_refs ⊆ allowed_sources()`。
- artifact 额外要求：`explicit_confirmation is True`、`confirmation_evidence_id == 本 turn evidence`、
  `user_statement` 必须是真实用户陈述（instruction / 人工回答 / 所选选项 label）的子串。
- scope：只能用配置项，不能覆盖；preference 自动带 `actor_id`。
- 并发：同 topic 的已有 revision 若不在本轮 `basis` 内 → `MEMORY_REVISION_CHANGED`。
- action ∈ add / supersede / correct / revoke；日期格式与区间校验；`replaces` 必须是已有 revision 且不跨 topic。
- 与最新有效 revision 内容完全相同且 action=add → 只写 `memory_support`（补证据），不新建 revision。
- `feedback`：channel ∈ conversation / clarification；`source_refs ⊆ allowed_sources()`；
  `target_refs ⊆ targets`（见 §6）。

### 5.4 `finish` 细步（memory.py:307）

1. 未启用 / 已遗忘 → 早退。
2. 已 `finished` → 只重刷 daily，返回。
3. 首次：组装 `finish_input`（evidence、prepare_output、provided_memory_ids、current_definitions + runtime 传入的
   payload），并定 `ended_at / day / status`。
4. 无 `finish_output` 才调 FINISH 模型并缓存。
5. `apply(phase=finish<finish_revision>, basis=current_definitions)`；模型要求澄清时不落变更。
6. `daily_entry` 必须是全 str 字典；未请求或未执行 SQL 时清空 `sql_modifications`。
7. `adopted_memory_refs` 必须来自：当前定义（id / logical_id）、`provided_memory_ids`、`selectable_ids`。
8. `turn.feedback = prepare.feedback + finish.feedback`，写 `turn_summary`，重刷 daily。

### 5.5 continue / recover

- `begin(action="continue")`：复用 `operation.turn_id`，追加 `run_ids`，`finish_revision + 1`，
  清 `finish_input` / `finish_output` / `questions_applied`，**保留** `prepare_output`。
- `finish_memory`：`prepare_output` 缺失时直接返回 None（不拿 finish 的第二次错误覆盖真正的 prepare 错误）。
- `coder recover`：走同一 `finish` 路径；已缓存 `finish_output` 不会重复调模型。

## 6. 本轮改动（待审批的三处）

新增 `selectable_ids(turn)`（memory.py:103），并在两处校验里替换白名单：

1. `apply` 的 `feedback.target_refs` 合法域加上 `selectable_ids`（memory.py:291-294）。
2. `finish` 的 `adopted_memory_refs` 合法域加上 `selectable_ids`（memory.py:345-347）。

理由：`prepare` 把「本窗口 daily 索引 + 本会话 work_record 索引」整体喂给模型，而 `selection`
只是模型回答「读哪几条正文」，不是「反馈可以指向谁」。原实现把 `selection.daily_ids ∪ work_record_ids`
当 target 白名单，导致模型**引用正确但没选中**的轮次被误判成 `Unknown feedback target`
（本次 chat `--mode plan` 的实际故障）。

不变式不变：合法域仍是「本窗口 + 本会话」；跨窗口或编造的 ID 依旧被拒绝。

## 7. 审批时请一并确认的风险点

1. `turn.feedback = prepare.feedback + finish.feedback`，两阶段内容相同时会重复两条，目前不去重
   （recover 后的 turn 里已经看到重复）。
2. `selectable_ids` 每轮全表扫 `turn` / `work_record`；窗口多了会变慢，本次未加索引。
3. `finish` 里 `entry = output["daily_entry"]` 在模型返回 `questions` 时同样执行，
   若模型漏给 `daily_entry` 会 KeyError（既有行为，不在本轮范围）。
4. artifact 的 `user_statement` 用子串匹配（有意为之：不清洗用户输入）。

## 8. 模型调用日志（本轮新增）

每次模型调用写一个缩进 2 空格的 JSON 块到 `<workspace>/state/logs/model_calls.jsonl`，块之间空一行。
字段：

| 字段 | 含义 |
| --- | --- |
| `at` / `run_id` / `turn_id` | 产生该次调用的运行与轮次（由 `CoderApplication.model_sink` 注入） |
| `call` | `json` 或 `stream` |
| `tag` | `memory.prepare <turn>` / `memory.finish <turn>` / `planner step=N` / `coder.stream phase=…` / `generate` |
| `model` | 配置里的模型名 |
| `messages` | 实际发出的完整输入 `[{role, content}, …]`；content 能解析成 JSON 对象/数组时就落结构，否则落原文 |
| `output` | 模型输出；能解析成 JSON 对象/数组时落结构，否则（SQL/散文/畸形 JSON）落原文；`stream` 落完整拼接正文 |
| `complete` | 仅 `stream`：是否正常 stop |

`ModelClient(config, token, log=sink)` 的 `log` 为空时不写（测试或外部注入的 model 不受影响）。
reasoning trace 不记（体积大且多数排查用不上），需要时再单独加。
`sql_coder_engine.py` 里原来那两行 `logger.info(payload_key/payload_value)` 因全仓没有 logging handler
实际从未落盘，已删除。

