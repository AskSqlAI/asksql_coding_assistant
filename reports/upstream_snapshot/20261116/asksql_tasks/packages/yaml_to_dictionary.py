#!/usr/bin/env python3
"""
YAML 语义模型到 AskSQL 数据字典转换工具

将 OSI 标准的语义模型 YAML 文件转换为 AskSQL 项目的数据字典架构。
基于 SQLDictionary.py 的全局变量结构进行转换。

Author: AI Assistant
Date: 2026-03-12
"""

import yaml
import json
import re
import random
from datetime import datetime
from typing import Dict, List, Any, Optional
import os
import sys

from asksql_tasks.packages import Log
from asksql_tasks.packages.BasicFunction import reverse_pattern
from asksql_tasks.packages.SQLDictionary import reset_table_phrase_status
from asksql_tasks.packages.SQLDictionary import sort_table_phrase_by_length
from asksql_tasks.packages.SQLDictionary import reverse_phrase_re_to_phrase

from asksql_tasks.packages.SQLDictionary import get_customer_subjects
from asksql_tasks.packages.SQLDictionary import get_tables
from asksql_tasks.packages.SQLDictionary import get_columns
from asksql_tasks.packages.SQLDictionary import get_table_joins
from asksql_tasks.packages.SQLDictionary import get_table_phrases
from asksql_tasks.packages.SQLDictionary import get_customer_synonyms
from asksql_tasks.packages.SQLDictionary import get_column_from_table
from asksql_tasks.packages.SQLDictionary import get_customer_prompts
from asksql_tasks.packages.SQLDictionary import getCommentForObject

from asksql_tasks.packages.lookup import get_column_lookup_option

