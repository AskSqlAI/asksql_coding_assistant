"""Opt-in MySQL 8 integration against the isolated fixture described in the report.
Set CODER_MYSQL_TEST_CONFIG to its private runtime config. Never use a business DB.
"""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import yaml
from sqlglot.errors import ParseError
from sql_coder import RuntimeConfig, CoderApplication
from sql_coder.database import DatabaseAdapter, readonly_query
from sql_coder.errors import ContractError, DatabaseError
from sql_coder.scanner import scan
from sql_coder.store import Workspace
from sql_coder.control import CancellationToken
from sql_coder.core.sql_coder_engine import CoderCancelled
from test_standalone_integration_20261116 import ScriptedModel, generation_steps

ROOT=Path(__file__).resolve().parents[1]
CONFIG=os.environ.get('CODER_MYSQL_TEST_CONFIG')

@unittest.skipUnless(CONFIG,'Set CODER_MYSQL_TEST_CONFIG for isolated MySQL fixture')
class MySQL(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'reports/verification_output')
        self.base=Path(self.temp.name)
        source=RuntimeConfig.load(CONFIG)
        self.config=RuntimeConfig(deepcopy(source.data),source.base)
        self.config.data['runtime']['workspace']=str(self.base/'workspace')
        self.adapter=DatabaseAdapter(self.config)

    def tearDown(self):
        self.temp.cleanup()

    def test_scan_zero_rows_and_sampled_share_native_semantic_pipeline(self):
        with patch.object(DatabaseAdapter,'query',side_effect=AssertionError('business row access')):
            native=scan(self.config,sample_rows=0)
        self.assertEqual(native['database_type'],'mysql')
        orders=native['semantic_model']['tables']['coder_cli_test.orders']
        self.assertEqual(orders['description'],'订单表')
        fields={f['name']:f for f in orders['fields']}
        self.assertEqual(fields['coder_cli_test.orders.amount']['type'],'NUMBER')
        self.assertEqual(fields['coder_cli_test.orders.note']['ai_context']['property'],'normal')
        self.assertNotIn('value_list',fields['coder_cli_test.orders.status']['ai_context'])
        self.assertEqual(native['semantic_model']['relationships'],{})
        sampled=scan(self.config,sample_rows=150)
        self.assertIn('coder_cli_test.order_view',sampled['semantic_model']['tables'])
        self.assertNotIn('password',json.dumps(sampled,ensure_ascii=False))
        self.assertNotIn(self.config.secret('database','password'),json.dumps(sampled,ensure_ascii=False))

    def test_stream_limits_percent_identifiers_and_literal_values(self):
        result=self.adapter.query('SELECT * FROM orders ORDER BY id',row_limit=2)
        self.assertEqual(result['returned'],2)
        self.assertTrue(result['truncated'])
        self.assertEqual(self.adapter.sample('coder_cli_test.select',1)['rows'],[{'percent%':'100%'}])
        self.assertEqual(self.adapter.query("SELECT '100%' AS literal")['rows'],[{'literal':'100%'}])
        self.assertEqual(self.adapter.query('SELECT %(value)s AS n',{'value':"quoted'; UPDATE orders SET amount=0; --"})['returned'],1)
        self.config.data['data_access']['max_result_bytes']=10
        self.assertTrue(DatabaseAdapter(self.config).query("SELECT REPEAT('x',1000) AS v")['truncated'])

    def test_errors_and_readonly_are_enforced_without_retry(self):
        import pymysql
        for sql in ('UPDATE orders SET amount=0','SELECT * FROM orders FOR UPDATE',"SELECT 1 INTO OUTFILE '/tmp/coder.txt'",'SELECT 1; SELECT 2'):
            with self.subTest(sql=sql), self.assertRaises((ContractError,ParseError)):
                self.adapter.query(sql)
        with self.assertRaises(ContractError):
            self.adapter.query('UPDATE orders SET amount=%(value)s',{'value':0})
        with self.assertRaises(DatabaseError):self.adapter.query('SELECT * FROM missing_table')
        with self.adapter.connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute('SELECT @@transaction_read_only, @@max_execution_time')
                self.assertEqual(cursor.fetchone(),(1,5000))
                with self.assertRaises(pymysql.Error):
                    cursor.execute('UPDATE orders SET amount=0 WHERE id=1')

    def test_network_deadline_exposes_failure(self):
        start=time.monotonic()
        with self.assertRaises(DatabaseError):self.adapter.query('SELECT SLEEP(3)',timeout=.2)
        self.assertLess(time.monotonic()-start,2)

    def test_cancel_reaches_mysql_without_admin_privileges(self):
        workspace=Workspace(self.config.workspace)
        workspace.put('run','mysql-cancel',{'id':'mysql-cancel','status':'running'})
        def cancel():
            time.sleep(.5)
            with workspace.transaction() as db:
                run=workspace.get('run','mysql-cancel',db)
                run['cancel_requested']=True
                workspace.put('run','mysql-cancel',run,db)
        worker=threading.Thread(target=cancel)
        start=time.monotonic()
        with CancellationToken(workspace,'mysql-cancel') as token:
            worker.start()
            try:
                with self.assertRaises(CoderCancelled):
                    DatabaseAdapter(self.config,token).query('SELECT SLEEP(8)',timeout=10)
            finally:worker.join()
        self.assertLess(time.monotonic()-start,4)

    def test_cli_scan_and_parameterized_cte_debug(self):
        private=self.base/'runtime.yaml'
        private.write_text(yaml.safe_dump(self.config.data,allow_unicode=True),encoding='utf-8')
        sql=self.base/'orders.sql'
        sql.write_text('WITH selected AS (SELECT amount FROM coder_cli_test.orders WHERE id <= %(last)s), totals AS (SELECT SUM(amount) AS total FROM selected) SELECT * FROM totals',encoding='utf-8')
        params=self.base/'params.json';params.write_text('{"last": 2}',encoding='utf-8')
        semantic=self.base/'semantic.yaml'
        args=[['scan','--config',str(private),'--output',str(semantic)],
              ['debug','--config',str(private),'--sql-file',str(sql),'--cte','totals','--params',str(params),'--preview'],
              ['debug','--config',str(private),'--sql-file',str(sql),'--cte','totals','--params',str(params)]]
        for command in args:
            result=subprocess.run([sys.executable,'-X','utf8','-m','sql_coder',*command],capture_output=True,text=True,encoding='utf-8')
            self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('3.00',result.stdout)

    def test_scanned_semantics_feed_coder_generation(self):
        semantic=self.base/'semantic.yaml'
        semantic.write_text(yaml.safe_dump(scan(self.config),allow_unicode=True),encoding='utf-8')
        class MySQLModel(ScriptedModel):
            def generate(self,contract,schema):
                assert 'coder_cli_test.orders' in schema['tables']
                self.calls+=1
                return 'SELECT SUM(amount) AS total FROM coder_cli_test.orders'
        app=CoderApplication(self.config,model=MySQLModel(generation_steps()))
        result=app.run({'request_id':'mysql-generation','semantic_file':str(semantic),'instruction':'统计总额'})
        self.assertEqual(result['status'],'completed')
        self.assertEqual(result['sql_version'],1)
        actual=self.adapter.query('SELECT SUM(amount) AS total FROM coder_cli_test.orders')
        self.assertEqual(str(actual['rows'][0]['total']),'225.00')

if __name__=='__main__':unittest.main(verbosity=2)
