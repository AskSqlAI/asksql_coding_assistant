# Prepare 与执行上下文精简

> 同日后续修订：下文为第一次压缩上下文的历史记录；当前只读契约、evidence 移除和 55 项回归结果以 [只读 prepare 实现记录](prepare_readonly_memory_20261119.md) 为准。

日期：2026-11-19。

## 问题与修改

检查 `content/state/logs/model_calls.jsonl`：最后一次 prepare 的 daily_index 约 4,600 字符；对应 planner 的原始 conversation 约 3,600 字符、memory_context 约 3,600 字符。其中重复包含取消城市维度的历史、计划正文及当前 SQL。数字为紧凑 JSON 字符数近似值，不是 token 数。

复用现有 MemoryCoordinator、daily 摘要、口径版本选择及 SQL 历史工具，调整传给模型的上下文：

- prepare 的本轮证据只保留用户原始 instruction / answers、action 和业务时间／范围。完整证据仍保存在原交互记录中。澄清问题与选项保持完整，不处理用户原文。
- prepare 只读最近 3 轮 daily 摘要；任务状态只带目标、已确认条件、阶段及版本号，移除完整 checkpoint、历史 clarification、plan 和 work_record 索引。
- prepare 输出空字段可省略；只选相关口径，必要时给一两句 guidance，不复述任务、对话、计划或 SQL，也不替 planner 制订执行步骤。
- planner 的 conversation 复用这 3 轮摘要，只出现一次；口径只带定义、范围、有效期间及引用 ID 等业务字段，移除存储路径和运行元数据。
- 不再把 daily_memory 和 selected_work_records 正文复制到执行 schema。当前 SQL、计划、已确认条件保留在各自已有字段，历史 SQL／计划通过现有工具按需读取。
- 较早缓存的 daily/work selection 仍可解析，工作记录仅保留引用，不读取正文。移除 prepare 中意外输出到终端的 source ID 调试 print。

## 验证

新增 `test_prepare_context_20261119.py` 覆盖最近轮数、用户原文、单份对话、缓存工作记录不读正文，以及口径期间与存储元数据分离的跨模块契约。原记忆回归中旧 daily_memory 断言改为验证 conversation。

现有 CLI HTTP 自检桩原来对非流式 JSON 请求也返回 SSE，修正为按请求 stream 参数返回 JSON 或 SSE，生产模型协议不改。

完整回归共 54 项：47 项通过，7 项 MySQL 集成测试因未配置 `CODER_MYSQL_TEST_CONFIG` 跳过，无失败。

本次使用隔离 SQLite 工作区及脚本模型验证，不代表真实模型的摘要／提示质量已完成人工业务验收。下一次正常运行会在原日志中记录精简后的请求；已有日志不改写。
