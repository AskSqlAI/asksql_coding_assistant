# 数据库扫描到 YAML 的源程序等价迁移

日期：2026-11-17。修订版本：0.1.2。按用户最新确认执行，取代 0.1.0／0.1.1 中对 YAML 的扩充及语义算法修正。

## 确认边界

字段语义、枚举、默认日期与其他字段判断：业务库 → read_with_samples 的示例数据 → 原 DatabaseKnowledgeGenerator.generate_knowledge。原算法、类型清洗、参数读取位置和判断顺序保持一致。

原 subject/export_yaml 读取 AskSQL 已维护主题字典，并非数据库扫描接口；CLI 不连接或复制 AskSQL 主题库。用户已确认：joins、terms、rules 等依赖 AskSQL 表的内容，按源导出函数的空字典默认处理；不能由 CLI 根据物理外键、输入知识扩展字段或 LLM 建议自行补造。

## 实际改动

1. 原样提取 subject/export_yaml 最终调用的 convert_dd_to_yaml 函数，以及原 get_column_lookup_option 函数，放入 extraction/upstream_yaml_export.py。函数体未改写，不导入原工程启动依赖。
2. 每次调用单独绑定局部字典访问器，不使用全局客户缓存；scan 的知识对象仅负责生成当前表／字段所需 DD。字段 AI 名称按原 load_columns 的表名／字段名限定方式构造。
3. 最终导出只执行原函数体。relationships={}，terms=[]，rules=[]；convert_dd_to_yaml 原样输出，不附加 metrics、source_id、kind、primary_key、indexes、采样诊断等自定义字段。字段内部也不追加 nullable、default、database_type 等物理元数据。2026-11-20 起 render_knowledge 在 convert_dd_to_yaml 之外补一个 `semantic_model.source_id`（多库时用于确定会话与 debug 的连接），转换函数本身与其等价性未变。
4. generate_knowledge、_analyze_table、枚举、日期、详情和评分等原分析方法恢复源逻辑；不再使用迁移版的按表枚举缓存修正、原类型参数绕过清洗、零格式修正、额外角色保留或顺序调整。
5. Reader 恢复原采样统计：非空值去重；普通字段预览前 100 个唯一值；字符列满足源条件时执行 DISTINCT，sample_values 为该 DISTINCT 结果，unique_count／total_count 均按源规则计算。默认采样 2000 行；显式 sample_size=0／--sample-rows 0 仍可关闭采样。配置显式 0 优先于默认值。
6. 普通采样通过数据库引擎执行，避免被 debug 的 max_rows／max_result_bytes 截断后改变分类输入；连接使用既有只读／超时配置。MySQL RAND() 与 PostgreSQL／SQLite RANDOM() 仅是数据库方言适配。
7. 连接、路径、明确关闭采样时的未初始化变量、异常抛出仍由独立端适配；不复制原程序的吞错空成功、固定安装目录诊断写入。默认诊断仅保留在实例，可选写出用户指定目录，不影响 YAML。
8. --enrich 原先追加 suggestions，不属于此次源程序链路；0.1.2 明确拒绝该选项，不调用模型，也不输出扩展候选字段。模型辅助业务任务仍使用 run／chat。

## 结果形状

```yaml
version: 0.0.1
database_type: mysql
semantic_model:
  name: sales
  description: 销售分析
  ai_context:
    ai_name: 销售
  tables:
    sales.orders:
      name: sales.orders
      ai_context:
        ai_name: 订单
        weight: 3
        synonyms: []
        default_datetime_field: ''
      fields:
        - name: sales.orders.amount
          type: NUMBER
          ai_context:
            ai_name: 订单.金额
            property: normal
  relationships: {}
  terms: []
  rules: []
```

以上仅说明形状；字段 property、ai_type、描述及格式以原算法和原导出函数的实际结果为准，不按示例强行指定。

## 对源行为的保留

等价不是在迁移中顺手修复算法。源枚举判断、同名字段缓存、类型清洗导致的 ENUM 参数丢失、lookup 前缀匹配／带点值截断、零格式省略、详情角色被 enum 覆盖、关联命名去重等行为均以原函数为准，不宣称已经修正。

字符列 DISTINCT 在源程序中没有条数上限，本次保留这一规则，不能把 sample_size=2000 描述为全部取数最多 2000 行。Reader 历史新增的 max_distinct_values 参数为接口兼容保留，不再限制此 DISTINCT；与知识生成器 ENUM_CONFIG.max_distinct_values（实际参与枚举判断）不是同一个参数。需要改变扫描成本或修复源算法时应单独变更，不在等价迁移中实施。

人工业务语义未保存在业务库时不会自动产生。相同示例数据、相同配置、相同 DD 输入应得到与原程序一致的输出；不同样本、不同人工字典或随机抽样自然可能产生不同内容。未使用用户现有 semantic.yaml 或 runtime.private.yaml 覆盖生成结果。

## 验证方法

不再仅以新实现自己产生的 YAML 自证正确。新增 test_yaml_equivalence_20261117.py：

- 对同一份包含中文／英文、金额、日期、长文本、显式 ENUM、跨表同名字段、两条外键的数据，分别执行独立加载的原知识生成器和迁移类，比较完整知识对象。
- 对同一份完整 DD，分别执行原导出函数＋原 lookup helper 与迁移调用，比较完整结构；零格式、前缀冲突、带点枚举值及作用域等源行为亦保持一致。
- 执行原 Reader 采样方法与独立 Reader，针对真实临时 SQLite 的同一份全量样本比较返回统计对象。
- 检查从知识对象映射出的字段 AI 限定名，以及空 joins／terms／rules 和最终根结构。

原函数以 AST 隔离执行，只提供必要数据和函数依赖，不启动 AskSQL，也不访问其系统库。源码比较为一次性验证证据，不在运行时增加 hash／指纹门禁。

证据：verification_output/source_equivalence_20261117.json。完整安装包回归结果见 verification_output/integration_equivalence_wheel_20261117.txt；它同时覆盖原有核心会话、记忆、CTE 调试与真实 MySQL 用例。真实模型效果、Linux 和生产大表扫描不在此处验收范围。

## 安装与重新生成

```powershell
python -m pip install "C:/Users/dell/PycharmProjects/sql-coder-cli/reports/dist/sql_coder_cli-0.1.2-py3-none-any.whl[mysql]"
coder --version
coder scan --config runtime.private.yaml --output semantic.source.yaml --sample-rows 2000
```

使用新输出路径便于与此前文件对照。0.1.0／0.1.1 的扩大字段输出和“已完全迁移”描述不再作为当前契约；原 AskSQL 工程保持不动。

最终验证：0.1.2 隔离 wheel 环境 31 个用例全部通过（无跳过），包含真实 MySQL 8.0.39 的 7 个集成用例。原始导出函数、lookup helper 和 5 个纯辅助函数的 AST 均与源程序一致。临时 MySQL 已关闭。
