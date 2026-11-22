# -*- coding: utf-8 -*-
"""
数据库知识生成器
实现枚举值识别、默认时间列选择、展示列与筛选列区分
"""

import re
import json
import os
import yaml
from typing import Dict, List, Any, Optional, Tuple
from .config import (
    ENUM_CONFIG, DISPLAY_CONFIG, FILTER_CONFIG, DATETIME_CONFIG, SAMPLE_CONFIG,
    CONSTRAINT_CONFIG, FILTER_DATA_TYPE_CONFIG, CARDINALITY_CONFIG, 
    FILTER_KEYWORD_CONFIG, NULL_PENALTY_CONFIG, FILTER_LENGTH_PENALTY_CONFIG,
    FILTER_THRESHOLD
)
from asksql_tasks.packages import Log
from asksql_tasks.packages.SQLTaskExtra import get_ai_name
from asksql_tasks.packages.SQLTaskExtra import is_likely_phrase
from asksql_tasks.packages.SQLTaskExtra import detect_date_format_from_sample


class DatabaseKnowledgeGenerator:
    """数据库知识生成器"""
    
    def __init__(self, data: Dict[str, Any], language="chinese", model_name="", model_ai_name="", model_description=""):
        """
        初始化知识生成器
        
        Args:
            data: 数据源读取的JSON数据
            db_url: 数据库连接URL（可选，用于获取样本数据）
        """
        self.language=language
        
        self.data = data
        self.model_name = model_name
        self.model_ai_name = model_ai_name
        self.model_description = model_description
        
        self.source_type = data.get("source_type", "unknown")
        self.tables = data.get("tables", {})
        
        self.enum_config = ENUM_CONFIG
        self.display_config = DISPLAY_CONFIG
        self.filter_config = FILTER_CONFIG
        self.datetime_config = DATETIME_CONFIG
        
        self._enum_columns = {}
    
    def generate_knowledge(self) -> Dict[str, Any]:
        """
        生成数据库知识
        
        Returns:
            包含所有知识的字典
        """
        result = {
            "success": True,
            "source_type": self.source_type,
            "name":self.model_name,
            "description":self.model_description,
            "ai_context":{"ai_name":self.model_ai_name},
            "tables": {},
            "relationships": {},
            "metrics":{},
            "terms":{},
            "rules":{}
        }
        
        for table_name, table_info in self.tables.items():
            table_knowledge = self._analyze_table(table_name, table_info)
            result["tables"][table_name] = table_knowledge
        
        relationships=self.data.get("foreign_keys", {})
        for fk_name, fk_data in relationships.items():
            
            if "from_table" in fk_data and "from_columns" in fk_data and "to_table" in fk_data and "to_columns" in fk_data:
                
                relationship_name=fk_data["from_table"]+" to "+ fk_data["to_table"]
                relationship_entry = {
                    "from": fk_data["from_table"],
                    "to": fk_data["to_table"],
                    "from_columns": fk_data["from_columns"],
                    "to_columns": fk_data["to_columns"]
                }
                result["relationships"][relationship_name]=relationship_entry
            
        
        return result
    
    def _analyze_table(self, table_name: str, table_info: Dict) -> Dict[str, Any]:
        """分析单个表的知识"""
        
        table_comment = table_info.get("comment", '')
        columns = table_info.get("columns", [])
        
        field_knowledge_list = []
        
        datetime_fields = []
        default_datetime_field = None
        
        for column in columns:
            column_name = column.get("name", "")
            
            column_type_raw = str(column.get("type", ""))
            column_type = self._clean_column_type(column_type_raw)
            column_type_asksql=self._get_asksql_column_type(column_type)
            
            column_comment=column.get("comment", "")
            column_ai_dict=get_ai_name(self.language, column_comment)
            
            if "ai_name" in column_ai_dict:
                column_ai_name=column_ai_dict["ai_name"]
            else:
                column_ai_name=''
                
            if "ai_type" in column_ai_dict:
                column_ai_type=column_ai_dict["ai_type"]
            else:
                column_ai_type=''
                if column_type=='text': #date in text field
                    if (column_name is not None and "date" in column_name.lower()) or (column_ai_name is not None and "date" in column_ai_name.lower()):
                        sample_values = column.get("sample_values", [])
                        column_format=detect_date_format_from_sample(sample_values)
                        if column_format is not None:
                            column_ai_type=column_format
                       
            if "property" in column_ai_dict:
                column_property=column_ai_dict["property"]
            else:
                column_property="normal"
                
            if "unit" in column_ai_dict:
                column_unit=column_ai_dict["unit"]
            else:
                column_unit=''
            
            if "num_level" in column_ai_dict:
                num_level=column_ai_dict["num_level"]
            else:
                num_level=''
            
            if "num_decimal" in column_ai_dict:
                num_decimal=column_ai_dict["num_decimal"]
            else:
                num_decimal=''
            
            field_knowledge = {
                "name": column_name,
                "type": column_type_asksql,
                "description": column_comment,
                #"primary_key": column.get("primary_key", False),
                "ai_context": {"ai_name":column_ai_name}
            }
            
            if column_unit or num_level or num_decimal:
                 field_knowledge["num_format"]={"unit":column_unit, "num_level": num_level, "num_decimal":num_decimal}
            
            ai_context = field_knowledge["ai_context"]
            if column_ai_type:
                ai_context["ai_type"] = column_ai_type
                
            ai_context["property"] = column_property
           
            #if column.get("primary_key"):
            #    ai_context["property"] = "detail_only"
            
            unique_count = column.get("unique_count")
            total_count = column.get("total_count")
            sample_values = column.get("sample_values", [])
            null_count = column.get("null_count", 0)
            
            enum_result = self._detect_enum(column_name, column_type, sample_values, unique_count, total_count)
            #print(enum_result)
           
            if enum_result:
                #numeric enum
                if column_type_asksql=="NUMBER":
                    field_knowledge["description"]="The value is numeric. Please explain it here." 
                else:
                    ai_context["ai_type"] = "enum"
                    
                ai_context["value_list"] = enum_result["values"]
                if enum_result.get("is_explicit"):
                    ai_context["property"] = "dimension"
                    
            if self._is_datetime_type(column_type):
                score = self._calculate_datetime_score(column_name, column_type, column)
                datetime_fields.append({
                    "field": column_name,
                    "type": column_type,
                    "score": score,
                    "ai_context": ai_context
                })
            
            is_detail_result = self._is_display_column(column_name, column_type, sample_values)
            if is_detail_result:
                ai_context["property"] = "detail_only"
            
            # is_filter_result = self._is_filter_column(
            #     column_name, column_type, sample_values, 
            #     unique_count, total_count, null_count, column
            # )
            # if is_filter_result:
            #     ai_context["property"] = "normal"
            
            field_knowledge_list.append(field_knowledge)
        
        self._save_filter_detail_json(table_name, field_knowledge_list, columns)
        
        if datetime_fields:
            default_datetime_field = max(datetime_fields, key=lambda x: x["score"])
            
            for field in field_knowledge_list:
                if field["name"] == default_datetime_field["field"]:
                    #field["ai_context"]["ai_type"] = "date"
                    field['ai_context']["property"] = "dimension"
                    #field["ai_context"]["is_default"] = True
                    break
        
        if table_comment:
            db_name=None
            table_ai_dict=get_ai_name(self.language, table_comment.strip())
        else: #table_name are in english
            if "." in table_name:
                db_name=table_name.split(".")[0]
                t_name=table_name.split(".")[1]
            else:
                db_name=None
                t_name=table_name
            table_ai_dict=get_ai_name("english", t_name)
            if "ai_name" in table_ai_dict and table_ai_dict["ai_name"]==t_name:
                del table_ai_dict["ai_name"]
        
        if "ai_name" in table_ai_dict:
            if db_name: #need full table name as ai_name
                table_ai_name=db_name+"."+table_ai_dict["ai_name"]
            else:
                table_ai_name=table_ai_dict["ai_name"]
        else:
            table_ai_name=''
        
        if table_ai_name.endswith("表"):
            table_ai_name=table_ai_name[:-1]
        elif table_ai_name.endswith("table"):
            table_ai_name=table_ai_name[:-5].strip()
         
        return {
            "name": table_name,
            "description": table_comment,
            "ai_context":{"ai_name":table_ai_name, 
                           "weight":3, 
                           "synonyms":[],
                           "default_datetime_field": default_datetime_field["field"] if default_datetime_field else ''
                        },
            "fields": field_knowledge_list
        }
    
    def _detect_enum(self, column_name: str, column_type: str, sample_values: List, 
                     unique_count: Optional[int], total_count: Optional[int]) -> Optional[Dict]:
        """
        识别枚举字段
        
        排除规则：
        1. 排除ID类字段（字段名以id结尾或包含_id）
        2. 排除时间类型字段
        3. 排除长文本字段（样本中长度>10的占比>80%）
        4. 排除长文本关键词字段
        5. 排除数字序列字段（如序列号、订单号等）
        6. 排除人名相关字段（如owner等）
        7. 排除浮点数类型字段
        8. 样本数<10不判定
        9. 排除大数字（字符串表示长度>8）
        10. 排除distinct值>5或<2的情况（枚举值至少2个）
        
        判断条件：
        A. 唯一值<=20 且 唯一值/样本数<=5%
        B. 字段名含枚举关键词 且 唯一值<=10
        C. 数值类型枚举（全为小整数0-100范围，唯一值<=10）
        
        Args:
            column_name: 列名
            column_type: 列类型
            sample_values: 样本值列表
            unique_count: 唯一值个数
            total_count: 总行数
        
        Returns:
            枚举信息字典，如果识别为枚举则返回
        """
        
        if column_name in self._enum_columns:
            enum_info = self._enum_columns[column_name]
            
            if enum_info.get("values") and len(enum_info["values"]) > 0:
                return {
                    "values": enum_info["values"],
                    "is_explicit": enum_info.get("is_explicit", False),
                    "unique_count": enum_info.get("distinct_count", len(enum_info["values"])),
                    "unique_ratio": enum_info.get("unique_ratio", 0.05)
                }
        
        column_name_lower = column_name.lower()
        if "enum(" in column_type or "set(" in column_type:
            enum_values = re.findall(r"'([^']+)'", column_type)
            
            self._enum_columns[column_name] = {
                "table_name": None,
                "column_name": column_name,
                "column_type": column_type,
                "values": enum_values
            }
            
            return {
                "values": enum_values,
                "is_explicit": True
            }
        
        #remove id
        if column_name_lower.endswith("id") or "_id" in column_name_lower or column_name_lower == "id":
            return None
        
        ignored_types = ["uniqueidentifier", "date", "datetime", "timestamp", "time","float", "double", "decimal", "numeric", "real", "bigint", "binary", "longtext"]
        column_type_lower = column_type.lower()
        for dt_type in ignored_types:
            if dt_type in column_type_lower:
                return None
        
        long_text_keywords = ["description", "content", "remark", "note", "comment", 
                            "描述", "详情", "备注", "说明", "内容"]
        for kw in long_text_keywords:
            if kw in column_name_lower:
                return None
        
        sequence_keywords = ["sequence", "seq", "serial", "order", "no", "num", "number", 
                            "序列", "序号", "订单", "编号", "号", "码"]
        for kw in sequence_keywords:
            if kw in column_name_lower:
                return None
        
        person_name_keywords = self.enum_config.get("person_name_keywords", [])
        for kw in person_name_keywords:
            if column_name_lower.endswith(kw):
                return None
        
        if not sample_values and unique_count is None:
            return None
            
        #check sample value if a valid phrase
        has_english_count=0
        has_chinese_count=0
        for value in sample_values:
            is_phrase, has_english, has_chinese=is_likely_phrase(value)
            if not is_phrase:
                return None
            else:
                if has_english:
                    has_english_count=has_english_count+1
                if has_chinese:
                    has_chinese_count=has_chinese_count+1
        
        if self.language.lower()=='chinese' and has_english_count > has_chinese_count:
            return None
        
        non_null_values = [v for v in sample_values if v is not None]
        if not non_null_values:
            return None
        
        if len(non_null_values)*2 < len(sample_values): #50% is null
            return None
        
        has_float = any(isinstance(v, float) for v in non_null_values)
        if has_float:
            return None
        
        long_value_count = 0
        max_long_text_length=self.enum_config.get("long_text_length_threshold", 10)
        if self.language.lower() != 'chinese':
            max_long_text_length=max_long_text_length*2
            
        for v in non_null_values:
            str_len = len(str(v))
            if str_len > max_long_text_length:
                long_value_count += 1
        
        if long_value_count > 0:
            long_value_ratio = long_value_count / len(non_null_values)
            original_values = non_null_values.copy()
            if long_value_ratio > self.enum_config.get("long_text_ratio_threshold", 0.6):
                stripped_values, prefix, suffix = self._strip_common_affixes(non_null_values)
                if stripped_values and len(stripped_values) >= 3:
                    non_null_values = stripped_values
                    long_value_count = sum(1 for v in stripped_values if len(str(v)) > self.enum_config.get("long_text_length_threshold", 10))
                    long_value_ratio = long_value_count / len(stripped_values)
                    if long_value_ratio <= self.enum_config.get("long_text_ratio_threshold", 0.6):
                        pass
                    else:
                        return None
                else:
                    return None
        else:
            original_values = non_null_values.copy()
        
        has_large_numbers = False
        for v in non_null_values:
            str_v = str(v)
            if str_v.isdigit() and len(str_v) > 8:
                has_large_numbers = True
                break
        if has_large_numbers:
            return None
        
        unique_values = list(set(non_null_values))
        unique_count = len(unique_values)
        
        max_distinct_values = self.enum_config.get("max_distinct_values", 50)
        if unique_count > max_distinct_values or unique_count < 2:
            return None
        
        if total_count and total_count > 0:
            unique_ratio = unique_count / total_count
        else:
            unique_ratio = unique_count / len(non_null_values) if non_null_values else 0
        
        condition_a = False
        if unique_ratio >=1.0: #lookup tables
            condition_a = True
        elif total_count>500 and unique_ratio <0.1:
            condition_a = True
        elif total_count<=500 and unique_ratio <0.2:
            condition_a = True
        
        condition_b = any(keyword in column_name_lower for keyword in self.enum_config["enum_keywords"])
        
        condition_c = self._is_enum_numeric(column_type, non_null_values)
        
        if condition_a or condition_b or condition_c:
            original_unique_values = list(set(original_values))
            #str_values = [str(v) for v in original_unique_values[:50]]
            #The value may be numberic
            str_values = [v for v in original_unique_values]
            
            self._enum_columns[column_name] = {
                "table_name": None,
                "column_name": column_name,
                "column_type": column_type,
                "values": str_values
            }
            #print(str_values)
            return {
                "values": str_values,
                "is_explicit": False,
                "unique_count": unique_count,
                "unique_ratio": round(unique_ratio, 4)
            }
        
        return None
    
    def _is_enum_numeric(self, column_type:str, non_null_values: List) -> bool:
        """
        判断数值类型是否为枚举（状态码）
        
        规则：
        - 全为整数
        - 唯一值<=10
        - 最大值<=100（排除大整数如ID号、金额等）
        - the type must be INT
        
        Args:
            non_null_values: 非空值列表
        
        Returns:
            是否为数值枚举
        """
        if not non_null_values:
            return False
        
        if "int" not in column_type:
            return False
        
        try:
            all_integers = all(isinstance(v, (int,)) for v in non_null_values)
            
            if all_integers:
                unique_vals = set(non_null_values)
                if len(unique_vals) <= 10 and max(unique_vals) <= 100:
                    return True
        except (TypeError, ValueError):
            pass
        
        return False
    
    def _strip_common_affixes(self, values: List[str], min_ratio: float = 0.6, min_length: int = 2) -> Tuple[List[str], str, str]:
        """
        识别并去除字符串样本数据中的共同前后缀
        
        如果样本中60%以上的值都有相同的前缀或后缀，则认为是共同前后缀并去除
        
        Args:
            values: 字符串值列表
            min_ratio: 最小共同比例（默认60%）
            min_length: 最小前后缀长度（默认2个字符）
        
        Returns:
            (处理后的值列表, 去除的前缀, 去除的后缀)
        """
        if not values or len(values) < 3:
            return values, "", ""
        
        str_values = [str(v) for v in values if v is not None]
        if len(str_values) < 3:
            return values, "", ""
        
        stripped_values = str_values.copy()
        prefix_removed = ""
        suffix_removed = ""
        
        max_suffix_len = max(len(v) for v in stripped_values) if stripped_values else 15
        for suffix_len in range(min_length, min(max_suffix_len + 1, 15)):
            if len(stripped_values) < 3:
                break
            
            current_min_len = min(len(v) for v in stripped_values)
            if suffix_len > current_min_len:
                continue
            
            suffix_candidates = {}
            for v in stripped_values:
                suffix = v[-suffix_len:] if len(v) >= suffix_len else v
                suffix_candidates[suffix] = suffix_candidates.get(suffix, 0) + 1
            
            common_suffix = max(suffix_candidates.items(), key=lambda x: x[1])
            if common_suffix[1] / len(stripped_values) >= min_ratio:
                suffix_removed = common_suffix[0] + suffix_removed
                stripped_values = [v[:-suffix_len] if len(v) >= suffix_len else "" for v in stripped_values]
                stripped_values = [v for v in stripped_values if v]
        
        max_prefix_len = max(len(v) for v in stripped_values) if stripped_values else 15
        for prefix_len in range(min_length, min(max_prefix_len + 1, 15)):
            if len(stripped_values) < 3:
                break
            
            current_min_len = min(len(v) for v in stripped_values)
            if prefix_len > current_min_len:
                continue
            
            prefix_candidates = {}
            for v in stripped_values:
                prefix = v[:prefix_len] if len(v) >= prefix_len else v
                prefix_candidates[prefix] = prefix_candidates.get(prefix, 0) + 1
            
            common_prefix = max(prefix_candidates.items(), key=lambda x: x[1])
            if common_prefix[1] / len(stripped_values) >= min_ratio:
                prefix_removed = common_prefix[0] + prefix_removed
                stripped_values = [v[prefix_len:] if len(v) >= prefix_len else "" for v in stripped_values]
                stripped_values = [v for v in stripped_values if v]
        # print(f"stripped_values: {stripped_values}, prefix_removed: {prefix_removed}, suffix_removed: {suffix_removed}")
        return stripped_values, prefix_removed, suffix_removed
    
    def _clean_column_type(self, column_type: str) -> str:
        """
        清洗列类型字符串
        
        处理步骤：
        1. 去除首尾空格
        2. 取以空格分隔的第一个元素
        3. 去掉括号及其内容（如 varchar(255) -> varchar）
        4. 转为小写
        
        Args:
            column_type: 原始列类型字符串
        
        Returns:
            清洗后的列类型字符串
        """
        if not column_type:
            return ""
        
        cleaned = column_type.strip()
        
        parts = cleaned.split()
        if parts:
            cleaned = parts[0]
        
        cleaned = re.sub(r'\([^)]*\)', '', cleaned)
        cleaned = re.sub(r'\(.*', '', cleaned)
        
        cleaned = cleaned.lower()
        
        return cleaned
        
    def _get_asksql_column_type(self, col_type: str) -> str:

        if col_type in ['int', 'bigint', 'number', 'float', 'binary', 'bit', 'decimal', 'numeric', 'smallint', 'tinyint','real', 'double', 'integer']:
            return 'NUMBER'
        elif col_type in ['char', 'varchar', 'nchar', 'nvarchar', 'text', 'ntext', 'longtext']:
            return 'TEXT'
        elif col_type in ['date']:
            return 'DATE'
        elif col_type in ['time', 'timestamp', 'datetime', 'datetime2']:
            return 'TIME'
        elif col_type in ['uniqueidentifier']:
            return 'ID'
        else:
            return 'OTHER'
    
    def _is_datetime_type(self, column_type: str) -> bool:
        """判断是否为时间类型"""
        for dt_type in self.datetime_config["datetime_types"]:
            if dt_type in column_type:
                return True
        return False
    
    def _calculate_datetime_score(self, column_name: str, column_type: str, 
                                   column: Dict) -> float:
        """计算时间列的重要性分数"""
        score = 0
        column_name_lower = column_name.lower()
        
        for keyword in self.datetime_config["preferred_keywords"]:
            if keyword in column_name_lower:
                score += 30
                break
        
        for keyword in self.datetime_config["datetime_keywords"]:
            if keyword in column_name_lower:
                score += 10
                break
        
        if not column.get("nullable", True):
            score += 15
        
        if column.get("primary_key", False):
            score += 5
        
        return score
    
    def _is_display_column(self, column_name: str, column_type: str, 
                           sample_values: List) -> bool:
        """
        判断是否为展示列（is_detail: true）
        
        规则：
        1. 数据类型为长文本（longtext, varchar(>500), blob）
        2. 平均长度 > 200 且 字段名含描述词
        3. 平均长度 > 500
        4. 排除条件：字段名含 id 则不标记
        """
        column_name_lower = column_name.lower()
        
        for exclude_keyword in self.display_config["exclude_keywords"]:
            if exclude_keyword in column_name_lower:
                return False
        
        for long_type in self.display_config["long_text_types"]:
            if long_type in column_type:
                return True
        
        varchar_match = re.search(r'varchar\((\d+)\)', column_type)
        if varchar_match:
            varchar_length = int(varchar_match.group(1))
            if varchar_length > self.display_config["varchar_threshold"]:
                return True
        
        if sample_values:
            str_values = [v for v in sample_values if v is not None and isinstance(v, str)]
            if str_values:
                stripped_values, prefix, suffix = self._strip_common_affixes(str_values)
                if stripped_values and len(stripped_values) >= 3:
                    str_values = stripped_values
                
                avg_length = sum(len(str(v)) for v in str_values) / len(str_values)
                
                if avg_length > self.display_config["avg_length_threshold_unconditional"]:
                    return True
                
                has_description_keyword = any(
                    keyword in column_name_lower 
                    for keyword in self.display_config["description_keywords"]
                )
                if (avg_length > self.display_config["avg_length_threshold_with_keyword"] 
                    and has_description_keyword):
                    return True
        
        return False
    
    def _tokenize_column_name(self, column_name: str) -> List[str]:
        """
        将字段名按下划线或驼峰拆分为词元
        
        Args:
            column_name: 字段名
        
        Returns:
            词元列表
        """
        if not column_name or len(column_name) <= 1:
            return []
        
        column_lower = column_name.lower()
        
        tokens = []
        current_token = ""
        
        for i, char in enumerate(column_lower):
            if char == '_':
                if current_token:
                    tokens.append(current_token)
                    current_token = ""
            elif char.isupper() and current_token:
                tokens.append(current_token)
                current_token = char.lower()
            else:
                current_token += char
        
        if current_token:
            tokens.append(current_token)
        
        return tokens if tokens else [column_lower]
    
    def _check_implicit_numeric(self, sample_values: List) -> bool:
        """
        检测字符串字段是否隐式存储数字
        
        若样本中超过90%的非空值可以转换为数值，则返回True
        
        Args:
            sample_values: 样本值列表
        
        Returns:
            是否为隐式数字字符串
        """
        if not sample_values:
            return False
        
        non_null_values = [v for v in sample_values if v is not None]
        if not non_null_values:
            return False
        
        numeric_count = 0
        check_limit = min(100, len(non_null_values))
        
        numeric_pattern = re.compile(r'^[+-]?\d+(\.\d+)?$')
        
        for i in range(check_limit):
            v = str(non_null_values[i])
            if numeric_pattern.match(v):
                numeric_count += 1
            else:
                return False
        
        return numeric_count / check_limit >= 0.9
    
    def _calculate_filter_constraint_score(self, column: Dict, unique_count: Optional[int], 
                                            total_count: Optional[int]) -> float:
        """
        计算约束因子得分
        
        约束因子 = 基础分 × 选择性系数
        选择性系数 = min(2, (distinct_count / total_rows) * 10)
        
        Args:
            column: 列信息字典
            unique_count: 唯一值个数
            total_count: 总行数
        
        Returns:
            约束因子得分
        """
        base_score = 0
        
        if column.get("primary_key", False):
            base_score = CONSTRAINT_CONFIG["primary_key"]
        elif column.get("foreign_key", False):
            base_score = CONSTRAINT_CONFIG["foreign_key"]
        elif column.get("unique_key", False):
            base_score = CONSTRAINT_CONFIG["unique_key"]
        elif column.get("indexed", False):
            base_score = CONSTRAINT_CONFIG["index"]
        else:
            base_score = CONSTRAINT_CONFIG["no_index"]
        
        if not total_count or total_count == 0 or not unique_count:
            selectivity_coefficient = 0
        else:
            selectivity = unique_count / total_count
            selectivity_coefficient = min(2, selectivity * 10)
        
        return base_score * selectivity_coefficient
    
    def _calculate_filter_data_type_score(self, column_type: str, sample_values: List) -> float:
        """
        计算数据类型因子得分
        
        数据类型因子 = 基础类型分 × 性能系数 + 隐式转换惩罚
        
        Args:
            column_type: 列类型
            sample_values: 样本值列表
        
        Returns:
            数据类型因子得分
        """
        column_type_lower = column_type.lower()
        type_scores = FILTER_DATA_TYPE_CONFIG["type_scores"]
        
        base_score = 0
        is_string_type = False
        varchar_length = None
        
        for key, config in type_scores.items():
            if key == "short_string":
                varchar_match = re.search(r'varchar\((\d+)\)', column_type_lower)
                if varchar_match:
                    varchar_length = int(varchar_match.group(1))
                    if varchar_length <= config["max_length"]:
                        base_score = config["score"]
                        is_string_type = True
            elif key == "long_text":
                for t in config["types"]:
                    if t in column_type_lower:
                        base_score = config["score"]
                        is_string_type = True
                        break
            else:
                for t in config["types"]:
                    if t in column_type_lower:
                        base_score = config["score"]
                        break
        
        if base_score == 0:
            base_score = type_scores.get("other", {}).get("score", 0)
        
        performance_coef = FILTER_DATA_TYPE_CONFIG["performance_coefficient"]["other"]
        
        if any(t in column_type_lower for t in ["int", "bigint", "smallint", "tinyint", "decimal", "float", "double"]):
            performance_coef = FILTER_DATA_TYPE_CONFIG["performance_coefficient"]["numeric_datetime"]
        elif any(t in column_type_lower for t in ["date", "datetime", "timestamp", "time"]):
            performance_coef = FILTER_DATA_TYPE_CONFIG["performance_coefficient"]["numeric_datetime"]
        elif "enum" in column_type_lower or "set" in column_type_lower:
            performance_coef = FILTER_DATA_TYPE_CONFIG["performance_coefficient"]["enum"]
        
        score = base_score * performance_coef
        
        if is_string_type and base_score < 0 and sample_values:
            str_values = [v for v in sample_values if v is not None and isinstance(v, str)]
            if str_values:
                stripped_values, prefix, suffix = self._strip_common_affixes(str_values)
                if stripped_values and len(stripped_values) >= 3:
                    str_values = stripped_values
                avg_length = sum(len(v) for v in str_values) / len(str_values)
                if avg_length <= FILTER_DATA_TYPE_CONFIG["varchar_threshold"]:
                    score = 0
                    is_string_type = False
        
        implicit_penalty = 0
        if is_string_type and sample_values:
            if self._check_implicit_numeric(sample_values):
                implicit_penalty = FILTER_DATA_TYPE_CONFIG["implicit_numeric_penalty"]
        
        return score + implicit_penalty
    
    def _calculate_filter_cardinality_score(self, unique_count: Optional[int], 
                                             total_count: Optional[int], 
                                             column_name: str,
                                             tokens: List[str]) -> float:
        """
        计算基数因子得分
        
        基数因子 = 基数分 × 查询模式系数 × 详情惩罚系数
        
        Args:
            unique_count: 唯一值个数
            total_count: 总行数
            column_name: 列名
            tokens: 分词结果
        
        Returns:
            基数因子得分
        """
        if not total_count or total_count == 0 or not unique_count:
            return 0
        
        selectivity = unique_count / total_count
        
        thresholds = CARDINALITY_CONFIG["selectivity_thresholds"]
        scores = CARDINALITY_CONFIG["cardinality_scores"]
        
        if total_count < CARDINALITY_CONFIG["small_sample_threshold"]:
            high_threshold = CARDINALITY_CONFIG["small_sample_high_threshold"]
        else:
            high_threshold = thresholds["high"]
        
        if selectivity >= high_threshold:
            cardinality_score = scores["high"]
        elif selectivity >= thresholds["low"]:
            cardinality_score = selectivity * scores["medium_multiplier"]
        else:
            cardinality_score = selectivity * scores["low_multiplier"]
        
        query_mode_coefs = CARDINALITY_CONFIG["query_mode_coefficients"]
        column_name_lower = column_name.lower()
        
        max_coef = 1.0
        for mode, config in query_mode_coefs.items():
            for keyword in config["keywords"]:
                if keyword in column_name_lower:
                    max_coef = max(max_coef, config["coefficient"])
                    break
        
        has_detail_keyword = False
        detail_keywords = FILTER_KEYWORD_CONFIG["detail"]["keywords"]
        strong_detail_keywords = FILTER_KEYWORD_CONFIG["strong_detail"]["keywords"]
        
        for token in tokens:
            if token in detail_keywords or token in strong_detail_keywords:
                has_detail_keyword = True
                break
        
        has_exact_match = any(
            kw in column_name_lower 
            for kw in query_mode_coefs["exact_match"]["keywords"]
        )
        
        if has_detail_keyword and not has_exact_match:
            cardinality_score *= CARDINALITY_CONFIG["detail_penalty_coefficient"]
        
        return cardinality_score * max_coef
    
    def _calculate_filter_keyword_score(self, tokens: List[str]) -> float:
        """
        计算关键词匹配因子得分
        
        关键词匹配因子 = 各级别关键词得分累加 + 上下位词奖励
        得分上限+12，下限-12
        
        Args:
            tokens: 分词结果
        
        Returns:
            关键词匹配因子得分
        """
        if not tokens:
            return 0
        
        keyword_config = FILTER_KEYWORD_CONFIG
        synonyms = keyword_config["synonyms"]
        
        level1_keywords = keyword_config["level1_filter"]["keywords"]
        level2_keywords = keyword_config["level2_filter"]["keywords"]
        level3_keywords = keyword_config["level3_filter"]["keywords"]
        detail_keywords = keyword_config["detail"]["keywords"]
        strong_detail_keywords = keyword_config["strong_detail"]["keywords"]
        
        score = 0
        has_level1 = False
        has_level2_or_level3 = False
        
        for token in tokens:
            if token in level1_keywords:
                score += keyword_config["level1_filter"]["score"]
                has_level1 = True
            elif token in level2_keywords:
                score += keyword_config["level2_filter"]["score"]
                has_level2_or_level3 = True
            elif token in level3_keywords:
                score += keyword_config["level3_filter"]["score"]
                has_level2_or_level3 = True
            elif token in detail_keywords:
                score += keyword_config["detail"]["score"]
            elif token in strong_detail_keywords:
                score += keyword_config["strong_detail"]["score"]
            else:
                for syn_keyword, syn_values in synonyms.items():
                    if token in syn_values:
                        if syn_keyword in level1_keywords:
                            score += keyword_config["level1_filter"]["score"]
                            has_level1 = True
                        elif syn_keyword in level2_keywords:
                            score += keyword_config["level2_filter"]["score"]
                            has_level2_or_level3 = True
                        elif syn_keyword in level3_keywords:
                            score += keyword_config["level3_filter"]["score"]
                            has_level2_or_level3 = True
                        break
        
        if has_level1 and has_level2_or_level3:
            score += keyword_config["bonus_score"]
        
        max_score = keyword_config["score_limits"]["max"]
        min_score = keyword_config["score_limits"]["min"]
        
        return max(min_score, min(max_score, score))
    
    def _calculate_filter_null_penalty(self, null_count: Optional[int], 
                                        total_count: Optional[int],
                                        column: Dict) -> float:
        """
        计算空值率惩罚
        
        空值率惩罚 = 分段扣分 + 主键额外惩罚 + 可选标记减半
        
        Args:
            null_count: 空值个数
            total_count: 总行数
            column: 列信息字典
        
        Returns:
            空值率惩罚得分（负值）
        """
        if not total_count or total_count == 0:
            null_rate = 1.0
        else:
            null_rate = (null_count or 0) / total_count
        
        penalty_config = NULL_PENALTY_CONFIG["penalty_thresholds"]
        penalty = 0
        
        for threshold in penalty_config:
            if threshold["min"] < null_rate <= threshold["max"]:
                penalty = threshold["penalty"]
                break
        
        is_pk_or_fk = column.get("primary_key", False) or column.get("foreign_key", False)
        if is_pk_or_fk and null_count and null_count > 0:
            penalty = NULL_PENALTY_CONFIG["primary_key_penalty"]
        
        column_name_lower = column.get("name", "").lower()
        optional_keywords = NULL_PENALTY_CONFIG["optional_keywords"]
        has_optional_keyword = any(kw in column_name_lower for kw in optional_keywords)
        
        if has_optional_keyword and penalty < 0:
            penalty = int(penalty / 2)
        
        return float(penalty)
    
    def _calculate_filter_length_penalty(self, sample_values: List) -> float:
        """
        计算平均长度惩罚（仅字符串类型）
        
        平均长度惩罚 = min(10, 平均长度 / 100)
        
        Args:
            sample_values: 样本值列表
        
        Returns:
            平均长度惩罚得分（负值）
        """
        if not sample_values:
            return 0
        
        str_values = [v for v in sample_values if v is not None and isinstance(v, str)]
        if not str_values:
            return 0
        
        stripped_values, prefix, suffix = self._strip_common_affixes(str_values)
        if stripped_values and len(stripped_values) >= 3:
            str_values = stripped_values
        
        total_length = sum(len(v) for v in str_values)
        avg_length = total_length / len(str_values)
        
        config = FILTER_LENGTH_PENALTY_CONFIG
        penalty = min(config["max_penalty"], int(avg_length / 100))
        
        return float(-penalty)
    
    def _is_filter_column(self, column_name: str, column_type: str,
                         sample_values: List, unique_count: Optional[int], 
                         total_count: Optional[int],
                         null_count: Optional[int] = 0,
                         column: Dict = None) -> bool:
        """
        判断是否为筛选列（is_filter: true）
        
        综合评分 = 约束因子 + 数据类型因子 + 基数因子 + 关键词匹配因子 + 空值率惩罚 - 平均长度惩罚
        
        分类规则：
        - 筛选列：总分 ≥ 8
        - 详情列：总分 < 8 且满足详情条件
        
        Args:
            column_name: 列名
            column_type: 列类型
            sample_values: 样本值列表
            unique_count: 唯一值个数
            total_count: 总行数
            null_count: 空值个数
            column: 列完整信息
        
        Returns:
            是否为筛选列
        """
        if column is None:
            column = {"name": column_name, "type": column_type}
        
        tokens = self._tokenize_column_name(column_name)
        
        constraint_score = self._calculate_filter_constraint_score(column, unique_count, total_count)
        
        data_type_score = self._calculate_filter_data_type_score(column_type, sample_values)
        
        cardinality_score = self._calculate_filter_cardinality_score(
            unique_count, total_count, column_name, tokens
        )
        
        keyword_score = self._calculate_filter_keyword_score(tokens)
        
        null_penalty = self._calculate_filter_null_penalty(null_count, total_count, column)
        
        length_penalty = self._calculate_filter_length_penalty(sample_values)
        
        total_score = (
            constraint_score + 
            data_type_score + 
            cardinality_score + 
            keyword_score + 
            null_penalty - 
            length_penalty
        )
        
        return total_score >= FILTER_THRESHOLD["filter_threshold"]
    
    def _get_filter_column_detail(self, column_name: str, column_type: str,
                                   sample_values: List, unique_count: Optional[int], 
                                   total_count: Optional[int],
                                   null_count: Optional[int] = 0,
                                   column: Dict = None) -> Dict[str, Any]:
        """获取筛选列判断的详细得分信息"""
        if column is None:
            column = {"name": column_name, "type": column_type}
        
        tokens = self._tokenize_column_name(column_name)
        
        constraint_score = self._calculate_filter_constraint_score(column, unique_count, total_count)
        
        data_type_score = self._calculate_filter_data_type_score(column_type, sample_values)
        
        cardinality_score = self._calculate_filter_cardinality_score(
            unique_count, total_count, column_name, tokens
        )
        
        keyword_score = self._calculate_filter_keyword_score(tokens)
        
        null_penalty = self._calculate_filter_null_penalty(null_count, total_count, column)
        
        length_penalty = self._calculate_filter_length_penalty(sample_values)
        
        total_score = (
            constraint_score + 
            data_type_score + 
            cardinality_score + 
            keyword_score + 
            null_penalty - 
            length_penalty
        )
        
        threshold = FILTER_THRESHOLD["filter_threshold"]
        is_filter = total_score >= threshold
        
        property_value = "normal" if is_filter else "detail_only"
        
        return {
            "column_name": column_name,
            "column_type": column_type,
            "constraint_score": constraint_score,
            "data_type_score": data_type_score,
            "cardinality_score": cardinality_score,
            "keyword_score": keyword_score,
            "null_penalty": null_penalty,
            "length_penalty": length_penalty,
            "total_score": total_score,
            "threshold": threshold,
            "property": property_value,
            "unique_count": unique_count,
            "total_count": total_count,
            "null_count": null_count,
            "tokens": tokens
        }
    
    def _save_filter_detail_json(self, table_name: str, field_knowledge_list: List[Dict], 
                                  columns: List[Dict]) -> None:
        """保存筛选列判断的详细得分信息到JSON文件"""
        table_name_short = table_name.split(".")[-1] if "." in table_name else table_name
        
        details = []
        for column in columns:
            column_name = column.get("name", "")
            column_type_raw = str(column.get("type", ""))
            column_type = self._clean_column_type(column_type_raw)
            sample_values = column.get("sample_values", [])
            unique_count = column.get("unique_count")
            total_count = column.get("total_count")
            null_count = column.get("null_count", 0)
            
            detail = self._get_filter_column_detail(
                column_name, column_type, sample_values,
                unique_count, total_count, null_count, column
            )
            details.append(detail)
        
        output_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "output")
        os.makedirs(output_dir, exist_ok=True)
        
        output_path = os.path.join(output_dir, f"{table_name_short}_is_filter_detail.json")
        
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(details, f, ensure_ascii=False, indent=2)
    
    def generate_yaml(self, output_path: str = None) -> str:
        """
        生成YAML格式的知识文件
        
        Args:
            output_path: 输出文件路径（可选）
        
        Returns:
            YAML格式的字符串
        """
        knowledge = self.generate_knowledge()
        
        yaml_content=convert_knowledge_to_yaml(knowledge)
                
        yaml_str = yaml.dump(yaml_content, allow_unicode=True, default_flow_style=False, sort_keys=False)
        
        if output_path:
            with open(output_path, 'w', encoding='utf-8') as f:
                f.write(yaml_str)
        
        return yaml_str
    
    def generate_json(self, output_path: str = None) -> str:
        """
        生成JSON格式的知识文件
        
        Args:
            output_path: 输出文件路径（可选）
        
        Returns:
            JSON格式的字符串
        """
        knowledge = self.generate_knowledge()
        
        Log.log_info(f"开始生成JSON知识文件，表数量: {knowledge}")
        for table_name, table_data in knowledge.get("tables", {}).items():
            fields = table_data.get("fields", [])
            for field in fields:
                ai_context = field.get("ai_context", {})
                col_name = field.get("name", "")
                if not ai_context.get("ai_name"):
                    ai_context["ai_name"] = col_name
                if ai_context.get("ai_type") == "enum":
                    if col_name and col_name in self._enum_columns:
                        enum_info = self._enum_columns[col_name]
                        if enum_info.get("values"):
                            ai_context["value_list"] = list(enum_info["values"])
        
        json_str = json.dumps(knowledge, ensure_ascii=False, indent=2)
        
        if output_path:
            with open(output_path, 'w', encoding='utf-8') as f:
                f.write(json_str)
        
        return json_str
    
    def enrich_from_database(self, db_url: str, sample_size: int = None):
        """
        从数据库获取样本数据以进行更准确的分析
        
        Args:
            db_url: 数据库连接URL
            sample_size: 采样大小
        """
        if sample_size is None:
            sample_size = SAMPLE_CONFIG.get("default_sample_size", 2000)
        
        from sqlalchemy import create_engine, text
        
        engine = create_engine(db_url)
        
        for table_name in self.tables.keys():
            table_name_short = table_name.split(".")[-1] if "." in table_name else table_name
            
            try:
                query = f"SELECT * FROM {table_name_short} ORDER BY RAND() LIMIT {sample_size}"
                with engine.connect() as conn:
                    result = conn.execute(text(query))
                    rows = result.fetchall()
                    
                    columns = result.keys()
                    columns_map = {col: idx for idx, col in enumerate(columns)}
                    
                    for column in self.tables[table_name].get("columns", []):
                        col_name = column["name"]
                        column_type_raw = column.get("type", "varchar(255)")
                        column_type = self._clean_column_type(column_type_raw)
                        
                        if col_name not in columns_map:
                            continue
                        
                        col_idx = columns_map[col_name]
                        sample_values = [row[col_idx] for row in rows if row[col_idx] is not None]
                        null_count = sum(1 for row in rows if row[col_idx] is None)
                        
                        column["sample_values"] = sample_values[:10]
                        column["unique_count"] = len(set(sample_values)) if sample_values else 0
                        column["total_count"] = len(sample_values)
                        column["null_count"] = null_count
                        
                        enum_result = self._detect_enum(
                            col_name, column_type, 
                            column.get("sample_values", []),
                            column.get("unique_count"),
                            column.get("total_count")
                        )
                        
                        if enum_result:
                            if col_name not in self._enum_columns:
                                self._enum_columns[col_name] = {
                                    "table_name": None,
                                    "column_name": col_name,
                                    "column_type": column_type,
                                    "values": enum_result["values"]
                                }
                    
                    self.tables[table_name]["row_count"] = len(rows)
                    
            except Exception as e:
                continue
            
            table_columns = {col["name"] for col in self.tables[table_name].get("columns", [])}
            
            for col_name, enum_info in self._enum_columns.items():
                if enum_info.get("table_name") is None and col_name in table_columns:
                    try:
                        safe_col_name = f"`{col_name}`" if '`' in col_name else col_name
                        distinct_query = f"SELECT DISTINCT {safe_col_name} FROM {table_name_short} WHERE {safe_col_name} IS NOT NULL"
                        with engine.connect() as conn:
                            result = conn.execute(text(distinct_query))
                            distinct_values = [row[0] for row in result.fetchall()]
                            str_values = [str(v) for v in distinct_values[:50]]
                            
                            enum_info["table_name"] = table_name_short
                            enum_info["values"] = str_values
                            enum_info["distinct_count"] = len(distinct_values)
                    except Exception:
                        continue
        
        engine.dispose()

