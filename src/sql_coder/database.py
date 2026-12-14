from contextlib import contextmanager, closing
import json
import sqlite3
import time
import sqlglot
from sqlglot import exp
from .errors import ContractError, DatabaseError
from .serialization import json_default
from .sqlite_utils import sqlite_connect


def readonly_query(sql, dialect):
    statements = sqlglot.parse(sql, read="postgres" if dialect == "postgresql" else dialect)
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise ContractError("Only one read-only query can be executed")
    if any(isinstance(node, (exp.DML, exp.DDL, exp.Command, exp.Into, exp.Lock)) for node in statements[0].walk()):
        raise ContractError("Debug query contains a write or locking operation")


class DatabaseAdapter:
    def __init__(self, config, token=None, database=None):
        self.config, self.token = config, token
        self.values = config.database(database)
        self.dialect = self.values["dialect"]
        if (self.dialect, self.values.get("driver")) not in (("sqlite", "sqlite3"), ("postgresql", "psycopg2"), ("mysql", "pymysql")):
            raise ContractError("Supported adapters: sqlite/sqlite3, postgresql/psycopg2, mysql/pymysql")
        missing = [key for key in (("path",) if self.dialect=="sqlite" else ("host","database","username"))
                   if key not in self.values]
        if missing:
            raise ContractError("Missing database configuration fields",
                                database=self.values["source_id"], fields=missing)
        if self.dialect=="postgresql":
            import psycopg2
            self.error_types=(psycopg2.Error,)
        elif self.dialect=="mysql":
            import pymysql
            self.error_types=(pymysql.Error,)
        else:
            self.error_types=(sqlite3.DatabaseError,)

    def mysql_connect(self, timeout=None):
        """Shared PyMySQL connection for runtime queries and SQLAlchemy reflection."""
        import pymysql
        timeout = timeout if timeout is not None else self.values.get("statement_timeout_seconds",30)
        duration_ms = int(timeout*1000)
        options = {key:self.values[key] for key in ("ssl_verify_cert","ssl_verify_identity") if key in self.values}
        for key in ("ssl_ca","ssl_cert","ssl_key"):
            if key in self.values:
                options[key] = str(self.config.path(self.values[key]))
        connection = pymysql.connect(host=self.values["host"],port=self.values.get("port",3306),
            database=self.values["database"],user=self.values["username"],
            password=self.config.secrets(self.values,"password"),charset=self.values.get("charset","utf8mb4"),
            connect_timeout=self.values.get("connect_timeout_seconds",10),read_timeout=timeout,write_timeout=timeout,
            init_command="SET SESSION TRANSACTION READ ONLY",**options)
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET SESSION MAX_EXECUTION_TIME = %s",(duration_ms,))
            return connection
        except pymysql.Error:
            connection.close()
            raise

    @contextmanager
    def connection(self, timeout=None):
        timeout = timeout or self.values.get("statement_timeout_seconds", 30)
        if self.dialect == "sqlite":
            path = self.config.path(self.values["path"])
            connection = sqlite_connect(path.as_uri() + "?mode=ro", uri=True,
                                        timeout=self.values.get("connect_timeout_seconds", 10))
            connection.execute("PRAGMA query_only=ON")
            deadline = time.monotonic() + timeout
            connection.set_progress_handler(lambda: int(time.monotonic() >= deadline or
                                                        bool(self.token and self.token.is_cancelled())), 1000)
            cancel = connection.interrupt
        elif self.dialect == "mysql":
            connection = self.mysql_connect(timeout)
            thread_id = connection.thread_id()
            def cancel():
                with closing(self.mysql_connect(timeout)) as controller:
                    with controller.cursor() as cursor:
                        cursor.execute(f"KILL QUERY {int(thread_id)}")
        else:
            import psycopg2
            connection = psycopg2.connect(host=self.values["host"], port=self.values.get("port", 5432),
                dbname=self.values["database"], user=self.values["username"],
                password=self.config.secrets(self.values, "password"),
                connect_timeout=self.values.get("connect_timeout_seconds", 10),
                options=f"-c statement_timeout={int(timeout*1000)} -c default_transaction_read_only=on")
            connection.set_session(readonly=True)
            cancel = connection.cancel
        if self.token:
            self.token.register(cancel)
        try:
            yield connection
        finally:
            if self.token:
                self.token.unregister(cancel)
            if self.dialect != "mysql" or connection.open:
                connection.close()

    def query(self, sql, params=None, *, row_limit=None, timeout=None):
        # PyMySQL placeholders are not MySQL SQL syntax. For parameterized
        # queries validate the driver's escaped statement before executing it.
        if self.dialect != "mysql" or params is None:
            readonly_query(sql, self.dialect)
        limits = self.config.data.get("data_access", {})
        limit = row_limit if row_limit is not None else limits.get("max_rows", 100)
        if type(limit) is not int or limit <= 0:
            raise ContractError("row_limit must be a positive integer")
        byte_limit = limits.get("max_result_bytes", 1048576)
        started = time.monotonic()
        try:
            with self.connection(timeout) as connection:
                if self.dialect == "mysql":
                    import pymysql
                    cursor = connection.cursor(pymysql.cursors.SSCursor)
                else:
                    cursor = connection.cursor() if self.dialect == "sqlite" else connection.cursor(name="coder_read")
                try:
                    if self.dialect == "mysql" and params is not None:
                        bound = cursor.mogrify(sql,params)
                        readonly_query(bound,self.dialect)
                        cursor.execute(bound)
                    else:
                        cursor.execute(sql) if params is None else cursor.execute(sql,params)
                    if self.dialect == "postgresql" and cursor.description is None:
                        cursor.fetchmany(0)
                    columns = [column[0] for column in cursor.description]
                    rows, used, truncated = [], 2, False
                    for _ in range(limit + 1):
                        if self.token:
                            self.token.check()
                        row = cursor.fetchone()
                        if row is None:
                            break
                        shaped = dict(zip(columns, row))
                        size = len(json.dumps(shaped, ensure_ascii=False, default=json_default).encode("utf-8"))
                        if len(rows) == limit or used + size > byte_limit:
                            truncated = True
                            break
                        rows.append(shaped)
                        used += size + 1
                    return {"columns": columns, "rows": rows, "returned": len(rows), "truncated": truncated,
                            "elapsed_ms": round((time.monotonic()-started)*1000)}
                finally:
                    if self.dialect == "mysql":
                        # SSCursor.close otherwise drains every remaining row. This
                        # connection is single-use: discard its result and socket.
                        # Driver-specific flag is covered by live truncation tests.
                        if cursor._result is not None:
                            cursor._result.unbuffered_active = False
                            cursor._result.connection = None
                        if connection.open:
                            connection.close()
                    cursor.close()
        except self.error_types as error:
            if self.token:
                self.token.check()
            raise DatabaseError(str(error), sql=sql) from error

    def quote_identifier(self, value):
        quote = '`' if self.dialect == 'mysql' else '"'
        return quote + value.replace(quote,quote*2) + quote

    def sample(self, table, limit):
        if not self.config.data.get("data_access", {}).get("sampling_enabled", False):
            raise ContractError("Database sampling is disabled")
        quoted = ".".join(self.quote_identifier(part) for part in table.split("."))
        return {"table": table, **self.query(f"SELECT * FROM {quoted}", row_limit=limit)}
