# 记忆模块实现记录

日期：2026-11-18。版本：0.2.0；工作区 SQLite user_version：2。

依据：[记忆模块优化方案](memory_module_optimization_plan_20261118.md)。实现仅修改独立项目，未回写上游工程或迁移基线。

## 已实现

- daily 每天一份 MD，每轮用户交互结束由模型提炼问题、澄清、确认口径、反馈、结果与 SQL 修改，空项省略。SQL 修改同时要求用户有修改意图、正文实际变化；原始请求不裁剪、不正则清洗。
- 同一提交重放使用原回执，不重复调用模型；技术 continue 关联原 turn，保留原始证据和提炼修订，不新增用户轮次。技术补充保留原归档日，次日新反馈另记次日新轮次。
- 长期知识支持 definition、preference、data_experience、troubleshooting。执行前理解定义与反馈，执行后使用 SQL 差异、工作记录及实际观测提炼经验。相同结论补充来源，不制造新规则版本；无新增知识允许空增量。
- artifact 注册表及 artifacts/rules/ 仅收录显式确认的正式口径或约束。模型提供确认标记、当前用户证据 ID 和原话/实际选项引用，程序核对来源。SQL、计划、debug、交互、daily 和长期知识均不注册为 artifact。
- 多轮/澄清反馈均保留 channel、target_refs、meaning、scope、source_refs。完整问题、选项、原始回答进入提炼输入。临时例外放本轮 task_overrides，不写长期规则。
- 时间解析区分业务生效区间与系统获知时间，支持业务变更、历史更正、范围例外、跨期拆分与历史认知复现。未知生效日不冒充始终有效；未解决冲突不按最新记录静默取胜。
- 支持 by_period 与指定修订的 restate，时间视图与相关记忆进入规划/生成/修改共用 schema。SQL 工作记录保存提供的引用、时间视图及模型声明采用的引用；后者不证明内部遵循情况。
- 选择相关知识、历史轮次与工作记录读取，取消最近两份完整日报注入。已审核计划恢复时，相关已选口径实质变化会返回规划；无关知识变化不要求重审。
- 提炼输入、输出与发布状态持久化。recover 补模型提炼或文件发布，不进入 SQL 执行器；执行完成但提炼失败时提示使用 recover。过时待发布日报不能覆盖新版投影。
- forget 删除受管记忆/正式规则/交互来源及派生摘要，清除受影响活动上下文，保留遗忘登记。运行审计、历史 SQL 和外部副本仍在 partial 边界之外，不宣称彻底擦除。

## 模块与复用

| 文件 | 职责 |
| --- | --- |
| memory.py | 轮次证据、知识合并、正式约束、日报发布、检索、重建与遗忘 |
| memory_content.py | 模型输入输出契约、精简与来源要求 |
| memory_time.py | 业务区间与知识时点解析 |
| runtime.py | 接入完整证据、提炼、恢复与执行回执 |
| store.py | 分类登记、工作版本、文件队列及一次性迁移 |

复用 ModelClient、SessionRepository、hook、SQLite、outbox、recover；未增加后台调度器、向量服务或第二套执行器。

## 新版命令与 SDK

```powershell
coder export --workspace ./work --record SQL_RECORD_ID --output delivered.sql
coder export --workspace ./work --artifact RULE_REVISION_ID --output confirmed_rule.md
coder memory show --workspace ./work --id net_sales --history
coder memory show --workspace ./work --type data_experience
coder memory show --workspace ./work --type artifact
coder memory show --workspace ./work --id net_sales --date-from 2026-10-01 --date-to 2026-12-01 --known-at 2026-11-13T00:00:00+08:00
coder memory forget --workspace ./work --id MEMORY_OR_RULE_ID
coder recover --config runtime.private.yaml --run RUN_ID
```

- run 回执 version=2：work_records 返回 SQL/计划引用；artifacts 仅为本轮新形成的正式约束，通常为空。
- memory show/forget 的旧 --artifact 改为 --id；增加 interaction、data_experience、troubleshooting、constraint、artifact 类型。forget 请求文件使用 id。
- SDK：app.export(reference_id, output, kind="work_record"|"artifact")；默认工作记录。memory.snapshot 支持 as_of，或完整的 date_from/date_to（右端不含），可附 scope、known_at。
- 结构化 run 可指定 as_of 或 date_from/date_to、known_at、statistics_mode、restate_revision、task_id、scope；其余业务意图由模型结合任务理解。
- recover 若已有提炼输出，只重发布，不需模型；模型提炼尚未完成时须 --config，不从离线绑定推测密钥。

每轮通常新增执行前、结束两次模型调用。篇幅由提示词约束，不机械截断；显式确认、摘要和相关性的模型判断仍须真实任务回放。

## 旧工作区迁移

首次用 0.2.0 打开 v1 工作区，在数据库迁移事务内转换登记并设置 user_version=2，留下 migration/storage_v2。SQL/plan/debug → work_record，decision → evidence，definition/preference → memory，不补造 artifact。

存量正文和 SQL 换行保留原路径，reference 保存映射；新文件使用方案中的目录。待发布 outbox、缓存回执和遗忘登记同步转换，不长期保留两套来源回退。

旧日志日报不批量重提炼。同日首次生成新版时，旧日志转存 evidence/legacy_daily/ 并保留引用，全文不注入模型。

## 验证与边界

- [完整回归输出](verification_output/memory_regression_20261118.txt)：50 个用例，43 个通过，7 个未配置隔离 MySQL 而跳过。
- [新增记忆回归](test_memory_module_20261118.py)：19 个，覆盖分类、显式确认、问答来源、每日重放、四类知识进入后续生成、反馈纠错、临时例外、计划重审、时间解析、恢复、遗忘、导出及 v1 迁移。迁移包含待发布记忆、旧回执和遗忘登记。
- 原集成、语义抽取及 YAML 等价回归保持通过；更新原模型/HTTP 协议桩和字段引用。完整回归发现 scan 的遗留 print(knowledge) 污染 JSON 输出，已移除。
- python -m compileall -q src/sql_coder 通过。
- 仓库 .venv 指向的 Python312 已不存在；验证使用本机 bundled Python 3.12 与现有 .venv/Lib/site-packages，未修改虚拟环境。

本轮未使用用户密钥连接真实 LLM 或生产数据库。测试验证契约、来源、状态和时间解析，不能代替真实模型的精炼质量、确认意图识别、相关性及 SQL 业务正确性验收；真实 MySQL/生产负载也未在本轮重验。不支持的格式、非法结构与引用直接报错，不静默退回事件日志。

本轮交付为 0.2.0 源码，未生成新 wheel。构建首次因 pip 默认缓存目录权限失败，后续执行授权被拒绝后已停止；现有 reports/dist/ 下的 0.1.2 安装包不包含本轮记忆改动。[构建输出](verification_output/memory_wheel_build_20261118.txt) 仅为失败记录，不是安装包验证证据。
