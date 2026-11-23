# 稳定性问题 1 / 4 解决方案

日期：2026-11-22　对应报告：`reports/stability_report_20261122.md`
范围：问题 1（规划器 JSON 解析失败）、问题 4（失败轮次不留痕）。
两处根因都在后端；本文给可直接套用的改法与验证口径，前端/桥接部分只需配合展示。

---

## 问题 1：规划器返回的 JSON 解析失败（`MODEL_DECISION_INVALID`）

### 1.1 事实（已用真实日志回放确认）

从 `content/state/logs/model_calls.jsonl` 取全部字符串型决策输出（16 条，其余 733 条providers 已直接返回对象）：

| 失败形态 | 条数 | 说明 |
|---|---|---|
| 尾部多一个/两个右括号 | 5 | `json.loads` 报 `Extra data: line 1 column 1199`，但少一个 `}` 就能解析 |
| 尾部多一段内容（第二个 JSON 或说明文字） | 2 | `Extra data: line 3 column 1` |
| 被截断 / 缺逗号 | 8 | 现有 `close_unbalanced_json` 已能补齐 |
| 结构性损坏（缺逗号 + 多括号） | 1 | 任何静态修复都不能安全还原 |

现有代码只做了「补缺失括号」（`close_unbalanced_json`），没有处理「多出内容」，所以前两类直接抛错。

### 1.2 方案 A（必做）：解析器补两级结构修复

`src/sql_coder/agent/json_repair.py` 新增：

```python
def trim_extra_closers(text: str, limit: int = 3) -> Optional[str]:
    """模型偶尔在结尾多写一两个 `}`/`]`：逐字节去掉末尾闭合符，返回第一个能整体解析的文本。"""
    value = str(text or "").rstrip()
    for _ in range(limit):
        if not value or value[-1] not in "}]":
            return None
        value = value[:-1].rstrip()
        try:
            if isinstance(json.loads(value), dict):
                return value
        except (json.JSONDecodeError, ValueError, TypeError):
            continue
    return None
```

`src/sql_coder/model.py` 的 `_coerce_plan_payload`（第 80 行那个 `except` 分支）改为按序尝试：

1. `json.loads(raw_text)` —— 不变；
2. `trim_extra_closers(raw_text)` —— 新增，覆盖「多括号」；
3. `JSONDecoder().raw_decode(raw_text)` 取首个完整对象，**仅当**结果是 dict 且含 `action` 或 `output` 才接受 —— 覆盖「尾部多一段」；
4. `close_unbalanced_json(raw_text)` —— 保留原逻辑；
5. 仍然失败才 `raise ValueError(reason)`。

第 3 步的 `action`/`output` 守卫很关键：不加守卫会把 `{"summary":...}` 这种半截对象当成决策，导致 planner 拿到空 action 提前收工——那比失败更难查。

### 1.3 方案 B（已落实，2026-11-23）：一次结构修复重试

最终没有改在 engine 层，而是放在 `ModelClient.json()` 里——只有这一层同时握有**原文**和**解析错误**，把两者拼进提示词才成立。

`src/sql_coder/model.py`：

- 新增常量 `REPAIR_INSTRUCTION`（英文）：只允许改结构（补/删括号与逗号、转义、去掉 JSON 之后的说明或第二个对象），禁止新增、删除、改写任何字段与文字；并且**只规定最外层键**：回复必须是 `{"repaired_result": <原文修复后的内容>}`，内层键不在提示词里约定——因为同一个入口也服务 memory.prepare 等非 planner 决策。代码取 `value["repaired_result"]`，只要求它是 dict（维持 `json()` 的返回契约），不假设任何字段名；裸值一律视为不遵守契约。
- 新增 `_repair_decision(text, error, tag)`：复用 `_request()` 走同一套 provider/thinking/json_object 参数，payload 为 `{"parse_error": ..., "invalid_decision": 原文}`，`stream=False`；
- `json()` 的 except 分支：先尝试修复，成功即返回，失败才抛 `MODEL_DECISION_INVALID`（仍带 chars/error/head/tail 诊断）。

三个约束，缺一不可：

1. **只修一次**：修复结果仍不可解析就返回 None，不循环；
2. **必须含 `action`**：修复层只回一句 summary 也不算数，避免把"半截对象"当成 planner 的决策；
3. **不猜内容**：修复调用自身失败（网络/超时）按 `ModelError` 抛出，不用旧结果兜底。

验证（真实模型，非模拟）：取日志里那条「缺逗号 + 多括号」的结构性损坏，直接调 `_repair_decision`：

- 返回含 `summary/confirmed/action` 的 dict，`action.tool = request_clarification`；
- **修复结果里每一个字符串都能在原文中逐字找到（缺失 0 个）** —— 说明没有重新生成内容；
- **修复回复最外层键恰为 `repaired_result`**，解包后形状与原文一致（该样本仍是 planner 决策：`summary/confirmed/action`），无新增取值。

脚本：`reports/repair_decision_check_20261123.py`，输出留档 `reports/repair_decision_probe_20261123.json`。

已知代价：这次修复调用不计入 engine 的 `budget.model_call()`（budget 在 engine 侧，ModelClient 看不到），正常情况下几乎不触发，暂不为此加钩子。

### 1.4 方案 C（可观测）：把修复方式写进日志

`_coerce_plan_payload` 改为返回 `(dict, repair_kind)`（唯一调用点在 `model.py:219`），`json()` 里落日志：

