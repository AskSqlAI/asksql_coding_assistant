> 2026-11-17 当前修订：0.1.2 按源程序等价迁移，覆盖下文旧版本扩展输出和采样默认说明，见 [当前等价契约](yaml_source_equivalence_20261117.md)。

# 复用 convert_dd_to_yaml 的语义 YAML 优化方案

日期：2026-11-16；同日根据用户补充要求修订。状态：原方案及同日实现追踪；仅修改独立项目，原 AskSQL 未改。用户已明确：scan 从读表开始自动生成数据库语义 YAML，只走 AskSQL 语义构建和 convert_dd_to_yaml 这一条链路；不保留独立物理 YAML 生成器，不以先手工导出语义文件作为交付前置条件。

## 1. 结论及对当前独立版的修正

以 `asksql_tasks/packages/yaml_to_dictionary.py:562` 的 `convert_dd_to_yaml` 作为语义导出的复用基线。初次审阅时独立 scanner 仅输出 datasets 结构事实，SemanticCatalog 也只接收 datasets；同日后续实现已切换为下文单链路和原生 tables 读取。

最终只输出原生 `semantic_model.tables` 形状，完整保留 ai_context、relationships、terms、rules 等语义。scan 必须完成“连接用户库—读表与字段—语义构建—内存字典适配—convert_dd_to_yaml—YAML 写出”全流程。所有实现修改留在新项目；当前实现与参数验收见 semantic_extraction_migration_20261116.md；原问题分析保留作迁移依据。

## 2. 已核实的真实调用链

```text
AskSQL 已维护的数据字典
  subject / table / column / table_join / synonym / table_phrase / prompt
                     │
                     ▼
         convert_dd_to_yaml(customer_id, subject_id)
                     │  返回 Python dict
                     ▼
export_subject_yaml 包装 version、database_type、semantic_model
                     │
                     ▼
              yaml.safe_dump → YAML 文件
```

源码位置：

- `asksql_tasks/packages/yaml_to_dictionary.py:562`：主转换函数。
- `asksql_tasks/packages/SQLDictionary.py:857`：当前数据字典全局缓存；相关 getter 读取这份结构。
- `asksql_tasks/packages/lookup.py:13`：枚举提取。
- `asksql_business/views/special_view.py:160`：现有主题语义导出入口，约 185 行调用转换，约 195 行包装 YAML。
- `asksql_business/business/sql_coder_engine.py:647`：原 Coder 直接读取这份语义模型。

这个函数自身不直接扫描业务数据库，负责将字典中的语义组装成模型。独立 scan 必须把其上游读库和语义构建一起迁移，而不是仅复制函数后要求用户提供原 AskSQL 环境。业务库没有包含的人工口径不凭空生成；可选模型补充作为候选保留来源，不能因此调用我方服务。

## 3. 当前覆盖与需要补齐的内容

| 层次 | 当前函数已输出 | 当前需要补齐／核实 |
| --- | --- | --- |
| 主题 | name、description、主题 AI 名称 | 主题来源及所选表范围的明确记录；字典不存在时抛出明确异常 |
| 表 | 表全名、AI 名称、同义词、优先级、description/note、默认时间字段 | 已有 use_view、表模板等字段逐项判定，区分查询语义与 UI／图表配置 |
| 字段 | 全限定名、类型、AI 名称、部分角色、枚举列表、description/note、数值格式 | expression、filter_rule、alias、status、is_static、is_thousands_sep、下钻；保留完整业务含义及已有零值 |
| 关联 | from/to、部分等值列对、join_operator | 原始 ON 条件、基数、权重、来源和多条关联；不能把推断关联标为数据库事实 |
| 术语与知识 | 全局／部分主题同义词、部分 phrase 描述 | 表级作用域判断、字段同义词、带点术语与范围信息 |
| 规则 | 部分 dd_prompts 的 name/description/definition | id、subject_id、eff_scope 及与 SQL 相关的适用范围 |
| 预定义模型与指标 | 主函数未组装 metrics，代码中仅有注释 | 单独盘点 dd_models、指标定义与表达式是否属于 Coder 所需输入；不能凭空填空壳后声称已完整导出 |

