# s2_shopping_us 稳定性测试报告

日期：2026-11-22　被测：`web/` coder 前端 + `web/server/bridge.py` 桥接 + 既有 CLI 后端
测试数据源：`C:\Users\dell\PycharmProjects\asksql_20250910\asksql_tasks\test\s2_shopping_us.py`（只读，未修改）
原始记录：`reports/stability/questions.jsonl`（逐次尝试）、`runs.json`（从运行库回溯的每轮事件构成）、`shots/`（失败现场）

---

## 一、测试设计

| 项 | 做法 |
|---|---|
| 范围 | 15 个 section，每节只取**前两问**，共 30 个问题 |
| 两路 | 每节先跑普通模式两问，再切规划模式跑同样两问 |
| 窗口隔离 | 每个 section 单独一个工作区（`stab_s01`…`stab_s15`），两路共用同一窗口，中途切模式 |
| 澄清处理 | 出现澄清卡片即逐题选第一个可选项并「确认并继续」，直到本轮结束 |
| 计划卡判定 | 出现 `.wait-bar` 即记为出现，并点「按规划生成」继续 |
| 通过判据 | 本轮无异常退出、无超时、无前端控制台报错，且产生新版本或新消息 |
| 重试规则 | 每个问题最多两次；第一次失败记录现场截图后重跑，两次仍失败才算不通过 |
| 约束 | 未修改任何产品代码；所有结论来自真实模型与真实 MySQL 运行，无模拟数据 |

执行方式：Playwright 驱动真实浏览器 → 前端 → 桥接 → CLI 后端 → DeepSeek + `116.63.9.146:13306`。

---

## 二、结果总览

- 逻辑用例 **60**（30 问 × 2 路），实际尝试 **66** 次，**60/60 最终通过**（一次通过 54，重跑后通过 6；其中 s8 C001 因驱动重启，重跑记为第 1 次）
- 后端运行 **136** 次（一次提问可能因澄清/计划审批产生多个 run）：completed 61、等待检查点 65、failed 7、cancelled 3
- 单轮耗时：最短 8 s，中位数 49 s，最长 156 s
- 澄清次数：0 次 36 轮、1 次 18 轮、2 次 5 轮、4 次 1 轮（s9 K001 普通）
- 计划确认卡片：30 次规划运行中 **24 次正常出现**（80%），6 次未出现
- 前端控制台报错：0

### 逐 section 结果

| section | 主题 | 普通 | 规划 | 计划卡 | 备注 |
|---|---|---|---|---|---|
| 1 | Diagnosis | 2/2 | 2/2 | 2/2 | — |
| 2 | Attribution | 2/2 | 2/2 | 2/2 | 每问均有澄清 |
| 3 | Anomaly | 2/2（1 次重试） | 2/2 | 2/2 | N002 首轮规划器解析失败 |
| 4 | Impact | 2/2 | 2/2 | 1/2 | I001 未出计划卡 |
| 5 | Recommendation | 2/2 | 2/2 | 1/2 | R002 未出计划卡 |
| 6 | Trend | 2/2 | 2/2 | 2/2 | — |
| 7 | Significance | 2/2 | 2/2 | 1/2 | G002 未出计划卡 |
| 8 | Comparative | 2/2 | 2/2（1 次重试） | 1/2 | C001 首轮澄清卡交互卡死 |
| 9 | Risk | 2/2 | 2/2 | 1/2 | K002 未出计划卡 |
| 10 | Cross-cohort | 2/2 | 2/2（1 次重试） | 2/2 | X001 首轮解析失败 |
| 11 | Pareto | 2/2 | 2/2（1 次重试） | 2/2 | P002 首轮解析失败 |
| 12 | Predictive | 2/2 | 2/2 | 1/2 | F002 未出计划卡 |
| 13 | Multi-turn | 2/2（2 次重试） | 2/2 | 2/2 | L1、L1a 首轮解析失败 |
| 14 | Long context | 2/2 | 2/2 | 2/2 | — |
| 15 | Stress | 2/2 | 2/2 | 2/2 | — |

---

## 三、问题清单

### 问题 1（主要）：规划器 JSON 解析失败，一轮静默终止

