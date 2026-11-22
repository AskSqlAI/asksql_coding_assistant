> 2026-11-17 当前修订：0.1.2 按源程序等价迁移，覆盖下文旧版本扩展输出和采样默认说明，见 [当前等价契约](yaml_source_equivalence_20261117.md)。

# SQL Coder CLI：MySQL 接入记录

日期：2026-11-17。独立包版本：0.1.1。原 AskSQL 工程未修改。

## 使用

MySQL 是用户需要查询取数的业务库；memory 状态仍存储在 runtime.workspace 下的本地 SQLite 和 artifact 文件。无需为 SQL Coder 另装 MySQL 服务。

源码安装选装驱动：

```bash
python -m pip install -e ".[mysql]"
```

部署安装：将新的 wheel 文件复制到部署目录后执行：

```bash
python -m pip install './sql_coder_cli-0.1.1-py3-none-any.whl[mysql]'
```

`mysql` 可选依赖为 `PyMySQL[rsa]>=1.1,<2`，包括 MySQL 现代密码认证所需的 RSA 依赖。源码配置样例为 `examples/runtime.mysql.example.yaml`。完整安装方式见 [README](README_CLI安装说明_20261117.md)。

将用户配置的 database 段设置为：

```yaml
database:
  source_id: sales-mysql
  dialect: mysql
  driver: pymysql
  host: 192.168.1.100
  port: 3306
  database: sales
  username: coder_reader
  password_env: CODER_DB_PASSWORD
  charset: utf8mb4
  connect_timeout_seconds: 10
  statement_timeout_seconds: 30
```

在启动 CLI 的环境中设置 CODER_DB_PASSWORD。用户名、地址、库名均替换为自己的值。默认扫描 database 指定的库；可用 schemas 或 scan 的 --schema／--table 明确范围。MySQL 的 schema 在这里就是数据库名，表限定名形如 sales.orders。

```bash
coder scan --config runtime.private.yaml --output semantic.mysql.yaml
coder scan --config runtime.private.yaml --output semantic.mysql.sampled.yaml --sample-rows 2000
coder run "统计销售额" --config runtime.private.yaml --semantic semantic.mysql.yaml
coder debug --config runtime.private.yaml --sql-file orders.sql --cte order_totals
```

## 实现范围

- DatabaseAdapter 新增 mysql/pymysql 分支；直接查询、运行时取样和调试复用同一个连接适配器。秘密值仅从用户配置解析，不存入业务 YAML 或来源绑定。
- SQLAlchemy 元数据反射通过同一连接方法访问业务库，读取表／视图、注释、主外键、索引及类型。扫描仍只走 Reader → generate_knowledge → DD → convert_dd_to_yaml，不增加第二个导出器。
- MySQL 使用反引号引用标识符、RAND() 有界随机取样；正确处理保留字、反引号转义与百分号。类型按 MySQL 方言编译，保留显式 ENUM 的大小写和值。
- CLI／SDK 传递 mysql 方言到 Coder；核心规划逻辑不变。SQL 生成链路以固定模型响应验证，不使用真实 LLM 推断效果替代数据库适配验证。
- PyMySQL 使用流式 SSCursor 读取，复用已有行数和字节数限制。达到上限后丢弃当前单次连接，不为关闭游标而继续拉完整个结果集。此处清理 PyMySQL 的 unbuffered_active 标志，属于驱动适配细节，已有真实截断测试覆盖；未来升级驱动时保留该回归。
- 普通 SQL 不传多余的空参数字典，避免错误解释百分号。带参数的 SQL 在真实连接上通过 mogrify 转义后校验只读，再执行；debug preview 保留原始占位符，不执行绑定查询。MySQL 参数示例为 `WHERE id = %(order_id)s`，对应 JSON `{"order_id":1}`。
- MySQL 会话设置 TRANSACTION READ ONLY 和 MAX_EXECUTION_TIME；同时配置连接／读／写超时。沿用现有 SQL AST 的只读检查，不增加 hash、自动重试或失败后换驱动路径。
- 取消使用独立的同账号控制连接 KILL QUERY，仅取消目标线程；线程 ID 来自驱动，未使用用户自然语言拼接。控制连接出错同样向外暴露，不静默忽略。
- 可配置 ssl_ca、ssl_cert、ssl_key、ssl_verify_cert、ssl_verify_identity；证书路径相对用户配置文件解析。本轮未搭建远程 TLS 环境实测。

