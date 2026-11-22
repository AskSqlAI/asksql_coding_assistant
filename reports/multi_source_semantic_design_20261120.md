# 多 semantic file 的最小改造（2026-11-20）

会话只吃一份 semantic file，一库一文件，对话层不存在串。本轮三件事：**文件自带 source_id、debug 按它选库（不猜）、记忆按库分目录隔离**。不做历史迁移，不做 workspace sqlite 迁移。

## 1. 边界

- 会话仍只绑一份 semantic、一个库；引擎、prompt、版本模型、会话生命周期不动。
- 库的唯一标识是 `source_id`，写进 semantic 文件，不再靠配置里的路径映射或启发式判断来认库。
- 记忆的物理路径按库分目录，scope 只做逻辑隔离的备份手段。
- 旧数据不迁：没有 `source_id` 的旧 semantic 文件、旧记忆目录都不读，重新 `scan` 即可。

## 2. 配置：只有连接信息

```yaml
version: 1
databases:
  sales-mysql:
    dialect: mysql
    driver: pymysql
    host: 116.63.9.146
    port: 13306
    database: shopping_us
    username: root
    password: <password>
  ops-sqlite:
    dialect: sqlite
    driver: sqlite3
    path: data/ops.sqlite

llm: ...
runtime: {workspace: content/}
memory: {enabled: true, project_id: demo, actor_id: local-user, timezone: Asia/Shanghai}
```

- 键就是 `source_id`，不再写 `semantic` 路径——对应关系由文件里的 `source_id` 反指，一处声明。
- 旧单段 `database:` 仍可用，内部归一成一条；四个 `reports/test_*.py` 不用改。
- 凭据 `password` / `password_env` / `password_file` 改为按库求值（`secret` 拆出对 dict 求值的 `secrets`）。

## 3. semantic 文件自带 source_id

`render_knowledge` 在 `semantic_model` 里写 `source_id`（`dd_export.py` 现在把它置空丢弃）。之后：

| 场景 | 取库方式 |
| --- | --- |
| `run` / `chat` 开窗 | 读 `--semantic` 文件的 `semantic_model.source_id` → 到 `databases` 找同名连接；找不到报错，不退回默认库 |
| `import --kind semantic` | 文件 `source_id` 必须等于当前会话的库，否则报错（现在因为注入 source_id，这个校验实际是空转，要修） |
| `scan --database X` | 把 X 写进产出的 YAML；`--output` 仍必填 |

`SemanticCatalog` 去掉了"缺字段就注入"的兜底：文件没 `source_id` 直接报错「重新 scan」。仓库根目录那份 `semantic.yaml` 缺该字段，重扫一份或手工补一行即可（不做兼容）。

代价：与上游 YAML 的字节等价契约要改一处——`reports/yaml_source_equivalence_20261117.md` 那句"不附加 source_id"，以及 `reports/test_yaml_equivalence_20261117.py` 里 `set(model)` 的期望集合。转换函数本身的等价性测试不受影响（source_id 在 `render_knowledge` 组装时加）。

## 4. debug：按文件的 source_id 选库，不解析 SQL

| 调用 | 库从哪来 |
| --- | --- |
| `debug --session S` | S 的 `binding.source_id`（开窗时已固化），照旧 |
| `debug --sql-file F --semantic G` | G 的 `semantic_model.source_id` |
| `debug --sql-file F`（缺 `--semantic`） | 报错：需要语义文件才能确定库 |
| `debug --session S --semantic G`（G 不是 S 的库） | 报错 |

- 取消上一版"按 SQL 表名匹配 semantic"的识别，也取消 `--database` 参数：debug 不接受用户直接指定库。
- `--preview` 的只读校验用选中的库的 dialect（现在 `runtime.debug` 写死 `section("database")["dialect"]`）。
- file 模式新建的临时会话，`binding` 用选中的库，不是全配置唯一那段。

## 5. 记忆：库 / 文件名 / 时间 / 结果

