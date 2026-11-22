> 2026-11-17 当前修订：0.1.2 按源程序等价迁移，覆盖下文旧版本扩展输出和采样默认说明，见 [当前等价契约](yaml_source_equivalence_20261117.md)。

# 数据库读取、语义知识生成与完整参数迁移

日期：2026-11-16。实现目录：`C:/Users/dell/PycharmProjects/sql-coder-cli`。原 AskSQL 工程只读参考，没有修改。本文记录本轮实际迁移；跨平台、真实 PostgreSQL 与真实模型验收仍待完成。

## 1. 迁移范围与唯一执行链

```text
coder scan / scanner.scan
  → DatabaseReader.read                    选择 schema、表与视图
  → DatabaseReader.read_with_samples       字段、注释、主外键、索引；可选样本
  → DatabaseKnowledgeGenerator.generate_knowledge
  → DictionarySnapshot                    本次调用的内存 DD，不落第二份字典库
  → convert_dd_to_yaml                     唯一最终语义组装器
  → semantic_model.tables                  原生 AskSQL 形状
  → YAML 序列化、完整临时文件、发布指定文件
```

`read_with_samples`、`generate_knowledge` 与知识生成器的 25 个原有方法均已迁入独立包；分析算法、类型映射、注释识别、枚举、时间优先级、详情列、筛选评分和公共前后缀处理均来自原代码。没有用 SQLAlchemy 结构输出替代知识生成，也没有调用 `convert_knowledge_to_yaml` 的 datasets 导出器。

`generate_yaml()` 保留为 SDK 兼容方法，内部同样调用 `render_knowledge → convert_dd_to_yaml`；scan 不调用它，不经过中间 YAML。`generate_json()` 仍可用于查看知识对象。`enrich_from_database(reader, sample_size=None)` 改为注入同一个 Reader，复用用户连接和有界采样，不再接收绕开配置层的原始 db_url。

仅提取 `SQLTaskExtra` 中所需纯函数和其括号辅助函数，不导入该模块、Django、全局字典缓存或我方服务。原文件基线位于 `reports/upstream_snapshot/20261116/`，映射见 `source_copy_manifest_20261116.json`。

## 2. 参数层次与默认值

| 配置／接口 | 参数与默认值 | 实际用途 |
| --- | --- | --- |
| Reader SDK 构造 | `config`；`sample_size=2000` | 保留原 Reader 的直接调用采样默认值；连接来自用户 RuntimeConfig |
| Reader 范围 | `schemas=None`、`tables=None`；`read(table_name_only=True)`、`read_with_samples(table_list=None)` | 默认 SQLite main／PostgreSQL public；范围贯穿采样和知识生成 |
| Reader 观测 | `max_sample_values=100`、`varchar_distinct_count=10`、`varchar_distinct_ratio=0.1` | 迁出原采样函数内的预览数量及字符列 distinct 探查条件 |
| Reader distinct 上限 | `max_distinct_values=50` | 探查最多读取上限加一条，用于判断超限；有界观测不能标为完整枚举 |
| Generator 构造 | `data`、`language='chinese'`、`model_name=''`、`model_ai_name=''`、`model_description=''` | 原有五个参数全部保留；scan 未设 model_name 时使用配置中的 source_id |
| Generator 新增注入 | `parameters=None`、`diagnostics=None` | 12 组原配置逐实例覆盖；诊断默认仅存实例，不写安装目录 |
| enrich_from_database | `sample_size=None` → `SAMPLE_CONFIG.default_sample_size=1000` | 保留原补样本的默认解析；临时修改 Reader 大小，成功／失败均恢复原值 |
| scan 默认 | `sample_size=0`、`enrich=false` | 沿用独立 CLI 已确定的不取样默认；仍执行完整知识构建和转换 |

三个原值不能混淆：Reader SDK 的 2000、ENUM_CONFIG 内原有的 2000、补样本方法的 1000 分别保留。scan 的 0 是独立 CLI 的既有默认，不把任何一个原值偷偷替换为另一个。

配置优先级：显式 CLI `--sample-rows`／`--schema`／`--table` > `scan.reader` 对应配置 > scan 默认。显式 `--sample-rows 0` 可关闭配置中已开启的取样。`data_access.sampling_enabled` 控制 Coder 运行时取样；scan 的明确配置或参数单独表达本次扫描授权，两者不互相改写。