def convert_knowledge_to_yaml(knowledge):

        model_name=knowledge.get("name", "")
        model_ai_context=knowledge.get("ai_context", {})
        
        if "ai_name" in model_ai_context:
            model_ai_name=model_ai_context["ai_name"]
        else:
            return {}
            
        yaml_content = {
            "version": "0.0.1",
            "semantic_model": {"name": model_name,
                                "description": knowledge.get("description", ""),
                                "ai_context": {
                                    "instructions": f"Use this semantic model to handle data queries and analysis related to {model_ai_name}."
                                },
                                "datasets": [],
                                "relationships":[],
                                "metrics":[],
                                "terms":[],
                                "rules":[]
                              }
        }
        
        for table_name, table_data in knowledge.get("tables", {}).items():
            table_description = table_data.get("description", '')
            if table_description is None:
                table_description=''
                
            table_ai_context = table_data.get("ai_context", {})
            
            fields = table_data.get("fields", [])
            for field in fields:
                ai_context = field.get("ai_context", {})
                if ai_context.get("ai_type") == "enum":
                    if ai_context.get("property") != "dimension":
                        ai_context["property"] = "dimension"
                    
                    '''value_list should be in knowledge, no need acces enum_columns
                    col_name = field.get("name")
                    if col_name and col_name in enum_columns:
                        enum_info = enum_columns[col_name]
                        if enum_info.get("values"):
                            ai_context["value_list"] = list(enum_info["values"])
                    '''
                if field.get("description") is None:
                    field["description"]=''
                    
            table_name_short = table_name.split(".")[-1] if "." in table_name else table_name
            
            table_entry = {
                "name": table_name_short,
                "source": table_name,
                "description": table_description,
                "ai_context": table_ai_context,
                "fields": fields
            }
            
            yaml_content["semantic_model"]["datasets"].append(table_entry)
        
        relationships=knowledge.get("relationships", {})
        for rel_name, rel_data in relationships.items():
            
            if "from" in rel_data and "from_columns" in rel_data and "to" in rel_data and "to_columns" in rel_data:
                relationship_entry = {
                    "name": rel_name,
                    "from_table": rel_data["from"],
                    "to_table": rel_data["to"],
                    "from_columns": rel_data["from_columns"],
                    "to_columns": rel_data["to_columns"]
                }
                yaml_content["semantic_model"]["relationships"].append(relationship_entry)
        
        terms=knowledge.get("terms", [])
        for term in terms:
            '''
            term_entry={"term":term}
            if "synonym" in term:
                term_entry["synonym"]=term["synonym"]
            if "scope" in term:
                term_entry["scope"]=term["scope"]
            if "scope" in term:
                term_entry["scope"]=term["scope"]
            '''
                
            yaml_content["semantic_model"]["terms"].append(term)
        
        rules=knowledge.get("rules", [])
        for rule in rules:
            rule_entry={}
            
            if "name" in rule:
                rule_entry["name"]=rule["name"]
            if "description" in rule:
                rule_entry["description"]=rule["description"]
            if "definition" in rule:
                rule_entry["definition"]=rule["definition"]
                
            yaml_content["semantic_model"]["rules"].append(rule_entry)
        
        return yaml_content
        
        
def generate_database_knowledge(data: Dict[str, Any], output_format: str = "yaml", 
                                output_path: str = None, db_url: str = None) -> str:
    """
    生成数据库知识的便捷函数
    
    Args:
        data: 数据源JSON数据
        output_format: 输出格式 ("yaml" 或 "json")
        output_path: 输出文件路径（可选）
        db_url: 数据库连接URL（可选，用于获取样本数据）
    
    Returns:
        知识文件的字符串内容
    """
    generator = DatabaseKnowledgeGenerator(data, db_url)
    
    if db_url:
        generator.enrich_from_database(db_url)
    
    if output_format == "yaml":
        return generator.generate_yaml(output_path)
    else:
        return generator.generate_json(output_path)
