"""Behavioral comparisons against independently loaded upstream source snapshots."""
import ast
from copy import deepcopy
from pathlib import Path
import re
import unittest
from unittest.mock import patch
import typing
from sql_coder.extraction import defaults,helpers
from sql_coder.extraction.knowledge import DatabaseKnowledgeGenerator
from sql_coder.extraction.dd_export import DictionarySnapshot,convert_dd_to_yaml,render_knowledge
import test_semantic_extraction_20261116 as fixtures
from sql_coder.extraction.data_source import DatabaseReader

ROOT=Path(__file__).resolve().parent
SNAP=ROOT/'upstream_snapshot/20261116'
def source_node(file,name,kind=ast.FunctionDef):
    tree=ast.parse(file.read_text(encoding='utf-8-sig'))
    return next(n for n in tree.body if isinstance(n,kind) and n.name==name)
def compile_node(node,namespace):
    exec(compile(ast.Module(body=[node],type_ignores=[]),'upstream_reference','exec'),namespace)
    return namespace[node.name]
def upstream_generator():
    namespace={name:getattr(typing,name) for name in ('Dict','List','Any','Optional','Tuple')}
    namespace.update({name:value for name,value in vars(defaults).items() if name.isupper()})
    namespace.update({name:getattr(helpers,name) for name in ('get_ai_name','is_likely_phrase','detect_date_format_from_sample')})
    namespace['re']=re
    cls=compile_node(source_node(SNAP/'asksql_api/data_processor/knowledge_generator.py','DatabaseKnowledgeGenerator',ast.ClassDef),namespace)
    cls._save_filter_detail_json=lambda *args:None
    return cls

class Equivalence(unittest.TestCase):
    def test_generate_knowledge_equals_original_on_same_samples_and_configuration(self):
        original=upstream_generator()
        for language in ('chinese','english'):
            data={'source_type':'database','tables':{
              'main.orders':{'comment':'订单表','columns':[
                {'name':'status','type':'VARCHAR(20)','comment':'状态','sample_values':['已付','待付'],'unique_count':2,'total_count':200},
                {'name':'amount','type':'DECIMAL(12,2)','comment':'金额（元）'},
                {'name':'created_at','type':'DATETIME','comment':'创建时间','nullable':False},
                {'name':'note','type':'VARCHAR(800)','comment':'备注'},
                {'name':'explicit','type':"ENUM('Open','Closed')",'comment':'分类'}]},
              'main.tickets':{'comment':'工单表','columns':[{'name':'status','type':'VARCHAR(20)','comment':'状态','sample_values':['已结','待办'],'unique_count':2,'total_count':200}]}},
              'foreign_keys':{'buyer':{'from_table':'main.orders','to_table':'main.users','from_columns':['buyer_id'],'to_columns':['id']},'reviewer':{'from_table':'main.orders','to_table':'main.users','from_columns':['reviewer_id'],'to_columns':['id']}}}
            args={'language':language,'model_name':'sales','model_ai_name':'销售','model_description':'对照'}
            expected=original(deepcopy(data),**args).generate_knowledge()
            actual=DatabaseKnowledgeGenerator(deepcopy(data),**args).generate_knowledge()
            self.assertEqual(actual,expected)

    def test_original_exporter_and_lookup_behavior_are_preserved(self):
        dictionary={'subject':{1:{'name':'销售','short_desc':'说明','table_group_name':'sales','table_group_table':['main.orders']}},
          'table':{'main.orders':{'comment':'订单','alias':'销售单','priority':3}},
          'column':{'main.orders.amount':{'table_name':'main.orders','type':'NUMBER','comment':'订单.金额','is_priority':0,'format':'money','is_detail':0,'is_percent':0,'num_decimal':0,'num_level':0}},
          'table_join':{},'synonym':{'1.净.收入':{'synonym':'净收入'}},
          'table_phrase':{'订单.金额.U.S.A':{'type':'lookup'},'订单.金额说明.ACTIVE':{'type':'lookup'}},'prompt':[{'subject_id':None,'name':'规则','description':'说明','definition':'amount > 0'}]}
        snapshot=DictionarySnapshot.from_dictionary(dictionary,1)
        # Independent raw-data getters supply original source, not the port's provider.
        namespace={'get_customer_subjects':lambda customer:dictionary['subject'],
            'get_tables':lambda customer:dictionary['table'],'get_columns':lambda customer:dictionary['column'],
            'get_column_from_table':lambda customer,table:['main.orders.amount'],
            'get_table_joins':lambda customer:{},'get_customer_synonyms':lambda customer:dictionary['synonym'],
            'get_table_phrases':lambda customer:dictionary['table_phrase'],
            'getCommentForObject':lambda customer,name:'订单' if name=='main.orders' else '订单.金额',
            'get_customer_prompts':lambda customer:dictionary['prompt']}
        # lookup.py is read from the baseline source, isolated from its other imports.
        upstream=ROOT/'upstream_snapshot/20261117/lookup_export_helper.py'
        lookup_node=source_node(upstream,'get_column_lookup_option')
        namespace['get_column_lookup_option']=compile_node(lookup_node,namespace)
        export_node=source_node(SNAP/'asksql_tasks/packages/yaml_to_dictionary.py','convert_dd_to_yaml')
        expected=compile_node(export_node,namespace)(0,1)
        actual=convert_dd_to_yaml(snapshot,1)
        self.assertEqual(actual,expected)
        field=actual['tables']['main.orders']['fields'][0]
        self.assertEqual(field['ai_context']['value_list'],['A','ACTIVE'])
        self.assertNotIn('num_format',field)
        self.assertEqual(actual['terms'],[{'term':'净','synonym':'净收入'}])

    def test_scan_projection_has_original_shape_and_empty_asksql_collections(self):
        data={'source_type':'database','tables':{'sales.orders':{'comment':'订单表','columns':[{'name':'amount','type':'DECIMAL(12,2)','comment':'金额（元）'}]}}}
        knowledge=DatabaseKnowledgeGenerator(data,model_name='sales',model_ai_name='销售').generate_knowledge()
        doc=render_knowledge(knowledge,source_id='sales',database_type='mysql')
        model=doc['semantic_model']
        self.assertEqual(set(model),{'name','description','ai_context','tables','relationships','terms','rules','source_id'})
        self.assertEqual(model['tables']['sales.orders']['fields'][0]['ai_context']['ai_name'],'订单.金额')
        self.assertEqual(model['relationships'],{})
        self.assertEqual(model['terms'],[])
        self.assertEqual(model['rules'],[])

    def test_reader_statistics_equal_original_sampling_function(self):
        fixture=fixtures.Extraction();fixture.setUp()
        try:
            reader=DatabaseReader(fixture.config,sample_size=150,tables=['orders'])
            try:
                data=reader.read_with_samples()
                columns=data['tables']['main.orders']['columns']
                original_method=source_node(SNAP/'asksql_api/data_processor/data_source.py','DatabaseReader',ast.ClassDef)
                method=next(n for n in original_method.body if isinstance(n,ast.FunctionDef) and n.name=='_sample_table_data')
                namespace={name:getattr(typing,name) for name in ('Dict','List','Any')}
                reference=compile_node(method,namespace)
                class SourceReader:pass
                source=SourceReader();source.engine=reader.engine;source.sample_size=150;source.db_type='postgresql'
                expected=reference(source,'main.orders',columns)
                actual=reader._sample_table_data('main.orders',columns)
                self.assertEqual(actual,expected)
            finally:reader.close()
        finally:fixture.tearDown()

if __name__=='__main__':unittest.main(verbosity=2)
