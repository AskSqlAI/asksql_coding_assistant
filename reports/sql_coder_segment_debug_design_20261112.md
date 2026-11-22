> 独立项目设计基线副本（2026-11-16）。当前代码完成与验证范围见 [实现记录](implementation_status_20261116.md)；下文设计条目不代表全部已验收。

# 独立 Coder SQL / CTE 分段调试设计

日期：2026-11-12。状态：开发方案补充，未实现。作为独立 Coder V1 的明确能力，纳入开发方案 V3。

2026-11-14 补充：debug 完整选项、外围约束与 Let it crash 异常契约统一见 [CLI 全量指令与外围约束](sql_coder_cli_contract_and_constraints_20261114.md)。现有片段分析／构造核心内部规则不在本次外围门禁盘点范围。

## 1. 产品行为

保留现有 Coder 的 CTE／SQL 片段调试：用户指定 SQL 中的目标，程序补齐其上游 CTE 依赖，重建可执行查询，通过用户自己的数据库连接执行，返回结果与定位证据。

分段调试不依赖 SQL 编辑器，CLI、SDK 与后台请求均可调用。同一实现支持列出结构、预览实际调试 SQL、执行目标查询。无需调用我方服务，也不需要让 LLM 重新猜写被调试片段。

明确范围：CTE、UNION 分支、主查询和可独立执行的只读 SELECT 选区。高级方言、嵌套／重名／递归 CTE、CTE 列名列表须按现有解析能力逐项核对，不因当前代码保留了某个关键字就宣称全部支持。

## 2. 已有代码与复用边界

| 现有模块／函数 | 可复用内容 | 独立化处理 |
| --- | --- | --- |
| sql_debug_biz.scan_sql_segments | SQL 扫描、CTE／UNION／主查询结构及位置 | 抽入无 Web 依赖的 SegmentAnalyzer |
| resolve_debug_target | 选区对应调试目标的语义 | 保留旧 Web 适配；CLI 增加名称／行范围选择 |
| _cte_dependency_closure | 上游依赖闭包与声明顺序 | 复用，不另写 CTE 依赖算法 |
| _build_with_sql、build_debug_sql | 重建目标的可执行 SQL | 抽为 FragmentDebugBuilder；解析器通过独立接口接入 |
| _run_cursor | 有界取数、截断、耗时和错误结果 | 复用结果语义，去掉 UI 列宽等字段，适配通用结果契约 |
| sql_coder_debug.execute_query_debug | Coder／报表共享执行入口 | Web 包装保留；独立版接 DatabaseAdapter 与本地版本 |

不能整包直接 import sql_debug_biz：模块混有 Django、业务连接、缓存、消息与 SSE 等职责；部分重建路径还使用内部 SQL 解析器及 customer_id/subject_id。

实施时将纯结构处理和重建能力迁入共享模块，旧 Web、报表和独立 CLI 都调用它；不复制一份调试器，也不改变现有 Web 选区语义。需要新建的是无框架的组合接口，因为现有请求／业务数据源入口不适合独立运行。

## 3. 目标选择与命令

拟定用法：

```text
coder debug --sql-file ./sales.sql --config ./runtime.yaml --list-segments --format json
coder debug --sql-file ./sales.sql --config ./runtime.yaml --cte regional_total --preview --format json
coder debug --sql-file ./sales.sql --config ./runtime.yaml --cte regional_total --format json
coder debug --session <id> --sql-version 8 --cte regional_total --config ./runtime.yaml --format jsonl
```

--list-segments 只解析不连接数据库；--preview 返回实际调试 SQL 不执行。普通 debug 是一次明确的查询执行请求。文件和会话版本是 SQL 来源的不同选择，不能不加说明地混用。

后端使用同一个 DebugRequest：

```json
{
  "session_id": "session_1",
  "sql_version": 8,
  "target": {"kind": "cte", "name": "regional_total"},
  "row_limit": 100,
  "preview": false
}
```

支持的结构目标包括 cte、union_branch、main_query、range。范围选择可使用一基行列，行列对应原 SQL 快照；多 CTE 调试提供显式目标列表及 last/all 结果模式，兼容现有 cte_result_mode 的行为。

名称不能唯一定位时返回候选的作用域与位置，要求宿主指定；不能自动调试同名的另一层 CTE。嵌套作用域无法正确识别时明确返回不支持，而不是提升为整段执行。

原始 SQL 快照是坐标基准，不在选择前 trim、替换换行或重新格式化。浏览器已有 UTF-16 选区由 Web 适配器显式换算；CLI／SDK 的坐标单位固定写进契约，避免中文、emoji 和 CRLF 导致偏移。已有扫描器的 strip 行为需要在共享层抽离时核对原文位置映射。

## 4. 依赖补齐的结果

原 SQL：