class YAMLToDictionaryConverter:
    """YAML 语义模型到 AskSQL 数据字典转换器"""
    
    def __init__(self, customer_id: int, language: str="chinese"):
        """
        初始化转换器
        
        Args:
            customer_id: 客户ID
            language: language（可选，不传则为 chinese)
        """
        self.customer_id = customer_id
        self.language = language.lower()
        
        self.dictionary_global = {}
    
    def load_yaml_file(self, yaml_file_path: str) -> Dict[str, Any]:
        """
        加载 YAML 文件
        
        Args:
            yaml_file_path: YAML 文件路径
            
        Returns:
            Dict: 解析后的 YAML 数据
        """
        try:
            # 检查文件是否存在
            if not os.path.exists(yaml_file_path):
                Log.log_error(f"YAML 文件不存在: {yaml_file_path}")
                return None
            
            # 检查文件大小
            file_size = os.path.getsize(yaml_file_path)
            Log.log_info(f"YAML 文件大小: {file_size} 字节")
            
            if file_size == 0:
                Log.log_error(f"YAML 文件为空: {yaml_file_path}")
                return None
            
            # 尝试不同编码方式读取文件
            encodings = ['utf-8', 'utf-8-sig', 'gbk', 'gb2312']
            
            for encoding in encodings:
                try:
                    with open(yaml_file_path, 'r', encoding=encoding) as file:
                        file_content = file.read()
                        
                    # 检查文件内容是否为空
                    if not file_content.strip():
                        Log.log_error(f"YAML 文件内容为空: {yaml_file_path}")
                        return None
                    
                    # 尝试解析 YAML
                    yaml_data = yaml.safe_load(file_content)
                    
                    Log.log_info(f"成功加载 YAML 文件 (编码: {encoding}): {yaml_file_path}")
                    
                    # 检查解析结果
                    if yaml_data is None:
                        Log.log_warning(f"YAML 解析结果为 None，可能是空文件或无效格式")
                        # 记录文件内容前200字符用于调试
                        Log.log_info(f"文件内容前200字符: {file_content[:200]}")
                    
                    return yaml_data
                    
                except UnicodeDecodeError:
                    Log.log_info(f"编码 {encoding} 失败，尝试下一个编码")
                    continue
                except yaml.YAMLError as e:
                    Log.log_error(f"YAML 解析错误 (编码: {encoding}): {str(e)}")
                    # 记录错误位置附近的文件内容
                    if hasattr(e, 'problem_mark'):
                        mark = e.problem_mark
                        Log.log_info(f"YAML 错误位置: 行 {mark.line+1}, 列 {mark.column+1}")
                        # 读取错误行附近的上下文
                        lines = file_content.split('\n')
                        start_line = max(0, mark.line - 2)
                        end_line = min(len(lines), mark.line + 3)
                        context = '\n'.join(lines[start_line:end_line])
                        Log.log_info(f"错误上下文:\n{context}")
                    return None
                except Exception as e:
                    Log.log_error(f"加载 YAML 文件失败 (编码: {encoding}): {str(e)}")
                    continue
            
            Log.log_error(f"所有编码方式都失败，无法读取 YAML 文件: {yaml_file_path}")
            return None
            
        except Exception as e:
            Log.log_error(f"加载 YAML 文件过程中发生未知错误: {str(e)}")
            return None
    
    def convert_semantic_model(self, yaml_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        转换语义模型到 AskSQL 数据字典
        
        Args:
            yaml_data: YAML 数据
            
        Returns:
            Dict: 转换后的数据字典结构
        """
        
        Log.log_info("开始转换语义模型到数据字典")
        
        # 初始化客户级别的字典
        if self.customer_id not in self.dictionary_global:
            self.dictionary_global[self.customer_id] = {}
        
        customer_dict = self.dictionary_global[self.customer_id]
        
        if 'subject' not in customer_dict:
            customer_dict['subject'] = {}
            
        # 初始化表字典 - 使用与数据字典一致的键名称
        if 'table' not in customer_dict:
            customer_dict['table'] = {}
        
        # 初始化列字典 - 使用与数据字典一致的键名称
        if 'column' not in customer_dict:
            customer_dict['column'] = {}
            
        if 'join' not in customer_dict:
            customer_dict['join'] = {}
        
        if 'synonym' not in customer_dict:
            customer_dict['synonym'] = {}
            
        if 'table_phrase' not in customer_dict:
            customer_dict['table_phrase'] = {}
        
        if 'base_phrase' not in customer_dict:
            customer_dict['base_phrase'] = {}
            
        if 'prompt' not in customer_dict:
            customer_dict['prompt'] = []
        
        if 'phrase_join' not in customer_dict:
            customer_dict['phrase_join'] = {}
            
        if 'join' not in customer_dict:
            customer_dict['join'] = {}   
        
        
        # 提取语义模型信息
        model = yaml_data.get('semantic_model', {})
       
        print(model)
        exit(0)
        
        if model:
            model_name = model.get('name', 'unknown_model')
            model_description = model.get('description', '')
            
            Log.log_info(f"处理语义模型: {model_name}")
            
            subject_id=self.customer_id
            
            # 转换数据集（表）
            subject_tables=self._convert_datasets(model.get('datasets', []), customer_dict, subject_id)
            #add tables to subject
            if len(subject_tables)>0:
                table_group_name="subject_"+str(subject_id)
                customer_dict['subject'][subject_id]={"name":model_name, "short_desc":model_description, "table_group_name":table_group_name, "table_group_table":subject_tables, "status":5, "data_source_id":None, "database_name":None}

                # 转换关系（连接）
                self._convert_relationships(model.get('relationships', []), customer_dict, subject_id)

                # 转换业务逻辑
                self._convert_business_rule(model.get('rules', []), customer_dict, subject_id)

                # 转换知识库（terms）
                self._convert_knowledges(model.get('terms', []), customer_dict, subject_id)

                self._set_base_phrase(customer_dict)
                
        #print(customer_dict)
        
        # post-process on table phrases
        table_phrases=customer_dict['table_phrase']
        table_phrases=reset_table_phrase_status(table_phrases)
        sorted_table_phrases = sort_table_phrase_by_length(table_phrases)
        customer_dict['sorted_table_phrase'] = sorted_table_phrases
        
        #print(customer_dict)
        
        Log.log_info("语义模型转换完成")
        return customer_dict
        
        #return {'dictionary_global': self.dictionary_global}
    
    def _convert_datasets(self, datasets: List[Dict], customer_dict: Dict, subject_id: int):
        """转换数据集（表）信息"""
        
        table_id=self.customer_id*1000
        subject_tables=[]
        
        for dataset in datasets:
            table_name = dataset.get('name', '')
            table_description = dataset.get('description', '')
            table_source = dataset.get('source', '')
            
            table_id=table_id+1
            
            
            # 提取数据库名称前缀（source字段以点分隔的第一个元素）
            db_prefix = ''
            if table_source and '.' in table_source:
                db_prefix = table_source.split('.')[0] + '.'
            
            # 添加数据库前缀的表名
            prefixed_table_name = db_prefix + table_name
            
            subject_tables.append(prefixed_table_name)
            
            #print(dataset)
            # 转换表信息 - 使用与数据字典一致的字段名称
            ai_context = dataset.get('ai_context', {})
            
            #print(ai_context)
            
            table_ai_name = ai_context.get('ai_name', table_description)  # 优先使用 ai_name，否则使用 description
            table_weight = ai_context.get('weight', 3)  # default is 
            
            table_info = {
                'id': table_id,
                'comment': table_ai_name,
                'priority': table_weight,
                'note': table_description,
                'alias': None,
                'use_view': False
            }
            
            #print(table_info)
            #exit(0)
            
            customer_dict['table'][prefixed_table_name] = table_info
            
            # 转换表同义词 - 使用与数据字典一致的格式
            ai_context = dataset.get('ai_context', {})
            synonyms = ai_context.get('synonyms', [])

            for synonym in synonyms:
                if synonym: # the effective_scope for table is subject
                    customer_dict['synonym'][str(subject_id)+"."+synonym] = {
                        'id': None,
                        'synonym': table_ai_name,
                        'id_type': 'synonym'
                    }
                    
            #add table ai name to table phrase
            if table_ai_name:
                customer_dict['table_phrase'][table_ai_name] = {
                        'type': 'table_name',
                        'status': 30,
                        'desc': f"select * from {table_name}",
                        'id': table_id,
                        'id_type': 'table'
                    }
            
            # 转换字段（列）
            fields = dataset.get('fields', [])
            self._convert_fields(fields, prefixed_table_name, table_ai_name, subject_id, table_id, customer_dict)
    
        return subject_tables
        
        
    def _convert_fields(self, fields: List[Dict], table_name: str, table_ai_name: str, subject_id: int, table_id: int, customer_dict: Dict):
        """转换字段（列）信息"""
        
        column_id=table_id*1000
        for field in fields:
            column_name = field.get('name', '')
            column_description = field.get('description', '')
            
            column_id=column_id+1
            
            data_type = field.get('type', None)
            
            # 处理数值格式信息
            num_format = field.get('num_format', {})
            num = None
            num_decimal = num_format.get('num_decimal')
            num_level = num_format.get('num_level')
            unit = num_format.get('unit')
            is_percent = 1 if field.get('ai_context', {}).get('ai_type') == 'ratio' else 0
            
            # 转换列信息 - 使用与数据字典一致的字段名称
            ai_context = field.get('ai_context', {})
            
            #print(ai_context)
            
            column_ai_name = ai_context.get('ai_name', column_description)
            column_ai_type = ai_context.get('ai_type', None)
            is_default = ai_context.get('is_default', False)
            column_property = field.get('property', None)

            column_comment = f"{table_ai_name}.{column_ai_name}" if table_ai_name and column_ai_name else ''

            column_info = {
                'id': column_id,
                'table_id': table_id,
                'type': data_type.upper() if data_type else 'TEXT',
                'comment': column_comment,
                'table_name': table_name,
                'alias': None,
                'note': column_description,
                'is_priority': 1 if is_default else 0,
                'filter_rule': None,
                'expression': None,
                'num': num,
                'num_decimal': num_decimal,
                'num_level': num_level,
                'unit': unit,
                'is_percent': is_percent,
                'status': 10,
                'is_detail': 1 if column_property=='detail_only' else 0,
                'is_thousands_sep': 0,
                'format': column_ai_type
            }
            
            # 使用与数据字典一致的键格式：table_name.column_name
            column_key = f"{table_name}.{column_name}"
            customer_dict['column'][column_key] = column_info
            
            # 转换字段同义词 - 使用与数据字典一致的格式
            ai_context = field.get('ai_context', {})
            synonyms = ai_context.get('synonyms', [])

            if table_ai_name:  
                #column synonym on table level
                for synonym in synonyms:
                    if synonym:
                        customer_dict['synonym'][table_ai_name+"."+synonym] = {
                            'id': None,
                            'synonym': column_ai_name,
                            'id_type': 'synonym'
                        }
            
                if column_ai_name:
                    #add column ai name to table phrases
                    lookup_key = f"{table_ai_name}.{column_ai_name}"
                    customer_dict['table_phrase'][lookup_key] = {
                        'type': 'column_name',
                        'status': 20,
                        'desc': f"select {column_name} from {table_name}",
                        'column_id': column_info['id'],
                        'column_type': 'column'
                    }
            
                    # 处理枚举值列表（value_list）到 lookup_value 的映射
                    ai_context = field.get('ai_context', {})
                    value_list = ai_context.get('value_list', [])
                    
                    if value_list: #add lookup values to table phrases
                        for value in value_list:
                            lookup_key = f"{table_ai_name}.{column_ai_name}.{value}"
                            customer_dict['table_phrase'][lookup_key] = {
                                'type': 'lookup',
                                'status': 10,
                                'desc': f"select {column_name} from {table_name} where {column_name}='{value}'",
                                'id': column_id,
                                'id_type': 'column'
                            }
    
    
    def _convert_relationships(self, relationships: List[Dict], customer_dict: Dict, subject_id: int):
        """转换关系（连接）信息"""
        
        if not relationships:
            return
        
        #print(relationships)
        
        join_id=subject_id*1000
        joins=customer_dict['phrase_join']
        
        for relationship in relationships:
            name = relationship.get('name', '')
            from_table = relationship.get('from', '')
            to_table = relationship.get('to', '')
            from_columns = relationship.get('from_columns', [])
            to_columns = relationship.get('to_columns', [])
            join_operator = relationship.get('join_operator', 'JOIN')
            
            if from_table and to_table and from_columns and to_columns:
                if len(from_columns)==len(to_columns):
                    join_id=join_id+1
                    
                    name=from_table.lower()+" join "+to_table.lower()
                    on_exp=""
                    for i in range(len(from_columns)):
                        if len(on_exp)==0:
                            on_exp=from_columns[i]+" = "+to_columns[i]
                        else:
                            on_exp=on_exp+" AND "+from_columns[i]+" = "+to_columns[i]
                            
                    sql=f"SELECT * FROM {from_table} {join_operator} {to_table} ON {on_exp}"
                
                    joins[name] = {'id':join_id, 'join': sql} 
        
    
    def _convert_knowledges(self, terms: List[Dict], customer_dict: Dict, subject_id: int):
        """转换知识库（terms）到 knowledges 结构"""
        
        if not terms:
            return
        
        phrase_id=subject_id*1000
        
        for term_info in terms:
            term = term_info.get('term', '')
            synonyms = term_info.get('synonyms', [])
            desc = term_info.get('description', '')
            scope = term_info.get('scope', '')
            weight = term_info.get('weight', 1)
            
            if scope is None:
                scope=''
                
            phrase_id=phrase_id+1
             
            if term:
                if len(synonyms)>0:
                    for synonym in synonyms:
                        if synonym: # the effective_scope for table is subject
                            if len(scope)>0:
                                synonym= scope+"."+synonym
                            
                            customer_dict['synonym'][synonym] = {
                                'id': None,
                                'synonym': term,
                                'id_type': 'synonym'
                            }
                    
                # 处理正则表达式短语（包含 | 或 ! 的短语）
                else:
                    if "|" in term:  #or "!" in phrase:
                    # 使用与 SQLDictionary 一致的短语拆分算法
                        phrase_list, desc_list = reverse_phrase_re_to_phrase(term, desc)
                    else:
                        phrase_list = [term]
                        desc_list = [desc]
                    
                    #print(phrase_list)
                    #print(desc_list)
                    
                    for i in range(len(phrase_list)):
                        phrase = phrase_list[i]
                        phrase_desc = desc_list[i]
                        
                        phrase_id=phrase_id+1
                        
                        if len(scope)>0 :
                            phrase= scope+"."+phrase
                        
                        customer_dict['table_phrase'][phrase] = {
                                'id': phrase_id,
                                'type': 'phrase',
                                'status': weight*10,
                                'desc': phrase_desc,
                                'type': 'phrase'
                        }
    
    def _convert_business_rule(self, rules: Dict, customer_dict: Dict, subject_id: int):
        """转换业务逻辑"""
        
        if not rules:
            return
        
        rule_id=subject_id*1000
        
        for rule_info in rules:
            rule = rule_info.get('rule', '')
            name = rule_info.get('name')
            description = rule_info.get('description')
            #name = rule_info.get('name')
    
            if rule:
                customer_dict['prompt'].append({'id':rule_id, 'name':name, 'description':description, 'definition':rule, 'subject_id':subject_id})
    
    def _set_base_phrase(self, customer_dict):
        base_phrases=customer_dict['base_phrase']
        if self.language=='chinese':
            base_phrases['同比']="Please calculate the count of each year year_count using WITH statement first. Then use the year_count and the formula: (this_year_number-last_year_Number)/last_year_number*100. Please DO NOT use LAG function"
            base_phrases['环比']="Month-over-Month (MoM), Quarter-over-Quarter (QoQ), or Day-over-Day (DoD) comparisons, depending on the time period specified by question. It measures the relative change between the current period and the immediately preceding period of the same length. Please identify the time period (dod, mom or qoq) from question first, then calculate the value of current period (current_value) and the value of previous period using WITH statement. Finally use the formula: (current_value-previous_value)/previous_value*100 to calculate result. Please DO NOT use LAG function."
        
        
    def print_summary(self, customer_id: int = None):
        """打印转换摘要"""
        
        # 使用传入的 customer_id 或默认的 self.customer_id
        target_customer_id = customer_id if customer_id is not None else self.customer_id
        
        if target_customer_id not in self.dictionary_global:
            Log.log_warning("没有找到转换数据")
            return
        
        customer_dict = self.dictionary_global[target_customer_id]
        
        table_count = len(customer_dict.get('table', {}))
        column_count = len(customer_dict.get('column', {}))
        synonym_count = len(customer_dict.get('synonym', {}))
        phrase_count = len(customer_dict.get('table_phrase', {}))
        join_count = len(customer_dict.get('phrase_join', {}))
        rule_count = len(customer_dict.get('prompt', []))
        
        Log.log_info("=== 转换摘要 ===")
        #Log.log_info(f"客户ID: {target_customer_id}")
        Log.log_info(f"表数量: {table_count}")
        Log.log_info(f"列数量: {column_count}")
        Log.log_info(f"同义词数量: {synonym_count}")
        Log.log_info(f"短语数量: {phrase_count}")
        Log.log_info(f"join数量: {join_count}")
        Log.log_info(f"rule数量: {rule_count}")
        
        # 打印表列表
        if table_count > 0:
            Log.log_info("\n表列表:")
            for table_name, table_info in customer_dict.get('table', {}).items():
                Log.log_info(f"  - {table_name}: {table_info.get('comment', '')}")

def convert_dd_to_yaml(customer_id, subject_id):

    yaml_data={}
    
    subjects=get_customer_subjects(customer_id)
    #print(subjects)
    
    if subject_id in subjects:
        subject=subjects[subject_id]
        
        if subject['table_group_name']:
            yaml_data['name']=subject['table_group_name']
        else:
            yaml_data['name']=subject['name']
            
        yaml_data['description']=subject['short_desc']
        yaml_data['ai_context']={'ai_name':subject['name']}
        
        #Add tables/columns
        yaml_data['tables']={}
        
        subject_tables=subject['table_group_table']
        tables=get_tables(customer_id)
        columns=get_columns(customer_id)
        
        for table_name in subject_tables:
            table_detail=tables[table_name]
            
            table_alias=table_detail['alias']
            if table_alias:
                table_synonyms=table_alias.split("|")
            else:
                 table_synonyms=[]
                 
            table_ai_context={'ai_name': table_detail['comment'], 'weight': table_detail['priority'], 'synonyms': table_synonyms, 'default_datetime_field': ''}
            table_note=table_detail.get('note')
            if table_note is not None and str(table_note).strip()!='':
                table_ai_context['note']=table_note

            table={'name': table_name}
            table_description=table_detail.get('description')
            if table_description is not None and str(table_description).strip()!='':
                table['description']=table_description
            table['ai_context']=table_ai_context
        
            #colums
            table['fields']=[]
            table_columns=get_column_from_table(customer_id, table_name)
            for column_name in table_columns:
                column_detail=columns[column_name]
                
                if column_detail['is_priority']==1 and column_detail['type'] in ['DATE', 'TIME']:
                   table['ai_context']['default_datetime_field']=column_name 
                
                #add ai_context
                column_ai_text={'ai_name': column_detail['comment'], 'property': 'normal'}
                
                if column_detail['format']:
                    column_ai_text['ai_type']=column_detail['format']
                    if column_detail['format']=="money":
                        column_ai_text['property']="measure"
                        
                if column_detail['is_detail']==1:
                    column_ai_text['property']="detail_only"
                if column_detail['is_percent']==1:
                    column_ai_text['ai_type']='ratio'
                
                #add lookup
                lookup_values=get_column_lookup_option(customer_id, column_name)
                if lookup_values:
                    column_ai_text['ai_type']='enum'
                    column_ai_text['value_list']=lookup_values
                    column_ai_text['property']="dimension"
                
                #add num_format
                num_format={}
                for c in ["unit", "num_level", "num_decimal"]:
                    if c in column_detail and column_detail[c]:
                        num_format[c]=column_detail[c]
                
                column_note=column_detail.get('note')
                if column_note is not None and str(column_note).strip()!='':
                    column_ai_text['note']=column_note

                column={'name': column_name, 'type': column_detail['type']}
                column_description=column_detail.get('description')
                if column_description is not None and str(column_description).strip()!='':
                    column['description']=column_description
                column['ai_context']=column_ai_text
                    
                if num_format:
                    column['num_format']=num_format
            
                table['fields'].append(column)
            
            yaml_data['tables'][table_name]=table
        
        #add joins
        yaml_data['relationships']={}
        joins=get_table_joins(customer_id)
        
        for table_name, join_class in joins.items():
            if table_name in subject_tables:
                join_list=join_class.getJoinList()
                
                #print(join_list)
                
                for join in join_list:
                    op=join[0]
                    table2_name=join[1].strip()
                    exp=join[2].strip().lower()
                    weight=join[3]
                    
                    #print(exp)
                    
                    join_name=f"{table_name} to {table2_name}"
                    
                    if join_name not in yaml_data['relationships'] and table2_name+" to "+table_name not in yaml_data['relationships']:
                    
                        from_columns=[]
                        to_columns=[]
                        
                        cond_list=exp.split(" and ")
                        for cond in cond_list:
                            cols=cond.split("=")
                            for col in cols:
                                col_name=col.strip().lower()
                                if col_name.startswith(table_name.lower()+"."):
                                   col_name=col.strip()[len(table_name)+1:].strip() #remove table_name
                                   from_columns.append(col_name)
                                elif col_name.startswith(table2_name.lower()+"."):
                                   col_name=col.strip()[len(table2_name)+1:].strip() #remove table_name
                                   to_columns.append(col_name)
                                   
                        if op.endswith("11") or op.endswith("1N") or op.endswith("N1"):
                            op=op[:-2]
                        
                        join_yaml={'from':table_name, 'to':table2_name, "from_columns":from_columns, "to_columns":to_columns, "join_operator":op.lower()}
                        #print(join_yaml)
                        #exit(0)
                        
                        yaml_data['relationships'][join_name]=join_yaml
        
        #print(yaml_data['relationships'])
        #exit(0)
        
        #add synonyms
        yaml_data['terms']=[]
        synonyms=get_customer_synonyms(customer_id)
        #synonyms[word]={"id":id, "synonym":synonym, 'id_type':'synonym'}
        for word, synonym in synonyms.items():
            if "." in word: #subject or table phrase
                parts=word.split(".")
                if parts[0].isdigit():
                    s_id=int(parts[0])
                    if s_id == subject_id:
                        word=parts[1]
                        yaml_data['terms'].append({"term":word, "synonym":synonym['synonym']})
            else:
                yaml_data['terms'].append({"term":word, "synonym":synonym['synonym']})
                
        #add knowledges
        table_phrases=get_table_phrases(customer_id)
        #phrase_detail={'id':phrase_id, 'type':'phrase','status':status, 'desc':desc, 'id_type':"phrase"}
        subject_table_ai_names=[getCommentForObject(customer_id, table_name) for table_name in subject_tables]
        #print(subject_table_ai_names)
        #exit(0)
        
        for phrase, phrase_detail in table_phrases.items():
            if phrase_detail['type']=='phrase':
                this_subject=True
                if "." in phrase: #subject or table phrase
                    parts=phrase.split(".")
                    if parts[0].isdigit():
                        s_id=int(parts[0])
                        if s_id != subject_id: 
                            this_subject=False
                        else:
                            phrase=parts[1]
                    else:
                        #table_name=mapCommentToObject(customer_id, parts[0])
                        if table_name is None or table_name not in subject_table_ai_names:
                             this_subject=False
               
                if this_subject:
                    phrase_desc=phrase_detail['desc']
                    yaml_data['terms'].append({"term":phrase, "description":phrase_desc})
                
        #add rule/prompt
        yaml_data['rules']=[]
        rules=get_customer_prompts(customer_id)
                
        for p in rules:
            if p["subject_id"] is None or p["subject_id"]==subject_id:
                rule={}
                if "name" in p:
                    rule["name"]=p["name"]
                if "description" in p:
                    rule["description"]=p["description"]
                if "definition" in p:
                    rule["definition"]=p["definition"]
                
                yaml_data['rules'].append(rule)
        
        #yaml_data['metrics']={}
        
    return yaml_data