- **触发场景**：执行复杂分析问题时，规划器（planner）第 1–3 步返回的 JSON 带尾部多余内容。命中 s3 N002、s10 X001、s11 P002、s13 L1、s13 L1a（普通模式）以及 s4 的一次规划运行。
- **具体报错**（桥接 stderr traceback）：
  ```
  ValueError: invalid JSON: Extra data: line 1 column 1199 (char 1198)
  ValueError: invalid JSON: Extra data: line 3 column 1 (char 289)
  ValueError: invalid JSON: Extra data: line 3 column 1 (char 641)
  → CoderError: The model returned a decision that could not be parsed
  ```
- **根因**：`src/sql_coder/model.py:219` 调 `_coerce_plan_payload`，`model.py:80` 在 `json.loads` 拿到的文本尾部还有内容时直接 `raise ValueError`，`model.py:221` 转成 `CoderError`；`runtime.arun` 捕获后 `finish_run("failed")` 并 `run.failed` 事件。模型侧把 JSON 与说明文字（或两个 JSON）一起返回时必然触发。
- **影响范围**：该轮直接结束，用户看到对话停住、没有版本产出；因为 `run.failed` 事件载荷只有 `{"status":"failed","error_type":"CoderError"}`（`runtime.py:386`），**错误文案不进事件、也不进会话**，刷新后这次失败完全不可见，只能重新提问。
- **建议修改方法**：
  1. 后端（需后端负责人）：`_coerce_plan_payload` 对“JSON 后面还有内容”做容错——先尝试截取首个完整 JSON 对象；失败再按一次修复重试（`json_repair` 模块已存在）。这是本项唯一根因。
  2. `run.failed` 载荷补 `error`/`message` 字段，前端才能把原因显示出来并留痕。
  3. 前端（不阻塞）：`run.failed` 时在失败那一轮下方固定一行错误 + 「重试本问」入口。
- **复测结果**：同问重跑 5/5 通过（`try2`），说明是模型输出偶发，不是状态被破坏。

### 问题 2：规划模式下计划确认卡片偶尔不出现（6/30）

- **触发场景**：s4 I001、s5 R002、s7 G002、s8 C001、s9 K002、s12 F002，规划模式运行正常结束，但没有出现 `等待审核 / 按规划生成` 条。
- **具体报错**：无报错。这些运行的后端事件里 `plan.published` 次数为 0（按 section 汇总：卡片数从未超过计划发布数；仅 s8 出现 2 次发布对应 1 张卡，属同一轮内重发布）。
- **根因**：卡片由 `coder_plan_review` 检查点驱动（`core/sql_coder_hooks.py:109` 发布计划 → runtime 生成 pending）。模型在这些问题上一句话作答或直接写 SQL，没有调用 `publish_plan`，因此没有检查点，不是前端漏渲染。
- **影响范围**：用户以为“选了规划模式就会先看计划”，实际有时直接出结果，预期不一致；不影响正确性。
- **建议修改方法**：
  1. 后端：规划模式下若整轮未调用 `publish_plan`，要么强制先出计划，要么在响应里标注 `plan_skipped`。
  2. 前端（可先做）：规划模式结束时若本轮无计划卡，在轮末补一句状态（例如“本次未生成独立计划，已直接产出 SQL”），避免用户困惑。
- **复测结果**：同问重跑仍可能不出卡（模型行为），说明与重试无关，属设计/策略问题。

### 问题 3：澄清卡被卸载的瞬间，前端会卡在“待决”状态

- **触发场景**：s8 C001 规划模式第 1 次尝试。提交澄清答案后卡片卸载、下一张卡片尚未挂载的空档，脚本读取提交按钮超时；随后该工作区 `pending` 仍在，模式切换按钮（`disabled = busy || pending`）一直不可点，后续操作全部卡住。
- **具体报错**：`locator.isEnabled: Timeout 30000ms exceeded`（测试侧）；产品侧表现为「普通/规划」禁用、输入框不可用。
- **根因**：`web/src/components/CoderChat.vue` 的 `:disabled="busy || !!pending?.hook_id"` 依赖 `pending`；`WorkspaceView.syncMetadata` 只在轮次结束时刷新 `pending`，澄清卡在“已提交、下一张未到”的窗口期没有兜底状态，卡片与 pending 不同步。
- **影响范围**：网络抖动或快速连点时，用户可能看到一段时间的死锁界面；`取消等待`（卡片右上 × / 等待条的「取消等待」）可解，但如果卡片已被卸载就没有入口。
- **建议修改方法**：提交澄清后立即把本地 `pending` 置空并在下一张卡片到达前显示“正在继续…”；`syncMetadata` 增加一次失败重试；`busy` 与 `pending` 解耦，pending 不再禁用模式切换（仅禁用发送）。
- **复测结果**：`try2` 通过；后续 22 次澄清交互未再复现。