## 真实验证

本机已存在 MySQL Server 可执行程序。本轮使用 MySQL 8.0.39 在 `reports/verification_output/mysql_20261117/data` 初始化全新的临时数据目录，绑定 127.0.0.1:33317，不修改或连接已有业务库。测试使用 coder_cli_test 数据库、150 条订单、Decimal 金额、英文 ENUM／中文注释、两条同表对外键、一个视图，以及带百分号字段的保留字表。

业务测试账号只获得该测试库 SELECT、SHOW VIEW 权限，没有 PROCESS 或 CONNECTION_ADMIN。临时实例完成验证后关闭，不作为用户运行时依赖。

新增 7 个真实 MySQL 集成用例：

1. 零采样和有界采样通过同一语义链路，保留表／字段注释、ENUM、视图和两条外键，不泄漏密码。
2. 流式行数／字节限制、保留字与百分号引用、字符串参数转义。
3. DML、锁查询、多语句、OUTFILE 被拒绝；不存在的表直接失败；数据库会话只读开启，账号写入权限被拒绝。
4. SLEEP 查询触发读超时，错误向外抛出，不重试。
5. 使用运行时取消事件实际中断 MySQL 查询，测试账号没有管理其他连接的权限。
6. CLI 子进程扫描、带参数 CTE 预览／执行；两条订单合计为 3.00。
7. MySQL scan 产物交给 Coder 生成和保存 SQL 版本，并实际查询总金额 225.00。

原有 20 个 SQLite／核心回归继续通过；总计 27 个用例，在源码环境及安装了 0.1.1 wheel 的隔离环境均运行。证据：

- `verification_output/integration_mysql_source_20261117.txt`
- `verification_output/integration_mysql_wheel_20261117.txt`
- `verification_output/build_mysql_20261117.txt`
- `verification_output/source_isolation_mysql_20261117.json`
- `dist/sql_coder_cli-0.1.1-py3-none-any.whl`

MySQL 用例为显式启用的集成测试：先准备上述独立测试数据及配置，再设置 CODER_MYSQL_TEST_CONFIG。没有该变量时跳过 MySQL 测试；不要把生产业务库当作测试 fixture。

## 边界

当前支持目标为 MySQL 8.0+，本机实测 8.0.39；CTE 需要 MySQL 8.0。MySQL 5.7、MariaDB、Linux MySQL、云端代理／TLS、多版本矩阵尚未验收，不自动以其他方言或驱动兼容。

MAX_EXECUTION_TIME 受 MySQL 只读 SELECT 的适用范围限制；read_timeout 是网络读取超时，不表示所有形式的服务器查询都必然在同一时刻终止。取消通过 KILL QUERY 实现，后台仍须根据 status 核实任务结果。取样的 RAND() 可能扫描大量业务行，客户端取样条数上限不等于数据库执行成本上限。

现有人工业务口径不会因接入 MySQL 自动出现；知识抽取默认值、未启用的参数与算法限制继续以语义迁移说明为准。未新增 HTTP 服务、插件入口或后台守护进程。

## 参考接口

- [PyMySQL Connection API](https://pymysql.readthedocs.io/en/latest/modules/connections.html)：游标、连接及读写超时配置。
- [MySQL SET TRANSACTION](https://dev.mysql.com/doc/refman/8.0/en/set-transaction.html)：会话只读事务设置。
- [MySQL 服务端系统变量](https://dev.mysql.com/doc/refman/8.0/en/server-system-variables.html)：max_execution_time 的适用范围。

来源核对：原 AskSQL 工作区 git status 为空，本轮未写入原工程。当前 sql_coder_engine.py 与 2026-11-16 历史复制快照存在差异，已记录为 upstream_snapshot_differences，不将历史快照差异当作本轮修改。安装包没有原工程运行时导入或源码快照。临时 MySQL 实例已关闭。