```
memory/
  sales-mysql/                     # 库（source_id）
    memory.md                      # 该库记忆汇总，与文件名目录同级
    order-report/                  # 文件名（窗口名，一次任务 = 一个窗口 = 一份 semantic）
      2026-11-20/                  # 时间（记录日，与事件时间同源）
        daily.md                   # 结果：当天的事件台账（原 daily/ 迁入这里）
        memory_<run>_<seq>_0.md    # 结果：一轮写入的一条记录，frontmatter 保留 id/scope/revision
        artifact_<run>_<seq>_1.md
  ops-sqlite/
    memory.md
    daily-check/
      2026-11-20/
        daily.md
        memory_<run>_<seq>_0.md
```

- `memory.md`：该库当前有效口径的汇总（logical_id、定义、有效期、最近修订时间、来源窗口）。由记录重建，不手工编辑，也没有 frontmatter。开窗时先落一份（空库也有一条占位），让目录从第一次会话就存在。
- 变量口径：库 = `source_id`；文件名 = 窗口名（`window.name`，系统里唯一稳定的任务级标识）；时间 = `YYYY-MM-DD`（与 `event.time` 同源）；结果 = 该时间下的产物，事件台账叫 `daily.md`，口径记录一条一个文件（`forget` 才能只删一条）。
- 改动点：
  - `memory.apply`：路径从 `{memory/entries|artifacts/rules}/{key}.md` 改成 `memory/{source_id}/{window}/{date}/{key}.md`；
  - `memory.daily`：从 `daily/<window>/<yyyy>/<mm>/<date>.md` 改成 `memory/{source_id}/{window}/{date}/daily.md`，并把窗口 id 换成窗口名（目录层级与口径记录一致）；
  - 新增 `memory.summary(source_id)` 重建 `memory.md`，开窗、`apply` 完成后、`forget` 后、`reindex` 结束后各调一次；
  - `reindex`：不再扫 `memory/entries`、`memory/support`、`artifacts/rules` 三个固定目录，改成 `memory/**/*.md` 递归；只认带 frontmatter 和 `id` 的文件，跳过 `memory.md`；
  - `forget`：仍按记录 `path` 删除，删完重建受影响库的 `memory.md`。
- scope 仍按库隔离：`begin` 写 `session["scope"]`，`prepare` / `apply` / `index` / `records` / `visible` / `turn_index` 都用 turn 的 scope；目录与 scope 指向同一个库，互为校验。`memory show` 默认跨库全量，`--database` 收敛。

## 6. 改动清单

| 文件 | 改动 |
| --- | --- |
| `src/sql_coder/config.py` | `databases` 归一（含旧 `database:`）、`database(name)`、`binding(name=None)`、`scope(name=None)`、`secrets(spec,name)` |
| `src/sql_coder/semantic.py` | 去掉 source_id 注入，改为读取并暴露 `source_id`；缺失即报错 |
| `src/sql_coder/extraction/dd_export.py` | `render_knowledge` 在 `semantic_model` 写入 `source_id` |
| `src/sql_coder/database.py` | `DatabaseAdapter(config, token=None, database=None)`，连接段与密码按库取 |
| `src/sql_coder/extraction/data_source.py` | `DatabaseReader(..., database=None)`，7 处 `section("database")` 换成本库 |
| `src/sql_coder/scanner.py` | `scan(config, *, database=None, ...)` 透传 |
| `src/sql_coder/cli.py` | `scan --database`；`debug` 加 `--semantic`、不加 `--database`；`memory show --database` 过滤 |
| `src/sql_coder/runtime.py` | identity 存 `databases` 映射；`offline` 按映射重建；`new_session` 从文件取 source_id 选库；`check_binding` 按会话的库比对；`arun`/`debug` 的适配器带该库 |
| `src/sql_coder/memory.py` | 路径改造 + `summary()` + `reindex` 递归 + scope 取会话值 |

## 7. 明确不改

- `run` / `chat` 不加参数，仍 `--window` + `--semantic`；debug 不提供直接指定库的入口。
- 不做表名/方言猜测，不做跨库路由，不改引擎的单方言单 schema 假设。
- 不迁旧记忆目录、不迁旧 workspace 的 session（缺 source_id 的 semantic 会直接报错）。

## 8. 验收