### 问题 4：失败轮次不留痕，刷新后无法复盘

- **触发场景**：所有 7 次 `run.failed`。
- **具体表现**：会话里只有用户提问，没有失败标记、没有错误文案；`run.failed` 事件不带 message。测试期间必须回到桥接 stderr 才能拿到原因。
- **根因**：同问题 1 的第 2 点（事件载荷缺 error）+ 前端 `applyEvent` 对 `run.failed` 只写 `state.error`，不写入消息流。
- **影响范围**：影响排障与用户信任；不影响数据一致性。
- **建议修改方法**：事件补字段；前端把失败作为一条系统消息插入该轮，刷新后仍可见。
- **复测结果**：不适用（属可观测性缺陷）。

### 问题 5：澄清次数偏多导致单轮时长拉长

- **触发场景**：s9 K001 普通模式（4 次澄清，99 s）、s2 A001/A002（各 2 次）。
- **表现**：一轮里连续出现多张澄清卡，每张都要人工选择；全自动测试下靠“每题选推荐项”才推进。
- **根因**：模型对分析类问题倾向先澄清口径；后端一次只挂一个检查点，答完再问下一个，因此串行累加。
- **影响范围**：体验与耗时，不影响正确性；对批量测试是主要时间成本。
- **建议修改方法**：模型侧一次性给出全部待确认问题（后端已支持 `questions` 数组分页，卡片本身支持 1/N）；或在澄清阶段允许“全部用推荐值”。
- **复测结果**：可通过，最长 156 s。

---

## 四、代码回溯定位

| 现象 | 代码位置 | 说明 |
|---|---|---|
| JSON 解析失败 | `src/sql_coder/model.py:80,219,221`；`core/sql_coder_engine.py:530` | planner 输出严格解析，尾部多余内容即失败 |
| 失败无文案 | `src/sql_coder/runtime.py:386`；`web/src/utils/stream.js`（run.failed 分支） | 事件仅 status/error_type |
| 卡片不出现 | `core/sql_coder_hooks.py:109`；`web/src/components/CoderChat.vue`（wait-bar 条件） | 无 `plan.published` 则无 pending，UI 不渲染 |
| 待决卡死 | `web/src/components/CoderChat.vue:56`（`:disabled="busy || !!pending?.hook_id"`）、`WorkspaceView.vue` 的 `syncMetadata` | pending 与卡片不同步 |
| 运行数膨胀 | `web/server/bridge.py` 的 `stream()`（每次 resume 都会新开 run） | 60 问产生 136 次 run，属正常但放大观察成本 |

---

## 五、结论

1. **流程可用、可跑完一轮**：60 个用例全部最终通过，前端无控制台报错，两路模式都能走到底；计划确认卡片在 24/30 次规划运行中正常出现，点击「按规划生成」后能继续产出 SQL。
2. **唯一真正打断流程的是模型侧 JSON 解析失败**（7 次，占运行 5%），现象是十几秒内静默结束、无版本、无报错文案；重发同问即恢复。修复点在后端解析容错 + 事件补错误文案，不需要改前端交互。
3. **计划卡 6 次缺席不是前端漏渲染**，而是模型没发布计划；需要后端在规划模式下对齐“先计划后执行”的策略。
4. 其余 1 次卡死与 1 次驱动超时属于澄清卡与 pending 同步的边角，已定位到具体判断条件，改法明确。

---

## 附：证据位置

- 逐次尝试：`reports/stability/questions.jsonl`
- 运行级事件构成：`reports/stability/runs.json`
- 失败现场截图：`reports/stability/shots/`
- 驱动脚本：`web/scripts/stability_run.mjs`（可续跑；未改产品代码）