“覆盖现有语义层”作为目标成立；从当前代码看，主函数仍存在可确认的遗漏。SQLDictionary 中的 dd_rules 是另一类运行时规则，不能把程序正则替换／平台机制直接混入业务口径，也不能把 metrics 为空理解为用户没有指标。

## 4. 优先修正的问题

### P0：现有 YAML 无法直接输入独立项目

现有导出结构：

```yaml
version: "0.0.1"
database_type: postgresql
semantic_model:
  name: sales
  tables:
    public.orders:
      name: public.orders
      ai_context:
        ai_name: 订单
      fields:
        - name: public.orders.amount
          type: NUMERIC
          ai_context:
            ai_name: 订单.金额
  relationships: {}
  terms: []
  rules: []
```

初次审阅时独立版 `src/sql_coder/semantic.py` 强制读取 datasets/source；`runtime.py` 强制读取 semantic_model.source_id，而现有导出不包含该字段。正式接入会在生成之前失败，不能继续只用新项目自己生成的 datasets 样例验收。

处理：SemanticCatalog 直接接收 tables 原生语义对象，默认不重组、不丢字段。旧文件没有 source_id 时，以调用方显式配置的单数据源绑定，不增加隐式猜测；如果文件明确声明来源／方言且与配置冲突，则报错。原始 YAML 和本轮绑定分别留存。

开发早期 datasets 文件如需保留，使用一个明确、一次性的格式适配入口；不能解析失败后轮流尝试格式，也不维护两份长期语义真值。后续新 scan 同样输出原生 tables 结构。

### P0：虚拟字段可能丢失计算和过滤语义

SQLDictionary.load_columns 已读取 expression、filter_rule、status 等，但导出只输出字段名称和少量 ai_context。status=20 的虚拟字段如果没有表达式，模型可能把不存在的物理列直接写进 SQL。

处理：完整保留原始 expression、filter_rule、status 和角色标志。明确物理字段与派生字段的来源，字段限定名按原值保留；不将展示类型替代计算定义。没有真实定义时明确缺失，不编造表达式。

### P0：关联条件、基数和多角色关联丢失

当前约 672 行将 ON 条件整体转小写，再 split(" and ")、split("=")；约 696 行去掉 11/1N/N1；weight 虽已读取但未输出。去重只按表对，订单.买家与订单.审核人都关联同一用户表时只剩一条。额外常量条件、非等值条件和带引号的标识符无法用当前列对完整表达。

处理：

- 原始 `on_expression` 为完整条件，保持标识符与字符串字面量原值。
- 保留方向、基数、weight、source 及真实源 ID；当前字典未保留的元信息从快照采集补齐，不伪造来源。
- 简单等值列对可以使用已有 SQL 解析能力派生，但只是辅助结构；复杂合法条件按原文表达，不猜列、不替换条件。
- 同表对的不同业务角色分别保留。反向自动边和独立业务边按实际来源区分，不使用表对或内容 hash 充当审批／去重机制。
- 目标表在本次所选范围外时保留明确的 external dependency 标记，不自动读取该表字段或扩展用户范围。需要时由用户用已有 --table/--schema 重新扫描同一链路，不能导出无说明的悬空关联。

### P0：知识和同义词的作用域处理有误

约 743 行本应判断 phrase 前缀，却读取前面循环残留的 table_name；物理表名又与 subject_table_ai_names 比较，可能漏掉当前主题的表级知识。主题前缀词使用 split(".")[1]，例如 `101.净.收入` 被截为 `净`；表级／字段级同义词存在未导出的路径。

处理：采集阶段提供明确 scope 与表／列引用。兼容旧编码时只剥离已识别的作用域前缀，完整保留后面的词语，避免借用其他循环变量。作用域存在歧义就暴露错误；不处理、改写或清洗用户自然语言。

### P0：枚举值可能串列或丢失真实映射

lookup.py 使用 startswith(column_ai_name)，相近字段名可能匹配到其他字段枚举；用 split(".")[-1] 取值会把 U.S.A 截为 A。原始 lookup detail 中还有 column_id、id_type、desc/sql_code 等，当前只输出末段标签，可能丢失“标签对应一组编码／一个 SQL 条件”的含义。

