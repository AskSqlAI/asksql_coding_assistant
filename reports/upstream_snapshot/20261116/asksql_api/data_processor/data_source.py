# -*- coding: utf-8 -*-
"""
数据源读取模块
支持数据库和Excel文件双入口
"""

import json
import os
from abc import ABC, abstractmethod
from typing import Dict, List, Any, Optional
from openpyxl import load_workbook
from sqlalchemy import text

from asksql_tasks.packages import Log


class BaseReader(ABC):
    """数据源读取基类"""
    
    @abstractmethod
    def read(self) -> Dict[str, Any]:
        """读取数据源并返回标准化的JSON结构"""
        pass


class DatabaseReader(BaseReader):
    """数据库数据源读取器"""
    
    def __init__(self, db_url: str, sample_size: int = 2000):
        """
        初始化数据库读取器
        
        Args:
            db_url: 数据库连接URL
            sample_size: 行采样大小（默认2000行）
        """
        self.db_url = db_url
        self.sample_size = sample_size
        self.engine = None
        
        self.db_type = self._detect_db_type()
        self.db_name = self._extract_db_name(db_url)
    
    def read(self, table_name_only:bool = True) -> Dict[str, Any]:
        """从数据库读取表结构信息"""
        from sqlalchemy import create_engine, inspect, text
        
        self.engine = create_engine(self.db_url)
        inspector = inspect(self.engine)
        
        if self.db_type.startswith("mysql"):
            table_name_list = inspector.get_table_names()
            table_names=[self.db_name+"."+table_name for table_name in table_name_list]
            
            #add views
            view_name_list = inspector.get_view_names()
            for view_name in view_name_list:
                table_names.append(self.db_name+"."+view_name)
                
            #print( table_names)
        
        else:  #self.db_type in ['postgresql', 'mssql']:
            
            #if not table_names:
            table_names = []
            schema_names = inspector.get_schema_names()
                
            # System schemas to ignore
            if self.db_type == 'mssql':
                ignore_schemas = ['information_schema', 'sys', 'guest', 'owner']
            elif self.db_type == 'postgresql':
                ignore_schemas = ['information_schema', 'sys', 'public']
            elif self.db_type == 'oracle':
                ignore_schemas = ['audsys', 'ctxsys', 'gsmadmin', 'gsmadmin_internal', 'mdsys', 'sys', 'wmsys']  
            else:  
                ignore_schemas = []
                    
            for s in schema_names:
                if s.lower() not in ignore_schemas:
                    try:
                        tables = inspector.get_table_names(schema=s)
                        if tables:
                            table_names = table_names+[s+"."+table for table in tables]
                        
                        views = inspector.get_view_names(schema=s)
                        if views:
                            for view_name in views:
                                table_names.append(s+"."+view_name)
                    except:
                        continue
            
        if table_name_only: #only return table name quickly
             
            return {
            "success": True,
            "source_type": "database",
            "db_url": self.db_url,
            "db_name": self.db_name,
            "table_names": table_names
            }
    
    def read_with_samples(self, table_list=[]) -> Dict[str, Any]:
        """
        从数据库读取表结构信息和行采样数据
        table_list is a list of table names without database name
        
        列信息：全量获取
        行数据：统一随机排序取前sample_size行
        """
        from sqlalchemy import create_engine, inspect, text
        
        self.engine = create_engine(self.db_url)
        inspector = inspect(self.engine)
        
        table_names = []
        schema = None
        
        table_names=table_list
        tables = {}
        
        for table_name in table_names:
            if "." in table_name:
                normalized_table_name=table_name
                schema=table_name.split(".")[-2]
                table_name=table_name.split(".")[-1]
            else:
                normalized_table_name = f"{self.db_name}.{table_name}"
                schema=self.db_name
            
            columns = inspector.get_columns(table_name, schema=schema)
            
            column_comments = self._get_column_comments(table_name, schema)
            table_comment = self._get_table_comment(table_name, schema)
            
            #print(table_comment)
            
            columns_info = []
            for column in columns:
                if self.db_type=='oracle':
                    column_comment=column_comments.get(column["name"].upper(), "")
                else:
                    column_comment=column_comments.get(column["name"], "")
                    
                column_info = {
                    "name": column["name"],
                    "type": str(column["type"]),
                    "nullable": column.get("nullable", True),
                    "default": str(column.get("default", "")) if column.get("default") else "",
                    "primary_key": column.get("primary_key", False),
                    "comment": column_comment
                }
                columns_info.append(column_info)
            
            #print(columns)
            #exit(0)
            
            if self.sample_size >0:
                sample_data = self._sample_table_data(normalized_table_name, columns_info)
                
                for col_info in columns_info:
                    col_name = col_name = col_info["name"]
                    if col_name in sample_data:
                        col_info["sample_values"] = sample_data[col_name]["sample_values"]
                        col_info["unique_count"] = sample_data[col_name]["unique_count"]
                        col_info["total_count"] = sample_data[col_name]["total_count"]
                
            tables[normalized_table_name] = {
                "columns": columns_info,
                "column_count": len(columns_info),
                "comment": table_comment,
                "row_count": sample_data.get("_row_count", 0)
            }
            
            #print(tables)
            #exit(0)
        
        fk_set=self._get_foreign_keys(list(tables.keys()))
        
        if self.engine:
            self.engine.dispose()
        
        return {
            "success": True,
            "source_type": "database",
            "db_url": self.db_url,
            "db_name": self.db_name,
            "table_count": len(table_names),
            "tables": tables,
            "table_names": list(tables.keys()),
            "foreign_keys": fk_set
        }
    
    def _sample_table_data(self, table_name: str, columns_info: List[Dict]) -> Dict[str, Any]:
        """
        对表进行行数据采样
        
        Returns:
            Dict: {column_name: {"sample_values": [], "unique_count": int, "total_count": int}, ...}
        """
        from sqlalchemy import text
        
        result = {}
        result["_row_count"] = 0
        
        try:
            if self.db_type=="mssql":
                query = f"SELECT TOP {self.sample_size} * FROM {table_name} TABLESAMPLE ({self.sample_size} ROWS) "
            elif self.db_type=="postgresql":
                query = f"SELECT * FROM {table_name} ORDER BY RANDOM() LIMIT {self.sample_size}"
            elif self.db_type=="oracle":
                query = f"SELECT * FROM {table_name} ORDER BY DBMS_RANDOM.VALUE FETCH FIRST {self.sample_size} ROWS ONLY"
            else:
                query = f"SELECT * FROM {table_name} ORDER BY RAND() LIMIT {self.sample_size}"
                 
            
            with self.engine.connect() as conn:
                db_result = conn.execute(text(query))
                rows = db_result.fetchall()
                
                result["_row_count"] = len(rows)
                
                columns = db_result.keys()
                columns_map = {col: idx for idx, col in enumerate(columns)}
                
                for col_info in columns_info:
                    col_name = col_info["name"]
                    if col_name not in columns_map:
                        continue
                    
                    col_type=col_info["type"]
                    
                    col_idx = columns_map[col_name]
                    sample_values = [row[col_idx] for row in rows if row[col_idx] is not None]
                    unique_values=list(set(sample_values))
                    
                    if "char" in col_type.lower() and (len(unique_values) < 10 or len(unique_values) <self.sample_size*0.1):
                        #read all values for varchar column which is possible lookup
                        query = f"SELECT DISTINCT {col_name} FROM {table_name}"
                        
                        db_result = conn.execute(text(query))
                        all_unique_values = db_result.fetchall()
                        unique_values=[v[0] for v in all_unique_values]
                        
                        #print(unique_values)
                        
                        result[col_name] = {
                            "sample_values": unique_values,
                            "unique_count": len(unique_values) if unique_values else 0,
                            "total_count": len(unique_values)
                        }
                    else: #max return 100 only
                        result[col_name] = {
                            "sample_values": unique_values[:100],
                            "unique_count": len(unique_values) if unique_values else 0,
                            "total_count": len(sample_values)
                        }
        except Exception as e:
            Log.log_error(str(e))
        
        return result
    
    def _extract_db_name(self, db_url: str) -> str:
        """从数据库URL中提取数据库名"""
        parts = db_url.split('/')
        if len(parts) > 3:
            return parts[-1].split('?')[0]
        return "unknown_db"
    
    def _get_column_comments(self, table_name: str, schema: str) -> Dict[str, str]:
        """获取列注释"""
        comments = {}
        try:
            
            if self.db_type == 'mysql':
                sql = f"""
                    SELECT COLUMN_NAME, COLUMN_COMMENT 
                    FROM INFORMATION_SCHEMA.COLUMNS 
                    WHERE TABLE_SCHEMA = '{schema}'
                      AND TABLE_NAME = '{table_name}'
                """
            elif self.db_type == 'postgresql':
                sql = f"""
                    SELECT c.column_name, pg_catalog.col_description(
                                    (c.table_schema || '.' || c.table_name)::regclass::oid,
                                    ordinal_position)
                    FROM information_schema.columns c
                    WHERE c.table_name = '{table_name}'
                      AND c.table_schema = '{schema}'
                """
            elif self.db_type in ('sqlserver', 'mssql'):
                sql = f"""
                    SELECT c.name AS COLUMN_NAME, ep.value AS COLUMN_COMMENT
                    FROM sys.columns c
                    INNER JOIN sys.tables t ON c.object_id = t.object_id
                    LEFT JOIN sys.extended_properties ep 
                        ON ep.major_id = c.object_id 
                        AND ep.minor_id = c.column_id 
                        AND ep.name = 'MS_Description'
                    WHERE SCHEMA_NAME(t.schema_id) = '{schema}' AND t.name = '{table_name}'
                """
            elif self.db_type == 'oracle':
                sql = f"""
                    SELECT col.column_name, com.comments AS column_comment
                    FROM all_col_comments col
                    LEFT JOIN all_tab_comments tab ON col.owner = tab.owner AND col.table_name = tab.table_name
                    LEFT JOIN all_col_comments com ON col.owner = com.owner AND col.table_name = com.table_name AND col.column_name = com.column_name
                    WHERE col.owner=UPPER('{schema}') AND col.table_name = UPPER('{table_name}')
                """
            else:
                return comments
                
            #print(sql)
                
            with self.engine.connect() as conn:
                result = conn.execute(text(sql))
                for row in result.fetchall():
                    if row and row[1]:
                        comment=row[1]
                        if isinstance(comment, bytes):
                            comment = comment.decode('utf-8')
                        comments[row[0]] = comment
                        
        except Exception as e:
            Log.log_error(str(e))
      
        #print(comments)
        #exit(0)
        return comments
    
    def _get_table_comment(self, table_name: str, schema: str) -> str:
        """获取表注释"""
        try:
            
            if self.db_type == 'mysql':
                sql = f"SELECT TABLE_COMMENT FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = '{schema}' AND TABLE_NAME = '{table_name}'"
            elif self.db_type == 'postgresql':
                sql = f"""
                    SELECT obj_description((SELECT oid FROM pg_catalog.pg_class WHERE relname = '{table_name}' LIMIT 1), 'pg_class') AS table_comment
                """
            elif self.db_type in ('sqlserver', 'mssql'):
                sql = f"""
                    SELECT ep.value AS TABLE_COMMENT
                    FROM sys.tables t
                    LEFT JOIN sys.extended_properties ep 
                        ON ep.major_id = t.object_id 
                        AND ep.minor_id = 0 
                        AND ep.name = 'MS_Description'
                    WHERE SCHEMA_NAME(t.schema_id) = '{schema}' AND t.name = '{table_name}'
                """
            elif self.db_type == 'oracle':
                sql = f"""
                    SELECT comments AS table_comment
                    FROM all_tab_comments
                    WHERE owner=UPPER('{schema}') AND table_name = UPPER('{table_name}')
                """
            else:
                return ""
            
            #print(sql)
            
            with self.engine.connect() as conn:
                result = conn.execute(text(sql))
                row = result.fetchone()
                if row and row[0]:
                    comment=row[0]
                    if isinstance(comment, bytes):
                        comment = comment.decode('utf-8')
                    return comment
        except Exception as e:
            Log.log_error(str(e))
       
        return ""
    
    def _detect_db_type(self) -> str:
        """Detect database type from URL"""
        url_lower = self.db_url.lower()
        if 'mysql' in url_lower:
            return 'mysql'
        elif 'postgresql' in url_lower or 'postgres' in url_lower:
            return 'postgresql'
        elif 'mssql' in url_lower or 'sqlserver' in url_lower:
            return 'mssql'
        elif 'oracle' in url_lower:
            return 'oracle'
        return 'unknown'
    
    def _get_foreign_keys(self, table_list) -> Dict[str, Dict[str, str]]:
        """
        获取表的foreign key信息
        
        Args:
            table_list: 获取foreign keys from table in table_list
        
        Returns:
            Dict: {fk_name: {from_table, from_column, to_table, to_column}, ...}
        """
        schema_name_list = [t.split('.')[-2] for t in table_list]
        if len(schema_name_list)==1:
            schema_name_str="('"+schema_name_list[0]+"')"
        else:
            schema_name_str = str(tuple(schema_name_list))
            
        table_name_list = [t.split('.')[-1] for t in table_list]
        if len(table_name_list)==1:
            table_name_str="('"+table_name_list[0]+"')"
        else:
            table_name_str = str(tuple(table_name_list))
         
        fk_dict = {}
        try:
            if self.db_type == 'mysql':
                sql = f"""
                    SELECT 
                        k.CONSTRAINT_NAME as fk_name,
                        k.TABLE_NAME as from_table,
                        k.COLUMN_NAME as from_column,
                        k.REFERENCED_TABLE_NAME as to_table,
                        k.REFERENCED_COLUMN_NAME as to_column
                    FROM information_schema.KEY_COLUMN_USAGE k
                    WHERE k.REFERENCED_TABLE_NAME IS NOT NULL
                    AND k.TABLE_SCHEMA = '{self.db_name}'
                    AND k.REFERENCED_TABLE_SCHEMA = '{self.db_name}'
                """
                if len(table_name_list)>0:
                    sql=sql+" AND k.TABLE_NAME in "+table_name_str
                    sql=sql+" AND k.REFERENCED_TABLE_NAME in "+table_name_str 
                
                    
            elif self.db_type == 'postgresql':
                sql = """
                    SELECT
                        tc.constraint_name as fk_name,
                        tc.table_name as from_table,
                        kcu.column_name as from_column,
                        ccu.table_name AS to_table,
                        ccu.column_name AS to_column,
                        tc.constraint_schema AS from_schema,
                        ccu.constraint_schema AS to_schema
                    FROM information_schema.table_constraints AS tc
                    JOIN information_schema.key_column_usage AS kcu
                        ON tc.constraint_name = kcu.constraint_name
                    JOIN information_schema.constraint_column_usage AS ccu
                        ON ccu.constraint_name = tc.constraint_name
                    WHERE tc.constraint_type = 'FOREIGN KEY'
                """
                if schema_name_str and table_name_str:
                    sql += f" AND tc.constraint_schema in {schema_name_str} AND tc.table_name in {table_name_str}"
                    
            elif self.db_type in ('sqlserver', 'mssql'):
                sql = """
                    SELECT 
                        fk.name AS fk_name,
                        tp.name AS from_table,
                        cp.name AS from_column,
                        tr.name AS to_table,
                        cr.name AS to_column,
                        SCHEMA_NAME(tp.schema_id) as from_schema,
                        SCHEMA_NAME(tr.schema_id) as to_schema
                    FROM sys.foreign_keys AS fk
                    INNER JOIN sys.foreign_key_columns AS fkc ON fk.object_id = fkc.constraint_object_id
                    INNER JOIN sys.tables AS tp ON fkc.parent_object_id = tp.object_id
                    INNER JOIN sys.columns AS cp ON fkc.parent_object_id = cp.object_id AND fkc.parent_column_id = cp.column_id
                    INNER JOIN sys.tables AS tr ON fkc.referenced_object_id = tr.object_id
                    INNER JOIN sys.columns AS cr ON fkc.referenced_object_id = cr.object_id AND fkc.referenced_column_id = cr.column_id
                """
                if schema_name_str and table_name_str:
                    sql += f" WHERE SCHEMA_NAME(tp.schema_id) in {schema_name_str} AND tp.name in {table_name_str}"
                
            elif self.db_type == 'oracle':
                sql = """
                    SELECT
                        a.constraint_name as fk_name,
                        a.table_name as from_table,
                        b.column_name as from_column,
                        c.table_name as to_table,
                        d.column_name as to_column,
                        a.owner as from_owner,
                        c.owner as to_owner
                    FROM all_constraints a
                    JOIN all_cons_columns b ON a.constraint_name = b.constraint_name AND a.table_name = b.table_name
                    JOIN all_constraints c ON a.r_constraint_name = c.constraint_name
                    JOIN all_cons_columns d ON c.constraint_name = d.constraint_name AND d.position = b.position
                    WHERE a.constraint_type = 'R'
                """
                if schema_name_str and table_name_str:
                    schema_name_str = schema_name_str.upper()
                    table_name_str = table_name_str.upper()
                    sql += f" AND a.owner in {schema_name_str} AND a.table_name in {table_name_str}"
            else:
                return fk_dict
                
            #print(sql)
            
            with self.engine.connect() as conn:
                result = conn.execute(text(sql))
                for row in result.fetchall():
                    if row and row[0]:
                        if row[0] in fk_dict:
                            fk_dict[row[0]]["from_columns"].append(row[2])
                            fk_dict[row[0]]["to_columns"].append(row[4])
                        elif self.db_type in ['mssql','oracle', 'postgresql']:
                            fk_dict[row[0]] = {
                                "from_table": row[5].lower()+"."+row[1].lower(),
                                "from_columns": [row[2]],
                                "to_table": row[6].lower()+"."+row[3].lower(),
                                "to_columns": [row[4]]
                            }
                        else:
                            fk_dict[row[0]] = {
                                "from_table": self.db_name+"."+row[1],
                                "from_columns": [row[2]],
                                "to_table": self.db_name+"."+row[3],
                                "to_columns": [row[4]]
                            }
        except Exception as e:
            Log.log_error(str(e))
        
        return fk_dict


