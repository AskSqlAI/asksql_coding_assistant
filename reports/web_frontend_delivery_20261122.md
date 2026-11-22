# Coder 前端：实现与验收记录

日期：2026-11-22。范围：`web/`（前端 + 本地桥接），未改动 `src/sql_coder/` 任何文件。
基准：`ask-SQL-web-manager` 现役编辑页 `views/main/SqlCoderWorkspace.vue`（`sqlCoderEditor.vue` 路由已注释，是死代码，不作基准）。

## 一、怎么跑

```bash
# 1) 桥接（只 import 现有 SDK，不改后端）
cd web && ../.venv/Scripts/python.exe server/bridge.py --config ../runtime.private.yaml --port 8777

# 2) 前端
cd web && npm install && npm run dev      # http://127.0.0.1:5173
# 或构建后由桥接直接托管（npm run build 后访问 http://127.0.0.1:8777）
```

## 二、功能清单与验收

| # | 功能项 | 状态 | 证据 |
|---|---|---|---|
| A1 | 顶栏：返回、标题+`方言 · SQL vN`+主题、历史、新增对话 | 完成 | `02_editor/05_workspace_committed.png` |
| B1 | 分区标题 + 验证状态四态（未运行/已过期/片段通过/失败） | 完成 | `04_validate/07_validate_real_db.png`（本次查询片段通过） |
| B2 | 复核条：模型改动/手改两态、图例、提示、上一块/下一块/展示差异 | 完成 | `02_editor/06_review_detail.png` |
| B3 | 工具条：复制/格式化/验证/未保存/目标行区间/查看结果 | 完成 | `02_editor/05_workspace_committed.png` |
| B4 | CodeMirror 编辑器：行号、SQL 高亮、左侧 3px 绿/蓝/红/紫标记条 | 完成 | `02_editor/06_review_detail.png` |
| B5 | 结果区：运行结果/执行 SQL 两个页签、表格、失败态、loading | 完成 | `04_validate/07_validate_real_db.png` |
| B6 | 两条拖拽分割（左右 30–75%、结果区 15–65%） | 完成 | 代码 `WorkspaceView.vue` `startResize/startResultsResize` |
| C1 | 分区标题 + 阶段标签（编写 SQL/制定计划/等待审核/等待补充信息） | 完成 | `02_editor/05_workspace_committed.png`（制定计划） |
| C2 | 空态欢迎 | 完成 | 新建空工作区首屏 |
| C3 | 每轮消息块：用户气泡 + 思考过程折叠（N 步）+ Markdown 结果 | 完成 | `02_editor/05_workspace_committed.png`（思考过程 4 步） |
| C4 | 澄清卡片：1/N 分页、序号+推荐、其他补充、确认并继续、收起 | 完成 | `03_chat/03_clarification.png` |
| C5 | 计划审核等待条（按规划生成/取消等待） | 已实现，未取得真实样本 | 见「四、已知缺口」1 |
| C6 | 输入区：普通/计划、快捷命令、发送/停止/处理中 | 完成 | `02_editor/05_workspace_committed.png` |
| C7 | 快捷命令 `/sql_fix`、`/sql_explain`、`/sp`（手打与菜单都生效） | 完成 | 代码 `CoderChat.send()` → `request_intent` / `coding_profile` |
| D1 | 历史版本弹窗：版本选择、摘要、预览、在对话中恢复 | 完成 | `05_history/08_history_modal.png` |
| D2 | 新增对话弹窗：名称/数据主题/SQL 方言，创建前先保存手改 | 完成 | `06_create/09_create_modal.png` |
| E1 | 忙时只读、按钮 loading/禁用态 | 完成 | 执行中按钮变「停止」 |
| E2 | Ctrl/⌘+S 保存、离开自动保存、未保存拦截 | 完成 | `SqlEditor` `Mod-s` → `saveEditedSql` |
| E3 | 响应式 <900px 竖排 | 完成 | 代码媒体查询 |
| E4 | 列表页：列头对齐、搜索、更新时间、删除（Popconfirm） | 完成 | `01_entry/10_list.png` |
| F1 | SSE 流式事件（消息增量、工具步骤、提交、等待点） | 完成 | 真实运行事件流 |
| F2 | 断线/重进的收敛：状态轮询到终态并刷新消息 | 完成 | `monitorRun`（1.5s × 160） |

## 三、真实测试证据（非模拟）

1. **真实模型生成**：界面发送 → 后端事件流 302 条 `message.delta` → `work_record.committed` → SQL v1。
2. **真实模型澄清**：模型提 3 问 → 卡片 1/3 → 逐题选推荐 → 确认并继续 → SQL v3 落版（`03_chat/03_clarification.png`）。
3. **真实规划模式**：切「规划」→ 指令 → SQL v3→v4，阶段标签为「制定计划」，模式在会话中持久化。
4. **真实数据库验证**：`116.63.9.146:13306` 返回 5 行、438 ms，副标题「本次查询片段通过」（`04_validate/07_validate_real_db.png`）。
5. **删除链路**：新建 `ui_delete_probe` → DELETE 接口 → 列表中不再存在。

## 四、已知缺口（未修完，按实说明）

1. **计划审核等待条没有真实样本**：两次规划模式运行里模型直接产出 SQL、没调用 `publish_plan`，因此 `coder_plan_review` 检查点没有出现；UI 分支已实现（`CoderChat` 的 wait-bar + 按规划生成），但没拿到真实待审计划可截。
2. **历史消息里 SQL 代码块重复**：后端会话只持久化纯文本，artifact 关联在持久化时丢失，重新进入后同一段 SQL 既在代码块里、又在编辑器里。在线流式时不会重复。
3. **澄清回答那一轮的提问 run 归属为空**：`resume` 期间的 `run.started` 指令与用户答文不一致，配对落到空 run，表现为一条孤立用户气泡。
4. **模式切换依赖清空上下文**：后端执行时读的是持久化上下文里的 mode，桥接在无待决事项时清空 `session.context` 让下一轮按新 mode 重建。带待决事项时不允许切模式。
5. **删除是桥接层级联**：后端仓储没有“删除会话”语义，桥接按 `session_id` 清记录与 `records/` 文件；运行中拒绝删除。未与后端团队确认这是否是期望的删除语义。

## 五、审核记录

两轮独立审核（不写代码，只挑刺）。第一轮 18 条、第二轮 17 条逐项复核：
- 已修：发送前保存、选区格式化、Ctrl+S、结果 loading、列表更新时间/删除、新建继承主题、主题重复方言、结果区多余底栏、历史 run 归属与步骤、模式/SP 持久化、级联删除、路由切换收尾、监控收敛。
- 未修/部分：上面「四、已知缺口」5 条。