处理：按真实 column_id／字段引用关联枚举；保留展示值、原始条件与来源。若必须兼容旧键，使用明确的完整字段前缀及分隔符并保留整个后缀，不能模糊前缀匹配或只取末段。无法从旧数据确定映射时明确标记缺失，不猜一个数据库编码。

### P1：零值、独立角色和规则范围丢失

- `if column_detail[c]` 会丢失 num_decimal=0、num_level=0，应区分“缺失／None”和有效零值。
- enum 分支会覆盖 ai_type/property。保留 detail_only、百分比、枚举等独立含义，不用一个分类覆盖全部标志。
- dd_prompts 已读取 eff_scope、subject_id、id，导出应保留；进入独立运行时的“适用范围映射”需写清，不直接提升为项目全局规则。
- 业务 YAML 中的既有口径与交互记忆的新版本，应保留来源并按范围／时间处理；不能静默让某一种来源无条件覆盖另一种。

### P1：依赖及性能

主函数依赖一组 SQLDictionary getter；lookup 模块还导入 LLM、分词等无关于枚举导出的能力。直接 import 整个模块会将原工程依赖树带入独立包。

每张表调用 get_column_from_table 会再次扫描全部字段；每个字段枚举又扫描 table_phrases。结构上存在 T×C 与 C×P 的重复遍历。优化为一次采集快照，并生成 columns_by_table、lookups_by_column、terms_by_scope 三类轻量索引，保持原数据顺序及业务含义。

同一份快照贯穿一次导出，避免反复读取正在变化的全局对象。并发更新由已有字典更新协作点或必要短读取阶段协调，不在模型调用期间持锁，不增加 Redis 租约、内容指纹和重复全量校验。

## 5. scan 的唯一端到端链路

```text
coder scan --config runtime.yaml --output semantic.yaml
                          │
                          ▼
          用户自己的数据库配置／只读连接
                          │
                          ▼
      DatabaseReader：schema、表／视图、字段、注释、键及关联
                          │
              可选：显式有界取样
                          ▼
   DatabaseKnowledgeGenerator.generate_knowledge()
      注释语义、字段角色、单位／格式、日期、枚举候选等
                          │
              可选：用户 LLM 补充候选
                          ▼
       复用既有字段映射的 build_dictionary_snapshot()
                          │
                          ▼
            迁移并优化的 convert_dd_to_yaml()
                          │
                          ▼
       包装 version / database_type / semantic_model
                          │
                          ▼
            UTF-8 YAML → 用户指定 output
                          │
                          ▼
             run/chat → SemanticCatalog → Coder
```

从读表开始到写出结束都由同一个 scan 命令自动完成，中途不要求登录 AskSQL、选择原系统主题、手工导出文件或启动原系统。DictionarySnapshot 在每次扫描中自动构建，仅为内存数据，不是用户需准备的输入，也不增加永久数据字典库。

### 5.1 各步骤复用什么

| 步骤 | 既有实现及迁移方式 | 本步输出 |
| --- | --- | --- |
| 枚举表范围 | DatabaseReader.read / DataSourceReader.read 的表／视图枚举能力；使用用户 schema/table 参数 | 本次确定的表清单 |
| 读取结构与可选样本 | DatabaseReader.read_with_samples；迁移后 sample_size=0 仍读取字段、注释及键，且完全不读取业务行 | 本次结构与有界样本数据 |
| 语义构建 | DatabaseKnowledgeGenerator.generate_knowledge 和所需纯辅助函数／配置；不调用其 generate_yaml | 内存中的知识对象 |
| 内存字典适配 | 从 YAMLToDictionaryConverter 抽取、修正所需字段映射，直接接收知识对象；不经 load_yaml_file 或旧全局字典 | subject/table/column/join/lookup/term/prompt 的明确快照 |
| 语义组装 | 迁移 convert_dd_to_yaml 的主体逻辑；显式接收快照与本次 source/scope | 唯一的 tables 语义模型 |
| 文件输出 | 复用现有导出封装方向，用 safe_dump 输出；密钥和连接串只留在连接适配层 | 可由独立 Coder 直接读取的最终 YAML |

