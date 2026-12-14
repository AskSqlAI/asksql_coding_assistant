"""DatabaseReader migration: original metadata/sample contract, injected local connection.

Sampling decisions and preview defaults follow the source reader. Network and
driver failures propagate. Query transport is shared with the standalone runtime.
"""
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool
from ..database import DatabaseAdapter
from ..errors import ContractError
from ..sqlite_utils import sqlite_connect


class DatabaseReader:
    def __init__(self, config, sample_size=2000, *, database=None, schemas=None, tables=None,
                 max_sample_values=100, varchar_distinct_count=10,
                 varchar_distinct_ratio=0.1, max_distinct_values=50):
        self.config = config
        self.sample_size = sample_size
        self.db = config.database(database)
        self.source_id = self.db["source_id"]
        self.db_type = self.db["dialect"]
        self.db_name = self.db.get("database", self.source_id)
        self.schemas, self.table_filter = schemas, tables
        self.max_sample_values = max_sample_values
        self.varchar_distinct_count = varchar_distinct_count
        self.varchar_distinct_ratio = varchar_distinct_ratio
        self.max_distinct_values = max_distinct_values
        if type(sample_size) is not int or sample_size < 0:
            raise ContractError("sample_size must be a nonnegative integer")
        if type(max_sample_values) is not int or max_sample_values <= 0:
            raise ContractError("max_sample_values must be a positive integer")
        self.adapter = DatabaseAdapter(config, database=self.source_id)
        self.engine = self._engine()
        self.inspector = inspect(self.engine)
        self.catalog = {}

    def _engine(self):
        db = self.db
        if self.db_type == "sqlite":
            path = self.config.path(db["path"])
            return create_engine("sqlite+pysqlite://", poolclass=NullPool,
                creator=lambda: sqlite_connect(path.as_uri()+"?mode=ro", uri=True))
        if self.db_type == "mysql":
            return create_engine("mysql+pymysql://",poolclass=NullPool,creator=self.adapter.mysql_connect)
        url = URL.create("postgresql+psycopg2", username=db["username"],
            password=self.config.secrets(db, "password"), host=db["host"],
            port=db.get("port",5432), database=db["database"])
        return create_engine(url, poolclass=NullPool, connect_args={
            "options":f"-c default_transaction_read_only=on -c statement_timeout={int(db.get('statement_timeout_seconds',30)*1000)}",
            "connect_timeout":db.get("connect_timeout_seconds",10)})

    def close(self):
        self.engine.dispose()

    def read(self, table_name_only=True):
        schemas = self.schemas or self.db.get("schemas") or (
            ["main"] if self.db_type == "sqlite" else
            [self.db["database"]] if self.db_type == "mysql" else ["public"])
        available = self.inspector.get_schema_names()
        selected, matched = [], set()
        for schema in schemas:
            if schema not in available:
                raise ContractError("Unknown schema", schema=schema)
            views = self.inspector.get_view_names(schema=schema)
            names = [(name,"table") for name in self.inspector.get_table_names(schema=schema)]
            names += [(name,"view") for name in views]
            for name, kind in names:
                source = f"{schema}.{name}"
                if self.table_filter and source not in self.table_filter and name not in self.table_filter:
                    continue
                self.catalog[source] = {"schema":schema,"name":name,"kind":kind}
                selected.append(source)
                matched.update((source,name))
        if self.table_filter and set(self.table_filter)-matched:
            raise ContractError("Requested tables were not found", tables=sorted(set(self.table_filter)-matched))
        if not table_name_only:
            return self.read_with_samples(selected)
        return {"success":True,"source_type":"database","source_id":self.source_id,"database_type":self.db_type,
                "db_name":self.db_name,"table_names":selected}

    def quoted(self, source, column=None):
        ref = self.catalog[source]
        quote = self.adapter.quote_identifier
        parts = [ref["schema"],ref["name"]]
        if column is not None:
            parts.append(column)
        return ".".join(quote(part) for part in parts)

    def read_with_samples(self, table_list=None, progress=None):
        if not self.catalog:
            discovered = self.read()["table_names"]
        else:
            discovered = list(self.catalog)
        selected = discovered if table_list is None else table_list
        tables, foreign_keys = {}, {}
        for index, source in enumerate(selected, 1):
            if progress is not None:
                progress(index, len(selected))
            if source not in self.catalog:
                raise ContractError("Table is outside this scan", table=source)
            ref = self.catalog[source]
            name, schema = ref["name"], ref["schema"]
            columns = self.inspector.get_columns(name,schema=schema)
            pk = self.inspector.get_pk_constraint(name,schema=schema).get("constrained_columns",[])
            indexes = self.inspector.get_indexes(name,schema=schema)
            unique = self.inspector.get_unique_constraints(name,schema=schema)
            fks = self.inspector.get_foreign_keys(name,schema=schema)
            fk_columns = {column for fk in fks for column in fk["constrained_columns"]}
            indexed = {column for index in indexes for column in index.get("column_names",[]) if column}
            unique_columns = {u["column_names"][0] for u in unique if len(u.get("column_names",[]))==1}
            info = [{"name":c["name"],"type":str(c["type"]),"nullable":c.get("nullable",True),
                "default":c.get("default"),"primary_key":c.get("primary_key",False),"foreign_key":c["name"] in fk_columns,
                "unique_key":c["name"] in unique_columns,"indexed":c["name"] in indexed,
                "comment":c.get("comment") or ""} for c in columns]
            samples = self._sample_table_data(source,info) if self.sample_size > 0 else None
            if samples is not None:
                for column in info:
                    column.update(samples[column["name"]])
            comment = self.inspector.get_table_comment(name,schema=schema).get("text") if self.db_type in ("postgresql","mysql") else ""
            tables[source] = {"columns":info,"column_count":len(info),"comment":comment or "",
                "row_count":samples["_row_count"] if samples is not None else None,
                "row_count_scope":"sample" if samples is not None else "not_sampled", "kind":ref["kind"],
                "primary_key":pk,"indexes":indexes,"unique_constraints":unique}
            quote = self.adapter.quote_identifier
            for index,fk in enumerate(fks):
                target_schema = fk.get("referred_schema") or schema
                target = f"{target_schema}.{fk['referred_table']}"
                on = " AND ".join(self.quoted(source,left)+" = "+".".join(quote(v) for v in (target_schema,fk["referred_table"],right))
                                  for left,right in zip(fk["constrained_columns"],fk["referred_columns"]))
                key = f"{source}::{fk.get('name') or index}"
                foreign_keys[key] = {"name":fk.get("name"),"from_table":source,"to_table":target,
                    "from_columns":fk["constrained_columns"],"to_columns":fk["referred_columns"],
                    "on_expression":on,"join_operator":"join","cardinality":"many_to_one",
                    "source":"database_fk","external_dependency":target not in selected}
        return {"success":True,"source_type":"database","source_id":self.source_id,"database_type":self.db_type,
                "db_name":self.db_name,"table_count":len(tables),"tables":tables,
                "table_names":list(tables),"foreign_keys":foreign_keys}

    def _sample_table_data(self, table_name, columns_info):
        random = "RAND()" if self.db_type == "mysql" else "RANDOM()"
        output = {"_row_count":0}
        with self.engine.connect() as connection:
            result = connection.execute(text(f"SELECT * FROM {self.quoted(table_name)} ORDER BY {random} LIMIT {self.sample_size}"))
            rows = result.fetchall()
            output['_row_count'] = len(rows)
            columns = {name:index for index,name in enumerate(result.keys())}
            for column in columns_info:
                name = column['name']
                if name not in columns:
                    continue
                values = [row[columns[name]] for row in rows if row[columns[name]] is not None]
                unique = list(set(values))
                if 'char' in column['type'].lower() and (len(unique)<self.varchar_distinct_count or len(unique)<self.sample_size*self.varchar_distinct_ratio):
                    result = connection.execute(text(f"SELECT DISTINCT {self.adapter.quote_identifier(name)} FROM {self.quoted(table_name)}"))
                    unique = [row[0] for row in result.fetchall()]
                    output[name] = {'sample_values':unique,'unique_count':len(unique) if unique else 0,'total_count':len(unique)}
                else:
                    output[name] = {'sample_values':unique[:self.max_sample_values],
                        'unique_count':len(unique) if unique else 0,'total_count':len(values)}
        return output


class DataSourceReader:
    @staticmethod
    def read(config, *, sample_size=2000, table_name_only=True, **kwargs):
        reader = DatabaseReader(config,sample_size,**kwargs)
        try:
            return reader.read(table_name_only)
        finally:
            reader.close()

    @staticmethod
    def read_with_samples(config, sample_size=2000, table_list=None, **kwargs):
        reader = DatabaseReader(config,sample_size,**kwargs)
        try:
            return reader.read_with_samples(table_list)
        finally:
            reader.close()