```python
value, repair = _coerce_plan_payload(text)
self._log({..., "output": _decoded(text), "repair": repair})
```

`repair` 取值 `strict / trim_closers / first_object / close_unbalanced`。以后跑回归可以直接统计「有多少轮依赖修复」，不用再翻 traceback。

### 1.5 落实记录（2026-11-22，只做 1.2）

已按 1.2 改代码，未做 1.3（重试）与 1.4（日志 repair 字段）：

| 文件 | 改动 |
|---|---|
| `src/sql_coder/agent/json_repair.py` | 新增 `trim_extra_closers()`（去尾部多余闭合符，最多 3 次，只接受完整 dict） |
| `src/sql_coder/model.py` | 新增 `_decode_decision()`；`_coerce_plan_payload` 的 except 分支改为 strict → trim_closers → raw_decode(带 action/output 守卫) → close_unbalanced |

验证脚本：`reports/json_decision_repair_check_20261122.py`（回放真实日志，不造样本）。

### 1.6 验证结论（离线，可复跑）

用上面的算法回放 16 条真实失败输出：

| 处理方式 | 条数 |
|---|---|
| trim_closers | 5 |
| raw_decode（首对象） | 2 |
| close_unbalanced（原有） | 8 |
| 仍需重试兜底 | 1 |

即 **15/16 在解析层解决，1/16 由一次重试解决**，且没有一条靠编造内容。

### 1.7 影响面与风险

- 只改决策解析与 planner 调用，不动工具、不动数据契约、不动前端。
- 风险点：`trim_extra_closers` 可能把「合法的嵌套对象」误裁。已用 `isinstance(..., dict)` 与整体可解析双重约束，且只在 `json.loads` 失败后才走。
- 回归口径：现有 47 项回归不动；新增一条单测——把本文 16 条样本作为 fixture，断言 15 条能解析、1 条抛 `MODEL_DECISION_INVALID`。

---

## 问题 4：失败轮次不留痕

### 4.1 事实

`runtime.py:386` 只发 `{"status","error_type"}`，`finish_run` 也只存 `error_type`；会话 `conversation` 不记录失败。结果是：前端只在当次 SSE 里显示错误，刷新后完全看不到这一轮失败过，也无法知道原因。7 次真实失败全部如此。

### 4.2 后端（两处，各一行）

`runtime.py:382-388`：

```python
except BaseException as error:
    status = "cancelled" if isinstance(error, (CoderCancelled, KeyboardInterrupt)) else "failed"
    repository.save_context(context)
    self.finish_run(run_id, status, error_type=type(error).__name__,
                    error_message=str(error)[:1000])
    self.workspace.event(run_id, "run.failed", {
        "status": status, "error_type": type(error).__name__,
        "error": str(error)[:1000], "code": getattr(error, "code", "")})
    ...
```

`finish_run` 已是 `**extra` 透传（`runtime.py:212-219`），无需改签名。

### 4.3 桥接（`web/server/bridge.py`，允许改）

`detail()` 增加：

```python
"last_error": self.last_error(session),
```

```python
def last_error(self, session):
    failed = [run for run in self.app.workspace.rows("run")
              if run["session_id"] == session["id"] and run["status"] == "failed"]
    if not failed:
        return None
    run = max(failed, key=lambda r: r.get("ended_at") or "")
    return {"run_id": run["id"], "at": run.get("ended_at"),
            "error": run.get("error_message") or run.get("error_type") or ""}
```

后端未部署时该字段回退到 `error_type`（显示为 `CoderError`），至少能看出「这一轮失败过」。

### 4.4 前端（`web/src`）

1. `utils/stream.js` 的 `run.failed` 分支：不再只写 `state.error`，同时往该轮插一条系统消息
   `{ role:'system', run_id, failed:true, error }`。
2. `components/CoderRun.vue`：`failed` 消息渲染为一行红字「本轮运行失败：{原因}」，不带气泡、不参与 Markdown。
3. `views/WorkspaceView.vue` 的 `loadWorkspace`：若 `detail.last_error` 的 `run_id` 不在已渲染消息里，在末尾补同一条系统消息——这样刷新后仍可见，且不会重复。

### 4.5 验证步骤

1. 断网或把 planner 输出写坏，触发一次 `run.failed`；
2. 当次界面可见「本轮运行失败：…」；
3. 刷新页面，该行仍在（来自 `detail.last_error`）；
4. 重新提问成功后，失败行保留在该轮位置，不覆盖。

---

## 附：若你指的是「澄清卡切换瞬间卡死」（我上条消息里的第 4 条）

三行前端改动即可，不涉及后端：

1. `WorkspaceView.sendClarification` 提交成功后立即 `current.value.pending = null`，并置 `stream.progress = '正在继续…'`；
2. `CoderChat` 的模式切换 `:disabled` 去掉 `|| !!pending?.hook_id`（保留 `busy`），pending 只禁用发送；
3. 若 `syncMetadata` 拿到 `pending` 但页面没有卡片，用 `watch(pending)` 强制重建卡片（现在只在挂载时读一次）。

---

## 落地顺序建议

1. 问题 1 方案 A（解析层，收益最大，5+2 条直接消除）；
2. 问题 4 后端两行 + 桥接 + 前端展示（让后续失败可复盘）；
3. 问题 1 方案 B（重试兜底）与 C（日志），最后做，用于收敛残余 1/16。