知识对象与旧 DD getter 使用的结构不同，因此保留一层薄内存映射是衔接现有程序所必需；这层只复用并适配已有字段映射，不重新设计另一套语义推断。所选表即本次模型范围，不要求外部 customer_id/subject_id；旧算法所需主题信息由扫描上下文构造，不伪装成原系统账号。

### 5.2 不保留的旁路

- 删除当前 scanner.py 自行拼 datasets YAML 的职责；物理反射只能作为上述 Reader 内部步骤。
- 不调用 DatabaseKnowledgeGenerator.generate_yaml / convert_knowledge_to_yaml 写第二种最终 YAML；只复用 generate_knowledge 的语义分析。
- 不生成中间 YAML 再读回，也不经过旧全局字典重载、旧应用启动或 Web 导出 API。
- 不新增 scan-raw、scan-legacy、--metadata-only、--from-snapshot 等另一条扫描出口；取样和 enrich 都是同链路内部选项。
- 原 AskSQL 的现有导出文件可以供 run/import 读取或作为测试样例，但不构成 scan 的另一种数据来源或交付前置条件。

### 5.3 自动语义构建与可选项

默认 scan 即执行读表、注释／类型语义分析、内存字典构建和 convert_dd_to_yaml，不能把 --enrich 解释为“不开就跳过语义层”。既有 get_ai_name 等规则函数会分析数据库注释；其派生名称与原注释分开保留，不新增针对用户问题的正则清洗。

保留 sample-rows=0、enrich=false 的既有默认值：不采样、不调用 LLM，但语义构建步骤仍运行。显式 --sample-rows N 才进行有界取样并产生观测到的枚举候选，不声称穷举了整列；--enrich 才调用用户配置模型补充候选。任一已启用步骤失败直接抛错，不退回物理 YAML，也不跳过转换后报告成功。

没有元数据或样本支持的业务口径应明确为空或待确认；自动生成完整格式不等于凭空获得企业人工口径。源注释、结构事实、样本观测和模型建议保留各自来源；扫描本身不把候选写成用户确认记忆。

scan 不等待终端澄清，也不要求用户逐表批准。可表达的不确定性作为候选保留，真正使用时由 Coder 的既有澄清流程处理；数据库、模型和转换异常不能伪装成“不确定候选”。阶段进度复用现有 EventSink／JSONL，只有最终文件按既有覆盖与原子发布契约写出后才回执成功，不另建工作流引擎。

### 5.4 迁移时必须打通的断点

- 原 read 默认偏向表名枚举，要继续调用结构读取步骤；修复 sample_size=0 的 sample_data 未定义路径。
- PostgreSQL public 不应被忽略；schema/table 范围从读表阶段贯穿整个链路。
- 原知识生成器有固定目录诊断写出，迁移后使用工作区日志／诊断接口，不写安装目录。
- 数值枚举分析不能用英文占位说明覆盖原字段注释；默认时间、detail_only、零小数位等跨知识对象—DD—YAML 的含义要一致。
- 原关系在 generate_knowledge 阶段也按表对命名，必须连同 Reader／DD／最终导出一起保留同表对的多条真实外键／业务角色，不能只修最后一步。
- 不整包导入 SQLTaskExtra 或反向转换类；只提取所需纯函数与映射。反向类中的 print(model)/exit(0) 不在主函数直接路径，迁移的内存映射也不得经过它。

## 6. 对独立项目的修改范围

| 模块 | 建议变更 |
| --- | --- |
| semantic.py | 直接读取 scan 最终 tables YAML，保留完整字段；建立按表／列／关联查询的轻量视图，不另建缩水 schema |
| runtime.py | 适配旧导出缺少 source_id 的显式配置绑定；新增／导入／恢复使用同一语义加载器；保持同一轮语义与记忆快照 |
| scanner.py | 改为唯一全链路编排入口：Reader → KnowledgeGenerator → 内存 DD 映射 → convert_dd_to_yaml → 文件写出；移除独立物理 YAML 拼装 |
| 新的 dd_export.py | 放迁移后的 convert_dd_to_yaml 及所需内存映射；直接处理本次 scan 自动构建的快照，不要求用户准备快照 |
| examples 与 reports 测试 | 使用原生 AskSQL 导出样例和经过脱敏的真实业务语义验证；不再只测新项目自行构造的 datasets 样例 |
| 其他部分 | CLI 仍沿用 scan/run/import；不增加命令，不改原 AskSQL Coder，不扩展 HTTP/MCP 或指标编译器范围 |

