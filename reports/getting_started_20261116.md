> 2026-11-18 当前源码为 0.2.0，记忆契约与验证见 [实现记录](memory_module_implementation_20261118.md)。本轮未生成新版 wheel，旧安装包不包含本轮改动。
>
> 2026-11-17 历史修订：0.1.2 按源程序等价迁移，覆盖下文旧版本扩展输出和采样默认说明，见 [等价契约](yaml_source_equivalence_20261117.md)。

# 独立 SQL Coder：开发与使用

首次部署请先阅读 [CLI 安装说明](README_CLI安装说明_20261117.md)，包含 Windows／Linux、wheel 安装和首次验证。

项目目录：`C:/Users/dell/PycharmProjects/sql-coder-cli`。原 AskSQL 工程保持不动。当前是第一版可运行迁移，实际验证范围和未完成项见 `implementation_status_20261116.md`。

scan 已接通从读表、read_with_samples、generate_knowledge、内存 DD 到 convert_dd_to_yaml 的唯一自动链路，输出原生 tables YAML。完整迁移参数和限制见 [迁移说明](semantic_extraction_migration_20261116.md)。

## 安装

Python 3.11 以上。在此项目目录执行：

```powershell
uv venv .venv
uv pip install --python .venv/Scripts/python.exe -e .
.venv/Scripts/coder.exe --help
```

Linux 对应使用 `.venv/bin/python`、`.venv/bin/coder`。PostgreSQL 安装 `-e '.[postgresql]'`，需要用户自行提供有正式只读权限的数据库角色。SQLite 使用只读 URI 和 query_only；不会创建业务库。

复制 `examples/runtime.sqlite.example.yaml` 、`examples/runtime.mysql.example.yaml` 或 `examples/runtime.postgresql.example.yaml`，填写自己的数据库和模型配置。密钥从配置指定的环境变量或私有文件读取；没有我方账号、AskSQL API 或托管模型依赖。私有配置可放在用户目录，避免提交密钥。

配置文件中的相对路径以配置文件目录为准；CLI 文件参数以当前目录为准；JSON 请求里的相对路径以 workspace 为准。内存 SDK 对象的路径基准由 `RuntimeConfig(..., base=...)` 指定。

## 扫描、生成与调试

以下 `runtime.private.yaml`、`semantic.yaml` 和 SQL 文件由用户按实际位置准备，示例不会替用户启动 LLM 或创建生产数据。

```powershell
coder scan --config runtime.private.yaml --output semantic.yaml
coder run "统计本月销售额" --config runtime.private.yaml --semantic semantic.yaml --format jsonl
coder resume --config runtime.private.yaml --request examples/resume.request.json --format jsonl
coder debug --config runtime.private.yaml --sql-file sales.sql --list-segments
coder debug --config runtime.private.yaml --sql-file sales.sql --cte regional_total --preview
coder debug --config runtime.private.yaml --sql-file sales.sql --cte regional_total
```

scan 未配置时默认不采样、不调用模型；`--sample-rows N` 和 `--enrich` 分别显式启用采样与模型建议。模型建议存入 suggestions，不能改写结构事实或冒充用户确认。读取数据不会自动授权业务写入；SQL／SP 可以作为代码产出，debug 只执行只读查询。

需要终端交互时运行 `coder chat --config ... --semantic ...`，`:quit` 或 EOF 退出；计划确认使用明确的 `:approve`。后台使用 run/resume，pending 返回 checkpoint，不等待 input。

## 首版命令

14 个入口：scan、chat、run、resume、status、cancel、debug、history、restore、import、export、recover、memory show、memory forget。init/config check 未实现，属于设计中的可选项；延期维护命令没有空壳入口。

```powershell
coder status --workspace ./work --session session_id
coder status --workspace ./work --run run_id --events --after-sequence 0 --limit 100
coder history --workspace ./work --session session_id
coder restore --workspace ./work --session session_id --kind sql --version 1
coder import --workspace ./work --session session_id --kind sql --input revised.sql
coder export --workspace ./work --record record_id --output delivered.sql
coder export --workspace ./work --artifact rule_id --output confirmed_rule.md
coder memory show --workspace ./work
coder memory show --workspace ./work --id net_sales --history
coder recover --workspace ./work --run run_id
coder recover --workspace ./work --memory-index
```