class ExcelReader(BaseReader):
    """Excel文件数据源读取器（使用openpyxl，不使用pandas）"""
    
    def __init__(self, excel_path: str, sample_size: int = 1000):
        """
        初始化Excel读取器
        
        Args:
            excel_path: Excel文件路径
            sample_size: 采样大小，用于分析数据分布
        """
        self.excel_path = excel_path
        self.sample_size = sample_size
    
    def read(self, table_name_only:bool = True) -> Dict[str, Any]:
        """从Excel文件读取表结构信息"""
        if not os.path.exists(self.excel_path):
            return {
                "success": False,
                "message": f"文件不存在: {self.excel_path}"
            }

        try:
            workbook = load_workbook(filename=self.excel_path, read_only=True, data_only=True)
        except Exception as e:
            return {
                "success": False,
                "message": f"无法打开Excel文件: {str(e)}"
            }

        excel_file_name = os.path.splitext(os.path.basename(self.excel_path))[0]

        tables = {}
        table_names = []

        for sheet_name in workbook.sheetnames:
            sheet = workbook[sheet_name]
            
            rows = list(sheet.iter_rows(values_only=True))
            if not rows or len(rows) < 2:
                continue
            
            headers = rows[0]
            data_rows = rows[1:] if len(rows) > 1 else []
            
            sample_data = data_rows[:self.sample_size] if len(data_rows) > self.sample_size else data_rows
            
            columns_info = []
            for idx, header in enumerate(headers):
                if header is None:
                    continue
                
                col_name = str(header).strip()
                
                sample_values = [row[idx] for row in sample_data if idx < len(row) and row[idx] is not None]
                unique_values=list(set(sample_values))
                
                col_type = self._infer_column_type(unique_values[:100])
                
                column_info = {
                    "name": col_name,
                    "type": col_type,
                    "nullable": True,
                    "default": "",
                    "primary_key": False,
                    "comment": "",
                    "sample_values": unique_values[:20] if unique_values else [],
                    "unique_count": len(unique_values) if unique_values else 0,
                    "null_count": len(sample_values) - len(set(sample_values)) if sample_values else 0,
                    "total_count": len(sample_values)
                }
                columns_info.append(column_info)
            
            table_name = f"{excel_file_name}.{sheet_name}"
            table_names.append(table_name)
            
            tables[table_name] = {
                "columns": columns_info,
                "column_count": len(columns_info),
                "comment": f"Excel sheet: {sheet_name}",
                "row_count": len(data_rows)
            }
        
        workbook.close()

        return {
            "success": True,
            "source_type": "excel",
            "db_name": excel_file_name,
            "file_path": self.excel_path,
            "table_count": len(table_names),
            "tables": tables,
            "table_names": table_names
        }
    
    def _infer_column_type(self, sample_values: List[Any]) -> str:
        """根据样本数据推断列类型"""
        if not sample_values:
            return "text"
        Log.log_info(f"Sample values: {sample_values[:10]}")



        non_null_values = [v for v in sample_values if v is not None]
        if not non_null_values:
            return "text"

        type_counts = {
            "int": 0,
            "float": 0,
            "date": 0,
            "timestamp": 0,
            "text": 0
        }

        try:
            from dateutil import parser
            has_dateutil = True
        except ImportError:
            has_dateutil = False

        for value in non_null_values:
            if isinstance(value, (int,)):
                if has_dateutil and self._is_timestamp(value):
                    type_counts["timestamp"] += 1
                else:
                    type_counts["int"] += 1
            elif isinstance(value, float):
                if has_dateutil and self._is_timestamp(value):
                    type_counts["timestamp"] += 1
                else:
                    type_counts["float"] += 1
            elif isinstance(value, str):
                value_stripped = value.strip()
                if self._is_date_string(value_stripped):
                    type_counts["date"] += 1
                elif has_dateutil and self._is_timestamp_string(value_stripped):
                    type_counts["timestamp"] += 1
                elif has_dateutil and self._can_parse_as_date(value_stripped, parser):
                    type_counts["date"] += 1
                else:
                    type_counts["text"] += 1
            elif hasattr(value, 'year') and hasattr(value, 'month') and hasattr(value, 'day'):
                type_counts["date"] += 1
            elif has_dateutil and hasattr(value, 'year') and hasattr(value, 'month'):
                type_counts["date"] += 1
        Log.log_info(f"Type counts: {type_counts}")
        
        total = len(non_null_values)
        for type_name, count in type_counts.items():
            if count / total > 0.8:
                if type_name == "int":
                    return "bigint"
                elif type_name == "float":
                    return "decimal(10,2)"
                elif type_name == "timestamp":
                    return "bigint"
                elif type_name == "date":
                    return "datetime"

        return "text"

    def _is_timestamp(self, value) -> bool:
        """判断数值是否可能是 Unix 时间戳（保守检测）"""
        try:
            if isinstance(value, (int, float)):
                if isinstance(value, float):
                    if 1000000000.0 <= value <= 2000000000.0:
                        return True
                    if 1000000000000.0 <= value <= 2000000000000.0:
                        return True
                elif isinstance(value, int):
                    if 1000000000 <= value <= 2000000000:
                        return True
                    if 1000000000000 <= value <= 2000000000000:
                        return True
            return False
        except:
            return False

    def _is_timestamp_string(self, value: str) -> bool:
        """判断字符串是否可能是时间戳（更保守的检测）"""
        try:
            if not value.isdigit():
                return False
            num = int(value)
            if 1000000000 <= num <= 2000000000:
                if len(value) == 10:
                    return True
            if 1000000000000 <= num <= 2000000000000:
                if len(value) == 13:
                    return True
            return False
        except:
            return False

    def _can_parse_as_date(self, value: str, parser) -> bool:
        """使用 dateutil.parser 尝试解析日期字符串"""
        try:
            parser.parse(value, fuzzy=False)
            return True
        except:
            return False

    def _is_date_string(self, value: str) -> bool:
        """判断字符串是否为日期格式"""
        import re
        date_patterns = [
            r'^\d{4}-\d{2}-\d{2}',
            r'^\d{4}/\d{2}/\d{2}',
            r'^\d{8}$',
            r'^\d{4}年\d{1,2}月\d{1,2}日',
            r'^\d{4}[-/]\d{1,2}[-/]\d{1,2}(\s+\d{1,2}:\d{2}(:\d{2})?)?$',
            r'^\d{1,2}[-/]\d{1,2}[-/]\d{4}(\s+\d{1,2}:\d{2}(:\d{2})?)?$',
            r'^\d{4}\.\d{2}\.\d{2}',
            r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}',
        ]
        for pattern in date_patterns:
            if re.match(pattern, value):
                return True
        return False