## 3. 原配置 12 组完整保留

`defaults.py` 逐字复制原 `asksql_api/data_processor/config.py`；各组配置和方法内的原阈值、关键字列表均保留。每个 Generator 使用深复制，实例之间不共享可变配置。

| 组名 | 迁移内容 | 在当前链路中的状态 |
| --- | --- | --- |
| ENUM_CONFIG | 数量／比例阈值、枚举关键词、人名排除、样本量、长文本与前后缀条件 | 原算法正在读取的键保持生效；下文列出的原有未读键仍不生效 |
| DISPLAY_CONFIG | 长文本类型、varchar 长度、描述／排除关键词、平均长度 | 字段 detail_only 判定 |
| FILTER_CONFIG | 基数阈值、关键词、数值类型 | 原类只保存配置，当前没有实际读取；保留，不接入新的判定分支 |
| DATETIME_CONFIG | 日期类型、日期关键词、优先关键词 | 日期识别、默认日期选择 |
| SAMPLE_CONFIG | 默认 1000、原声明最大 10000 | 默认值用于 enrich_from_database；max_sample_size 原未执行，未增加新硬门禁 |
| CONSTRAINT_CONFIG | 主键、外键、唯一、索引、无索引得分 | 筛选诊断和显式评分方法 |
| FILTER_DATA_TYPE_CONFIG | 类型分、性能系数、隐式数字惩罚、varchar 长度 | 同上 |
| CARDINALITY_CONFIG | 选择性阈值、分数、查询模式、详情惩罚、小样本条件 | 同上 |
| FILTER_KEYWORD_CONFIG | 多级关键词、详情词、同义词、加分与上下限 | 同上；可增加业务同义词条目 |
| NULL_PENALTY_CONFIG | 空值率区间、主键惩罚、可选字段词 | 同上 |
| FILTER_LENGTH_PENALTY_CONFIG | 每百字惩罚、最大惩罚 | max_penalty 参与评分；penalty_per_100_chars 原未读取 |
| FILTER_THRESHOLD | 筛选分界、详情条件 | filter_threshold 参与诊断；detail_conditions 原未读取 |

原有但尚未被算法读取的项：`ENUM_CONFIG.max_unique_values`、`max_unique_ratio`、`max_keyword_unique_values`、`sample_size`；整个 `FILTER_CONFIG`；`SAMPLE_CONFIG.max_sample_size`；`FILTER_LENGTH_PENALTY_CONFIG.penalty_per_100_chars`；`FILTER_THRESHOLD.detail_conditions`。修改这些配置不会突然影响 SQL 或抽取结果，后续启用属于单独的算法调整。

原 `_is_filter_column` 在字段分析中的调用已被注释。独立版继续计算并保存筛选评分，不把该分数自动写成字段分类。配置 `FILTER_THRESHOLD.filter_threshold` 会改变诊断结论，不会因此启用原来关闭的分支。

方法内原有常量也随方法迁移，例如：枚举分支的 500／0.1／0.2、小整数 10／100、前后缀默认 0.6／2、时间评分 30／10／15／5、隐式数字抽查与比例。保留算法中的这些值，不伪称同名但未读的 config 参数已经控制它们，也不为每个内部常量新增 CLI 开关。原签名及数字常量清单见 `verification_output/extraction_parameters_20261116.json`。

## 4. 配置与调用示例

最小配置只加要覆盖的项；其余沿用原默认值：

```yaml
scan:
  reader:
    sample_size: 2000
    max_sample_values: 100
    max_distinct_values: 50
    schemas: [public]
    tables: [public.orders]
  generator:
    language: chinese
    model_name: sales
    model_ai_name: 销售分析
    model_description: 订单及收入
  knowledge:
    ENUM_CONFIG:
      max_distinct_values: 30
    DATETIME_CONFIG:
      preferred_keywords: [paid, settled]
    DISPLAY_CONFIG:
      varchar_threshold: 1000
    FILTER_THRESHOLD:
      filter_threshold: 10
  diagnostics: ../reports/scan_diagnostics
```