## 7. 实施顺序与验收

1. **固定唯一链路和中间契约。** 明确 Reader 输出、知识对象、内存 DD 和最终 tables YAML 的字段对应、来源及合法空值；现有导出文件仅作对照，不作为 scan 的前置输入。
2. **在新项目迁移并打通全链路。** 从用户数据库自动读表开始，复用所需语义分析和字段映射，接通 convert_dd_to_yaml 与输出；不再先交付一个旁路物理扫描器。
3. **同时打通消费端与修复语义损失。** SemanticCatalog 直接读取最终输出；修复虚拟字段、枚举映射、各阶段多关联、作用域、零值和默认时间等问题。
4. **跑端到端与业务回放，再优化重复遍历。** 主验收为数据库 → scan → 语义 YAML → Coder，不能只用手工 YAML 或 mocked 扫描结果替代全链路。

有回归风险的必要验证：

- 从真实测试数据库读表开始，scan 自动经过 Reader／知识构建／内存 DD／convert_dd_to_yaml，最终文件直接交给 CLI／SDK 的 read_schema／生成提示词；规则、注释和关联没有丢失。
- 默认无样本／无 LLM 仍经过同一语义链路；显式取样或 enrich 只改变可用证据，不改变最终组装器。使用临时数据库做端到端验证，不以程序替身代替这条链路的主验收。
- 知识构建、DD 适配、最终转换或 YAML 写出任一步失败，整次 scan 非零退出，不发布成功产物、不换走旧物理 YAML；重新指定输出是用户显式操作，不是后台补救。
- 虚拟净额表达式、过滤条件、默认日期、字段别名、枚举标签与真实条件、零小数位正确保留。
- 大小写敏感标识符、含常量的 ON、非等值连接、同表对多角色及主题外引用行为明确。
- 表级／主题级知识正确隔离，带点术语和枚举值不截断，字段近似名称不串列。
- 提取文件不包含连接串、密码或 API Key；未知主题和缺失必需字典数据直接报错，不返回空语义或回退到物理 schema。
- YAML 既有口径与记忆发生冲突时使用已有确认流程，不把成功 SQL 或模型建议转成用户确认。

不为简单说明文字新增测试；此处验证仅覆盖语义转换、跨模块契约和来源隔离。

## 8. 本次证据与边界

静态检查覆盖主函数、SQLDictionary getter/loaders、lookup、导出视图、原 Coder provider 和独立项目 SemanticCatalog/scanner。

另外对未改动的主函数及枚举 helper 做了 AST 隔离执行，使用合成字典访问器，不导入 AskSQL 应用、不启动数据库或模型。证据见 `convert_dd_to_yaml_review_evidence_20261116.json`：两个同表对关联只导出一个；存在主题外目标；虚拟表达式与零小数位丢失；表级知识漏导；枚举输出 ACTIVE/A，分别对应串列和 U.S.A 截断；eff_scope 缺失；未知主题返回空对象。

这些例子证明相应代码路径存在问题，不表示已经统计生产数据中的发生比例。以上是初次审阅时的原代码证据；原工程未改。后续独立实现已迁移链路、完整参数并修正可确定的语义丢失，见下节，不能据此声称所有生产字典已经完成回放。

## 9. 同日完整迁移结果

已迁入 Reader 的 read_with_samples、Generator 的 generate_knowledge 与原 25 个方法、config.py 全部 12 组配置，接通唯一内存 DD／convert_dd_to_yaml 出口。scan 默认关闭采样仍执行分析；配置覆盖、原有未用项和接口适配均见 [迁移说明](semantic_extraction_migration_20261116.md)。旧物理 YAML scanner 已移除，旧 datasets 仅保留输入兼容。

自动读库不包含原 AskSQL 服务器的人工口径存储；terms／metrics／rules 在输入知识对象已有时保留，缺少真实定义时留空。已保留表达式与范围的传递能力，不等于数据库扫描能够推断所有企业人工语义。