```sql
WITH base_orders AS (
    SELECT region, amount FROM orders
), regional_total AS (
    SELECT region, SUM(amount) AS amount
    FROM base_orders GROUP BY region
), final_result AS (
    SELECT * FROM regional_total WHERE amount > 100
)
SELECT * FROM final_result;
```

选择 regional_total 后，应执行：

```sql
WITH base_orders AS (
    SELECT region, amount FROM orders
), regional_total AS (
    SELECT region, SUM(amount) AS amount
    FROM base_orders GROUP BY region
)
SELECT * FROM regional_total;
```

不会把 final_result 的过滤条件加入这次调试。依赖 CTE 可能读取底层表，但不需要执行无关下游分支。

依赖闭包／重建是确定性程序能力，不让模型为了“可执行”自行换字段、补条件或删掉出错表达式。未知方言或不支持的结构返回明确错误；现有 MySQL 5.7 内联路径只能在确认等价且有用例覆盖后启用，不能默默回退到完整查询。

## 5. 执行上下文与回执

执行链：

```text
SQL 文件／确定版本
  → 结构分析与定位
  → 上游依赖补齐
  → 调试 SQL 与参数
  → 用户 DatabaseAdapter
  → 结果／错误／证据 artifact
```

结果包含源 SQL 版本／快照引用、目标位置与类型、依赖列表、实际 debug_sql、参数描述、列元数据、有限行数据、返回行数、truncated、耗时、timeout、错误及 debug_result_id。

截断结果的行数只是返回行数，不声称是完整总行数；行数限制不等于限制数据库执行成本，超时和取消仍由驱动／数据库处理。多目标正常时分别返回结果，遇到解析／执行等异常即停止后续目标，已完成结果仅作 partial 证据，整次命令非零退出；除非使用明确的一致性快照，不宣称多次查询观察到同一时刻的数据。

SDK 将原异常向外抛出；CLI 只在最外层呈现已定义适配异常并保留 traceback，未知异常直接失败。不得 catch 后重跑整条 SQL、换参数、换数据源或为了收集全部结果继续执行；缺少最终回执时也不能假定原查询没执行过。

使用配置中的数据库角色和只读能力。SELECT／WITH 首词不是只读证明，数据修改 CTE 等不在基础支持范围；不能仅凭现有首词白名单承诺没有业务写入。

带参数的片段由用户／宿主提供测试参数并绑定，缺参返回明确错误或现有澄清 checkpoint，不编造参数值。后台返回结构化结果，不等待终端输入。

SP 只调试能够提取并提供明确上下文的查询。现有 build_debug_batch 还支持变量设置与临时表上下文，这与严格只读查询的边界不同；基础版不自动执行整个过程、前置写操作或 CREATE TEMP TABLE。需要会话准备语句的情况单独列入后续适配，不默默复制 Web 的全部 batch 行为。

## 6. 与修复、长期记忆和每日 MD 的结合

一次 debug 留下一份与源 SQL 版本、目标及参数关联的 evidence artifact，替代独立版对 Web 缓存中短期 debug evidence 的依赖。用户请求修复时，Coder 读取该证据和对应 SQL 再修改；源 SQL 已变化时不将旧错误当成新版本的实测结果。

不新增 hash 校验，用已有版本、源快照和目标引用关联即可。文件导入的 SQL 同样先建立快照身份。

每天的操作 MD 记录“调试哪个版本／片段、依赖、结果概况、错误、后续改到哪个版本”，详细 SQL 与数据结果通过 artifact 引用。默认不把业务行数据复制到长期记忆。

debug 成功只说明该片段在该测试上下文可以执行，不代表整条 SQL、SP 或业务口径正确。只有调试过程中用户确认的新口径或澄清选择，才进入已设计的长期 decision／definition 机制。

保留现有“调试是显式动作”的行为。自然语言可以映射到同一个 debug 请求；是否允许 Agent 自主执行查询由用户配置的工具能力决定，本次抽离不顺带改变 Web Coder 的自动执行策略。

## 7. 实施与验收

在开发方案的 P2 抽共享核心时抽出 SegmentAnalyzer／FragmentDebugBuilder；在 P3 接 DatabaseAdapter、debug CLI／SDK、版本证据与每日 MD；跨平台发布前在实际数据库验证。

必要用例包括单 CTE、多层依赖、分叉依赖、多个目标 last/all、UNION 分支、主查询、无效选区、注释与字符串中的伪 CTE 名、带空格／中文／CRLF 的坐标、递归／嵌套／列名列表边界、缺参、SP 独立查询、超时取消和旧版本证据隔离。

复用已有超时、SQL 分析与 Coder 调试相关自检；确需新增的跨模块契约与回归用例放 reports/。本次仅核对源码和补充设计，不运行真实查询、不修改生产代码、不声明全部方言已通过。