class DataSourceReader:
    """统一的数据源读取器Factory"""
    
    @staticmethod
    def read(source_type: str, source_path: str, **kwargs) -> Dict[str, Any]:
        """
        读取数据源
        
        Args:
            source_type: 数据源类型 ("database" 或 "excel")
            source_path: 数据源路径（数据库URL或Excel文件路径）
            **kwargs: 其他参数，如sample_size等
        
        Returns:
            标准化的JSON结构
        """
        if source_type == "database":
            sample_size = kwargs.get("sample_size", 2000)
            table_name_only=kwargs.get("table_name_only", True)
            reader = DatabaseReader(source_path, sample_size)
        elif source_type == "excel":
            sample_size = kwargs.get("sample_size", 1000)
            reader = ExcelReader(source_path, sample_size)
            table_name_only=kwargs.get("table_name_only", True)
        else:
            return {
                "success": False,
                "message": f"不支持的数据源类型: {source_type}"
            }
        
        return reader.read(table_name_only)
    
    @staticmethod
    def read_with_samples(source_type: str, source_path: str, sample_size: int = 2000, table_list: list = [], **kwargs) -> Dict[str, Any]:
        """
        读取数据源，包含采样数据
        
        Args:
            source_type: 数据源类型 ("database" 或 "excel")
            source_path: 数据源路径（数据库URL或Excel文件路径）
            sample_size: 采样大小（默认2000行）
            **kwargs: 其他参数
        
        Returns:
            标准化的JSON结构，包含采样数据
        """
        if source_type == "database":
            reader = DatabaseReader(source_path, sample_size)
            return reader.read_with_samples(table_list)
        elif source_type == "excel":
            reader = ExcelReader(source_path, sample_size)
            return reader.read()
        else:
            return {
                "success": False,
                "message": f"不支持的数据源类型: {source_type}"
            }
    
    @staticmethod
    def read_from_json(json_file: str) -> Dict[str, Any]:
        """
        从JSON文件读取数据（已有的column_info.json格式）
        
        Args:
            json_file: JSON文件路径
        
        Returns:
            数据字典
        """
        if not os.path.exists(json_file):
            return {
                "success": False,
                "message": f"文件不存在: {json_file}"
            }
        
        try:
            with open(json_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            data["source_type"] = "json_file"
            data["file_path"] = json_file
            return data
        except Exception as e:
            return {
                "success": False,
                "message": f"读取JSON文件失败: {str(e)}"
            }


def validate_excel(excel_file_path: str) -> dict:
    """
    验证 Excel 文件格式
    
    标准格式要求：
    - 每个 sheet name 为表名
    - 第一行为列名（列名不能为空）
    - 支持 .xlsx 和 .xls 格式
    
    Args:
        excel_file_path: Excel 文件路径
    
    Returns:
        {
            "valid": True/False,
            "tables": ["sheet1", "sheet2", ...],
            "errors": ["error1", ...]
        }
    """
    import os
    
    errors = []
    tables = []
    
    if not os.path.exists(excel_file_path):
        return {
            "valid": False,
            "tables": [],
            "errors": [f"文件不存在: {excel_file_path}"]
        }
    
    ext = os.path.splitext(excel_file_path)[1].lower()
    if ext not in ['.xlsx', '.xls']:
        return {
            "valid": False,
            "tables": [],
            "errors": [f"不支持的文件格式: {ext}，仅支持 .xlsx 和 .xls"]
        }
    
    try:
        import openpyxl
        wb = openpyxl.load_workbook(excel_file_path, read_only=True)
        
        sheet_names = wb.sheetnames
        if not sheet_names:
            errors.append("Excel 文件中没有 sheet")
            wb.close()
            return {"valid": False, "tables": [], "errors": errors}
        
        for sheet_name in sheet_names:
            ws = wb[sheet_name]
            
            if ws.max_row < 1:
                errors.append(f"Sheet '{sheet_name}' 没有数据行")
                continue
            
            first_row = list(ws.iter_rows(min_row=1, max_row=1, values_only=True))
            if not first_row or not first_row[0]:
                errors.append(f"Sheet '{sheet_name}' 的第一行（列名）为空")
                continue
            
            col_names = [str(v) if v is not None else "" for v in first_row[0]]
            if not any(col_names):
                errors.append(f"Sheet '{sheet_name}' 的所有列名为空")
                continue
            
            tables.append(sheet_name)
        
        wb.close()
        
        if errors:
            return {"valid": False, "tables": tables, "errors": errors}
        
        return {"valid": True, "tables": tables, "errors": []}
    
    except Exception as e:
        return {
            "valid": False,
            "tables": [],
            "errors": [f"读取 Excel 文件失败: {str(e)}"]
        }


def read_excel_as_database(excel_file_path: str) -> dict:
    """
    将 Excel 文件转换为数据库结构
    
    转换规则：
    - sheet name = 表名
    - 第一行 = 列名
    - 列类型根据数据推断（string, number, datetime）
    - 返回统一的数据结构
    
    Args:
        excel_file_path: Excel 文件路径
    
    Returns:
        {
            "success": True/False,
            "source_type": "excel",
            "tables": {
                "sheet_name": {
                    "columns": [
                        {"name": "col1", "type": "string", "nullable": True, "primary_key": False, "comment": ""},
                        ...
                    ]
                },
                ...
            }
        }
    """
    validation = validate_excel(excel_file_path)
    if not validation["valid"]:
        return {
            "success": False,
            "source_type": "excel",
            "message": "Excel 格式验证失败",
            "errors": validation.get("errors", [])
        }
    
    try:
        import openpyxl
        from datetime import datetime, date
        
        wb = openpyxl.load_workbook(excel_file_path, read_only=True)
        
        tables = {}
        
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            
            first_row = list(ws.iter_rows(min_row=1, max_row=1, values_only=True))
            if not first_row or not first_row[0]:
                continue
            
            col_names = [str(v) if v is not None else f"column_{i}" 
                       for i, v in enumerate(first_row[0])]
            
            columns = []
            for col_name in col_names:
                columns.append({
                    "name": col_name,
                    "type": "string",
                    "nullable": True,
                    "primary_key": False,
                    "comment": ""
                })
            
            tables[sheet_name] = {
                "columns": columns
            }
        
        wb.close()
        
        return {
            "success": True,
            "source_type": "excel",
            "tables": tables
        }
    
    except Exception as e:
        return {
            "success": False,
            "source_type": "excel",
            "message": f"读取 Excel 文件失败: {str(e)}"
        }