全量可复制配置：`examples/runtime.scan.full.example.yaml`，包含完整用户数据库／模型配置和全部 12 组参数。配置文件中的相对路径以文件所在目录为准。列表整项替换；字典按键覆盖；0、false 和空列表不会被当成缺失。没有隐式的原工程配置回退。

```powershell
coder scan --config runtime.private.yaml --output semantic.yaml
coder scan --config runtime.private.yaml --output semantic.yaml --sample-rows 0 --overwrite
coder run "统计销售额" --config runtime.private.yaml --semantic semantic.yaml
```

SDK 使用同一个编排入口：

```python
from sql_coder import RuntimeConfig
from sql_coder.scanner import scan

config = RuntimeConfig.load("runtime.private.yaml")
semantic = scan(config, sample_rows=2000)
```

需要知识对象和诊断时可直接实例化迁移后的 Reader、Generator；这不是第二条 YAML 导出路径。

## 5. 迁移修正及错误处理

保留原算法默认值，同时修复连接边界和跨阶段丢失：

- sample_size=0 时不引用未定义 sample_data；不读取业务行，未知行数仍是未知。
- PostgreSQL public 可被正常选择；只读连接、查询超时和结果字节限制复用独立运行时。当前驱动仍限 SQLite／PostgreSQL，不冒充已迁完原程序提到的所有数据库。
- distinct 探查有读取上限；样本大小独立于 debug max_rows。空值分母使用已观察行数，观测值和推断枚举不标为完整业务值域。
- 无连接串／密码字段进入 Reader 返回值；驱动故障直接抛出，不吞成空表或空样本。
- 枚举缓存按表隔离，同名字段不会串值；显式 ENUM 参数保留大小写，varchar 原始长度进入详情判断；枚举值保留读取顺序。
- 数值枚举不覆盖源注释；零小数位、默认日期角色、详情角色及额外表达式／过滤元信息保留。
- 多角色外键使用真实约束标识或本次元数据序号分别保留，保留原 ON、列对、方向、来源与外部依赖标记。FK 基数 `many_to_one` 是结构推导，未判断唯一外键的 one_to_one 特例。
- 术语／规则／指标及各自范围在知识对象中存在时原样穿透；自动读库无法创造未存储在数据库中的人工定义。不声称已接入 AskSQL 服务器上既有的人工主题字典。
- 筛选诊断默认不落文件，只有显式 diagnostics 才写配置目录。临时导出文件在目标同目录，完整写出后发布；不覆盖时使用硬链接发布，文件系统不支持硬链接即报错，不改走可能覆盖的路径。

读表、采样、知识生成、映射、转换、模型补充或文件发布失败均直接失败；没有自动重试、物理 YAML 降级或默认空成功。文件临时资源和连接仅用 finally 清理。

## 6. 验证与边界

20 个用例：原有 11 个核心／CLI 集成用例，加 9 个语义抽取边界用例。新增验证包含真实 SQLite 的表／视图、零采样、150 行有界采样（debug 限制 2 行）、同表对两条外键、枚举隔离、默认日期配置、零值与列表配置、诊断与字段角色分离、CLI 配置优先级、原生 YAML 加载、兼容文件显式来源绑定、转换失败和导出发布失败。主回归通过自动 scan 输出继续进入 Coder 生成与调试。

`extraction_parameters_20261116.json` 对照原文件 AST 验证 12 组默认值完全一致，并列出 25 个原方法；这是一次迁移证据，不是运行时指纹门禁。真实模型正确率、真实 PostgreSQL、Linux、其他数据库和生产体量扫描均未验收，不能用本机 SQLite 用例代替。

scan 当前只输出最终 JSON／JSONL 结果；阶段进度事件尚未输出。后台查询取消沿用已有运行时，scan 仍为同步 CLI／SDK 调用，没有单独持久扫描任务或自动恢复机制。

### 保留的原算法限制

本轮没有重调枚举与评分算法。原字符串短语检查会在小整数枚举分支之前排除非字符串样本；原长度评分返回负数，而综合分仍按原代码减去该值。这些现有问题已记录，不能把“方法已完整迁移”理解为算法效果已经修正；筛选分仍仅用于诊断。后续修改会改变分类／评分结果，需要作为明确的算法变更处理。
