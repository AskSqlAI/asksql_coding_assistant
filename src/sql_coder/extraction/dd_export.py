"""Local DD data ports for the unmodified AskSQL subject YAML exporter."""
from copy import deepcopy
from types import FunctionType
from . import upstream_yaml_export


class DictionarySnapshot:
    def __init__(self, knowledge, source_id):
        self.source_id = source_id
        self.subject_id = 1
        self.dictionary = {"subject": {self.subject_id: {
            "name": knowledge['ai_context']['ai_name'],
            "table_group_name": knowledge['name'],
            "short_desc": knowledge['description'],
            "table_group_table": list(knowledge['tables'])}},
            "table": {}, "column": {}, "table_join": {},
            "synonym": {}, "table_phrase": {}, "prompt": []}
        for table_name, table in knowledge['tables'].items():
            context = table['ai_context']
            table_comment = context.get('ai_name', '')
            self.dictionary['table'][table_name] = {
                'comment': table_comment or table_name.split('.')[-1],
                'priority': context.get('weight', 3),
                'alias': None, 'note': context.get('note'),
                'description': table.get('description')}
            for field in table['fields']:
                context = field['ai_context']
                name = field['name']
                field_name = name if name.startswith(table_name+'.') else table_name+'.'+name
                # Same qualified comment/default-name rule as SQLDictionary.load_columns.
                comment = (table_comment or table_name)+'.'+(context.get('ai_name') or name)
                fmt = field.get('num_format', {})
                self.dictionary['column'][field_name] = {
                    'table_name':table_name, 'type':field['type'], 'comment':comment,
                    'is_priority':int(table['ai_context'].get('default_datetime_field') in (name,field_name)),
                    'format':context.get('ai_type'), 'is_detail':int(context.get('property')=='detail_only'),
                    'is_percent':int(context.get('ai_type')=='ratio'),
                    'note':context.get('note'), 'description':field.get('description'), **fmt}
                for value in context.get('value_list', []):
                    self.dictionary['table_phrase'][comment+'.'+str(value)] = {'type':'lookup'}
        # Joins/terms/prompts belong to AskSQL's maintained dictionary. A business
        # DB scan has no such source: preserve the exporter's empty defaults.

    @classmethod
    def from_dictionary(cls, dictionary, subject_id):
        snapshot = cls.__new__(cls)
        snapshot.dictionary = deepcopy(dictionary)
        snapshot.subject_id = subject_id
        snapshot.source_id = None
        return snapshot

    def ports(self):
        data = self.dictionary
        get_tables = lambda customer: data.get('table', {})
        get_columns = lambda customer: data.get('column', {})
        def comment(customer, name):
            if name in get_tables(customer):
                return get_tables(customer)[name]['comment']
            if name in get_columns(customer):
                return get_columns(customer)[name]['comment']
            return None
        ports = {
            'get_customer_subjects':lambda customer:data.get('subject', {}),
            'get_tables':get_tables, 'get_columns':get_columns,
            'get_column_from_table':lambda customer,table:[name for name,value in get_columns(customer).items() if value['table_name']==table],
            'get_table_joins':lambda customer:data.get('table_join', {}),
            'get_customer_synonyms':lambda customer:data.get('synonym', {}),
            'get_table_phrases':lambda customer:data.get('table_phrase', {}),
            'get_customer_prompts':lambda customer:data.get('prompt', []),
            'getCommentForObject':comment}
        helper = upstream_yaml_export.get_column_lookup_option
        ports['get_column_lookup_option'] = FunctionType(helper.__code__, ports, helper.__name__)
        return ports


def convert_dd_to_yaml(snapshot, subject_id):
    original = upstream_yaml_export.convert_dd_to_yaml
    # A fresh global namespace per invocation keeps the original function body
    # intact without shared customer caches, application imports or service calls.
    converter = FunctionType(original.__code__,snapshot.ports(),original.__name__)
    return converter(0,subject_id)


def build_dictionary_snapshot(knowledge, source_id):
    return DictionarySnapshot(knowledge,source_id)


def render_knowledge(knowledge, *, source_id, database_type):
    snapshot = build_dictionary_snapshot(knowledge,source_id)
    # source_id is the file's own claim about which database it describes: sessions and
    # debug resolve the connection from it instead of guessing from table names.
    return {'version':'0.0.1', 'database_type':database_type,
            'semantic_model':{**convert_dd_to_yaml(snapshot,snapshot.subject_id), 'source_id':source_id}}
