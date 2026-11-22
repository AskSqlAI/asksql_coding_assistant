"""Real SQLite extraction plus contracts at the Reader/knowledge/DD boundaries."""
from contextlib import closing
from copy import deepcopy
from pathlib import Path
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import yaml

from sql_coder import RuntimeConfig
from sql_coder.database import DatabaseAdapter
from sql_coder.errors import ContractError, DatabaseError
from sql_coder.extraction.data_source import DatabaseReader
from sql_coder.extraction.knowledge import DatabaseKnowledgeGenerator
from sql_coder.extraction.settings import ExtractionParameters
from sql_coder.extraction.dd_export import render_knowledge
from sql_coder.scanner import scan
from sql_coder.semantic import SemanticCatalog
from sql_coder.files import publish_text

ROOT = Path(__file__).resolve().parents[1]


class Extraction(unittest.TestCase):
    def setUp(self):
        output = ROOT / 'reports/verification_output'
        output.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=output)
        self.base = Path(self.temp.name)
        db_path = self.base/'sample.sqlite'
        with closing(sqlite3.connect(db_path)) as db:
            db.executescript('''CREATE TABLE users(id INTEGER PRIMARY KEY);
                CREATE TABLE orders(id INTEGER PRIMARY KEY, buyer_id INTEGER REFERENCES users(id),
                    reviewer_id INTEGER REFERENCES users(id), status VARCHAR(12), payload VARCHAR(800),
                    created_at DATETIME, settled_at DATETIME);
                CREATE TABLE tickets(id INTEGER PRIMARY KEY, status VARCHAR(12));
                CREATE VIEW order_view AS SELECT id, status FROM orders;
                INSERT INTO users VALUES (1);''')
            db.executemany('INSERT INTO orders VALUES(?,1,1,?,NULL,?,?)',
                [(i, '已付' if i%2 else '待付', '2026-11-01', '2026-11-02') for i in range(1,151)])
            db.executemany('INSERT INTO tickets VALUES(?,?)', [(i,'已结' if i%2 else '待办') for i in range(1,151)])
            db.commit()
        self.config = RuntimeConfig({'version':1, 'database':{'source_id':'demo', 'dialect':'sqlite',
            'driver':'sqlite3', 'path':str(db_path)}, 'runtime':{'workspace':str(self.base/'work')},
            'data_access':{'max_rows':2,'max_result_bytes':1048576}}, self.base)

    def tearDown(self):
        self.temp.cleanup()

    def test_no_samples_uses_source_export_defaults(self):
        document = scan(self.config,sample_rows=0)
        model = document['semantic_model']
        self.assertNotIn('datasets',model)
        self.assertIn('main.order_view',model['tables'])
        self.assertEqual(model['relationships'],{})
        self.assertEqual(model['terms'],[])
        self.assertEqual(model['rules'],[])
        self.assertNotIn('metrics',model)
        self.assertEqual(model['source_id'],'demo')
        self.assertEqual(set(model['tables']['main.orders']),{'name','ai_context','fields'})
        self.assertEqual(SemanticCatalog(document,dialect='sqlite').load()['tables'],model['tables'])

    def test_sample_count_uses_original_statistics(self):
        reader = DatabaseReader(self.config,sample_size=150)
        try:
            data = reader.read_with_samples()
        finally:
            reader.close()
        self.assertNotIn('db_url',data)
        self.assertEqual(data['tables']['main.orders']['row_count'],150)
        columns = {c['name']:c for c in data['tables']['main.orders']['columns']}
        self.assertEqual(columns['payload']['sample_values'],[None])
        self.assertEqual(columns['payload']['total_count'],1)
        self.assertEqual(columns['status']['total_count'],2)

    def test_config_and_cli_sampling_precedence_and_generator_options(self):
        self.config.data['scan'] = {'reader':{'sample_size':150},
            'generator':{'language':'chinese','model_name':'订单主题','model_ai_name':'订单业务','model_description':'核对'},
            'knowledge':{'DATETIME_CONFIG':{'preferred_keywords':['settled']},
                         'DISPLAY_CONFIG':{'varchar_threshold':900}}}
        document = scan(self.config)
        table = document['semantic_model']['tables']['main.orders']
        self.assertEqual(document['semantic_model']['name'],'订单主题')
        self.assertEqual(document['semantic_model']['ai_context']['ai_name'],'订单业务')
        self.assertEqual(document['semantic_model']['description'],'核对')
        self.assertEqual(table['ai_context']['default_datetime_field'],'main.orders.settled_at')
        with patch.object(DatabaseAdapter,'query',side_effect=AssertionError('CLI zero ignored')):
            no_samples = scan(self.config,sample_rows=0)
        self.assertNotIn('row_count_scope',no_samples['semantic_model']['tables']['main.orders'])
        path = self.base/'runtime.yaml'
        path.write_text(yaml.safe_dump(self.config.data,allow_unicode=True),encoding='utf-8')
        output = self.base/'semantic.yaml'
        result = subprocess.run([sys.executable,'-m','sql_coder','scan','--config',str(path),
            '--output',str(output),'--sample-rows','0'],capture_output=True,text=True,encoding='utf-8')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)['tables'],4)
        self.assertIn('tables',yaml.safe_load(output.read_text(encoding='utf-8'))['semantic_model'])

    def test_nested_parameters_affect_scoring_without_enabling_filter_mutation(self):
        reader = DatabaseReader(self.config,sample_size=150,tables=['orders'])
        try:
            data = reader.read_with_samples()
        finally:
            reader.close()
        original = DatabaseKnowledgeGenerator(data)
        changed = DatabaseKnowledgeGenerator(data,parameters={
            'CONSTRAINT_CONFIG':{'primary_key':0},'FILTER_THRESHOLD':{'filter_threshold':1000000},
            'FILTER_KEYWORD_CONFIG':{'synonyms':{'business':['custom_word']}}})
        first = original.generate_knowledge()
        second = changed.generate_knowledge()
        old = next(d for d in original.filter_details['main.orders'] if d['column_name']=='id')
        new = next(d for d in changed.filter_details['main.orders'] if d['column_name']=='id')
        self.assertGreater(old['constraint_score'],new['constraint_score'])
        self.assertEqual(new['constraint_score'],0)
        self.assertEqual(new['property'],'detail_only')
        self.assertEqual(first['tables']['main.orders']['fields'],second['tables']['main.orders']['fields'])
        changed.enum_config['enum_keywords'].append('CUSTOM')
        self.assertNotIn('CUSTOM',original.enum_config['enum_keywords'])
        self.assertEqual(ExtractionParameters({'ENUM_CONFIG':{'enum_keywords':[]}})['ENUM_CONFIG']['enum_keywords'],[])
        with self.assertRaises(ContractError):
            ExtractionParameters({'UNKNOWN_CONFIG':{}})

    def test_source_export_drops_zero_formats_and_external_semantic_extensions(self):
        data = {'source_type':'database','tables':{'main.labels':{'columns':[{'name':'status','type':"ENUM('Open','Closed')",'comment':'状态'}]}},
            'metrics':{'revenue':{'expression':'SUM(amount)'}},'terms':[{'term':'净收入'}],'rules':[{'name':'有效单'}]}
        knowledge = DatabaseKnowledgeGenerator(data).generate_knowledge()
        field = knowledge['tables']['main.labels']['fields'][0]
        field['num_format'] = {'num_decimal':0,'num_level':0}
        document = render_knowledge(knowledge,source_id='demo',database_type='sqlite')
        result = document['semantic_model']
        field = result['tables']['main.labels']['fields'][0]
        self.assertNotIn('num_format',field)
        self.assertNotIn('value_list',field['ai_context'])
        self.assertEqual(result['terms'],[])
        self.assertEqual(result['rules'],[])
        self.assertNotIn('metrics',result)

    def test_exported_asksql_tables_bind_explicitly_and_keep_extensions(self):
        document = scan(self.config)
        document['semantic_model']['tables']['main.orders']['custom']={'expression':'x'}
        catalog = SemanticCatalog(document,dialect='sqlite')
        self.assertEqual(catalog.source_id,'demo')
        self.assertEqual(catalog.load()['tables']['main.orders']['custom'],{'expression':'x'})
        with self.assertRaises(ContractError):
            SemanticCatalog(document,dialect='postgresql')
        with self.assertRaises(ContractError):
            SemanticCatalog(document,source_id='configured')
        document['semantic_model'].pop('source_id')
        with self.assertRaises(ContractError):
            SemanticCatalog(document)

    def test_each_stage_failure_propagates_and_cli_writes_no_success_file(self):
        for name in ('sql_coder.scanner.DatabaseReader.read_with_samples',
                     'sql_coder.scanner.DatabaseKnowledgeGenerator.generate_knowledge',
                     'sql_coder.extraction.dd_export.convert_dd_to_yaml'):
            with self.subTest(name=name), patch(name,side_effect=RuntimeError('stage failure')):
                with self.assertRaisesRegex(RuntimeError,'stage failure'):
                    scan(self.config)
        with patch('sql_coder.extraction.data_source.DatabaseReader._sample_table_data',side_effect=DatabaseError('sample failure')):
            with self.assertRaisesRegex(DatabaseError,'sample failure'):
                scan(self.config,sample_rows=5)
        self.config.data['scan']={'knowledge':{'UNKNOWN_CONFIG':{}}}
        path, output = self.base/'runtime.yaml',self.base/'failed.yaml'
        path.write_text(yaml.safe_dump(self.config.data),encoding='utf-8')
        result = subprocess.run([sys.executable,'-m','sql_coder','scan','--config',str(path),
            '--output',str(output)],capture_output=True,text=True,encoding='utf-8')
        self.assertNotEqual(result.returncode,0)
        self.assertFalse(output.exists())

    def test_failed_publication_preserves_existing_export_and_cleans_temporary(self):
        target = self.base/'semantic.yaml'
        publish_text(target,'original')
        with self.assertRaises(FileExistsError):
            publish_text(target,'replacement')
        with patch('sql_coder.files.os.replace',side_effect=OSError('publication failure')):
            with self.assertRaisesRegex(OSError,'publication failure'):
                publish_text(target,'replacement',overwrite=True)
        self.assertEqual(target.read_text(encoding='utf-8'),'original')
        self.assertFalse(list(self.base.glob('.coder-*')))
        publish_text(target,'replacement',overwrite=True)
        self.assertEqual(target.read_text(encoding='utf-8'),'replacement')

    def test_enrich_from_database_uses_configured_sample_default_and_restores_reader(self):
        reader = DatabaseReader(self.config,sample_size=0,tables=['orders'])
        generator = DatabaseKnowledgeGenerator({},parameters={'SAMPLE_CONFIG':{'default_sample_size':123}})
        try:
            generator.enrich_from_database(reader)
            self.assertEqual(reader.sample_size,0)
            self.assertEqual(generator.tables['main.orders']['row_count'],123)
        finally:
            reader.close()
        class ProposedModel:
            def json(self, system, document):
                return {'suggestions':[{'table':'main.orders','description':'候选定义','confirmed':False}]}
        with self.assertRaises(ContractError):
            scan(self.config,enrich=True,model=ProposedModel())


if __name__=='__main__':
    unittest.main(verbosity=2)