1. `scan --database sales-mysql --output semantics/sales.yaml`，产出里带 `source_id: sales-mysql`；`scan --database ops-sqlite ...` 同理。
2. 两个窗口分别用两份文件开，`debug --session` 各命中对应库；`debug --sql-file` 带 `--semantic` 命中，不带报错。
3. 把 A 的文件传给 B 的会话 `--semantic`（或 `import`）→ 报错 source_id 不符。
4. A 窗口写定义后看 `memory/sales-mysql/order-report/<date>/` 有记录文件、`memory/sales-mysql/memory.md` 有该口径；B 库目录下没有。
5. B 库那轮的 prepare 不带 A 的口径；`memory show` 跨库全量，`--database` 只出本库。
6. 旧单库配置仍可跑；`reports/test_*.py` 全绿（仅 `test_yaml_equivalence` 的期望集合按新字段更新一处）。

## 9. 落地记录（2026-11-20）

已按本文实现，改动文件：

| 文件 | 改动 |
| --- | --- |
| `src/sql_coder/config.py` | 改：新增 `databases` 归一（`databases:` 与旧 `database:` 两种写法）、`database(name=None)`、`secrets(spec,name)`；`binding` / `scope` 改为按库取名 |
| `src/sql_coder/semantic.py` | 改：去掉"缺 source_id 自动注入"，改为读取文件声明的 `source_id`，缺失即报错；暴露 `catalog.source_id` |
| `src/sql_coder/extraction/dd_export.py` | 改：`render_knowledge` 在转换结果上补 `semantic_model.source_id`，转换函数本身未动 |
| `src/sql_coder/database.py` | 改：`DatabaseAdapter(config, token, database=None)`，连接段与密码按库取 |
| `src/sql_coder/extraction/data_source.py` | 改：`DatabaseReader(..., database=None)`，库信息统一走 `self.db` |
| `src/sql_coder/scanner.py` | 改：`scan(..., database=None)` 透传 |
| `src/sql_coder/cli.py` | 改：`scan --database`、`debug --semantic`、`memory show --database` |
| `src/sql_coder/runtime.py` | 改：identity 存 `databases` 映射、`offline` 按映射重建、`new_session` 按文件 source_id 选库、`check_binding` 按会话的库比对、`arun`/`debug` 的适配器带库；file 模式 debug 缺 `--semantic` 直接报错 |
| `src/sql_coder/memory.py` | 改：scope 取会话值；口径记录落到 `memory/<库>/<窗口名>/<日期>/<key>.md`；事件台账 `daily.md` 同目录；新增 `summary()` 生成 `memory/<库>/memory.md`（开窗即落）；`reindex` 改递归扫描并跳过汇总文件；`show` 支持 `--database` |
| `semantic.yaml` | 改：补 `semantic_model.source_id: sales-mysql`（旧文件缺该字段会被拒绝） |
| `reports/test_semantic_extraction_20261116.py` | 改：source_id 断言从"注入"改为"文件自带 + 冲突报错" |
| `reports/test_yaml_equivalence_20261117.py` | 改：投影期望集合补 `source_id` |
| `reports/test_standalone_integration_20261116.py` | 改：debug 文件调用补 `--semantic` |
| `reports/test_memory_module_20261118.py` | 改：`config.scope()` 调用、reindex 桩补 `databases`、文件失败注入改为按 `_1.md` 匹配 |

验证：四个 `reports/test_*.py` 全绿（13 + 11 + 9 + 4 项，MySQL 集成未跑）；另用两个 sqlite 库端到端跑通 scan/debug/记忆隔离（记录落在各自库目录、`memory.md` 内容正确、`show --database` 只出本库、缺语义文件与跨库语义均按预期报错）。

10:56 修订：`daily` 也迁入库目录。之前只把口径记录挪到 `memory/<库>/...`，事件台账仍在 `daily/<window>/...`，实际跑一轮只看到旧的 `daily/` 目录，等于没生效。现在 `memory.daily` 写到 `memory/<库>/<窗口名>/<日期>/daily.md`，并且开窗时就落一份 `memory/<库>/memory.md`，目录从第一次会话即存在。