status/history/import/export/restore、记忆读取和已缓存提炼结果的 recover 可以只给 workspace。若 recover 需要重新调用模型完成提炼，必须提供原运行配置（--config）；不会重新执行 SQL。memory forget 当前清理范围有明确限制，见实现状态；回执 partial 时退出 5，不能视为完整清除。

## Python SDK

```python
from sql_coder import RuntimeConfig, CoderApplication

config = RuntimeConfig.load("runtime.private.yaml")
app = CoderApplication(config, event_sink=lambda event: print(event))
result = app.run({
    "request_id": "job-001",
    "instruction": "统计本月销售额",
    "semantic_file": "/absolute/path/semantic.yaml",
})
```

异步宿主可以 `await app.arun(request)`。SDK 与 CLI 共用状态、版本、事件、数据库适配和核心；宿主事件回调可同步或异步。接受真实外部用户确认的持久证据接口是 `app.memory.decision(run_id, submission_id, raw, checkpoint)`，业务翻新由同一 MemoryCoordinator 组织；该接口是可信宿主接口，不能把模型推测标记为用户确认。

## 中断和恢复

session 是持续上下文，operation 是一次业务动作，run 是一次实际尝试。正常确认恢复沿用 operation；每次执行有新 run。request_id/submission_id 是明确提交身份，相同身份重投读取既有回执，不根据文本或 hash 去重。

recover 只补齐已提交的受管文件、索引和中断记录，不调用模型或重跑 SQL。恢复文件后如需继续已停止的业务动作，使用 resume 请求：

```json
{
  "submission_id": "continue-001",
  "session_id": "session_id",
  "operation_id": "operation_id",
  "action": "continue"
}
```

退出码：0 完成；1 未预料异常／既有失败回执；2 输入、配置或引用冲突；3 pending 或原提交仍在运行（以 status 区分）；4 模型／数据库适配错误；5 文件写出失败或明确 partial；130 用户取消。日志和 traceback 在 stderr，机器结果在 stdout。cancel 的 requested 回执仅表示请求已提交。

## 验证

```powershell
.venv/Scripts/python.exe -X utf8 reports/test_standalone_integration_20261116.py
```

测试、上游复制快照、迁移说明和验证输出都在 reports/。原规划文档是设计基线，不能据其“本期应实现”文字推断该能力已经通过实测。

## 抽取参数

`scan.reader` 设置 sample_size、样本预览、distinct 探查和表范围；`scan.generator` 设置语言和模型主题信息；`scan.knowledge` 覆盖原 12 组算法配置。完整配置可复制 `examples/runtime.scan.full.example.yaml`，通常只写要修改的项。原算法未读取的项在迁移说明中单列，保留它们不等于已启用。

```yaml
scan:
  reader:
    sample_size: 2000
  generator:
    language: chinese
    model_name: sales
    model_ai_name: 销售分析
  knowledge:
    ENUM_CONFIG:
      max_distinct_values: 30
    DATETIME_CONFIG:
      preferred_keywords: [paid, settled]
```

`--sample-rows` 优先于配置；`--sample-rows 0` 可关闭配置采样。默认无需 LLM 即可扫描结构与注释语义，`--enrich` 才调用用户模型增加候选。

完整验证：`.venv/Scripts/python.exe -X utf8 -m unittest discover -s reports -p 'test_*_20261116.py' -v`。

MySQL 业务库已在 0.1.1 接入：安装 `.[mysql]`，配置 `dialect: mysql`／`driver: pymysql`。默认扫描 database 指定的库；连接、语义扫描、取样、CTE 调试和取消范围见 [MySQL 接入记录](mysql_support_20261117.md)。本地 memory 继续使用 SQLite。
