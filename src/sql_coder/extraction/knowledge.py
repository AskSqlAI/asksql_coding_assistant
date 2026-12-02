"""Migrated DatabaseKnowledgeGenerator algorithms. Source snapshot is in reports/."""
import re
import json
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple
from .settings import ExtractionParameters
from .helpers import get_ai_name, is_likely_phrase, detect_date_format_from_sample
from ..serialization import json_default

class DatabaseKnowledgeGenerator:
    """Builder for database knowledge."""

    def __init__(self, data: Dict[str, Any], language='chinese', model_name='', model_ai_name='', model_description='', *, parameters=None, diagnostics=None):
        """
        Initialise the knowledge builder.

        Args:
            data: JSON payload read from the data source
            parameters: per-instance overrides of the default configuration;
                diagnostics: optional diagnostics directory
        """
        self.parameters = ExtractionParameters(parameters)
        self.diagnostics = diagnostics
        self.filter_details = {}
        self._enum_by_table = {}
        self.language = language
        self.data = data
        self.model_name = model_name
        self.model_ai_name = model_ai_name
        self.model_description = model_description
        self.source_type = data.get('source_type', 'unknown')
        self.tables = data.get('tables', {})
        self.enum_config = self.parameters['ENUM_CONFIG']
        self.display_config = self.parameters['DISPLAY_CONFIG']
        self.filter_config = self.parameters['FILTER_CONFIG']
        self.datetime_config = self.parameters['DATETIME_CONFIG']
        self._enum_columns = {}

    def generate_knowledge(self) -> Dict[str, Any]:
        """
            Generate the knowledge for the database.

            Returns:
                A dictionary containing all generated knowledge.
            """
        result = {'success': True, 'source_type': self.source_type, 'name': self.model_name, 'description': self.model_description, 'ai_context': {'ai_name': self.model_ai_name}, 'tables': {}, 'relationships': {}, 'metrics': {}, 'terms': {}, 'rules': {}}
        for table_name, table_info in self.tables.items():
            table_knowledge = self._analyze_table(table_name, table_info)
            result['tables'][table_name] = table_knowledge
        relationships = self.data.get('foreign_keys', {})
        for fk_name, fk_data in relationships.items():
            if 'from_table' in fk_data and 'from_columns' in fk_data and ('to_table' in fk_data) and ('to_columns' in fk_data):
                relationship_name = fk_data['from_table'] + ' to ' + fk_data['to_table']
                relationship_entry = {'from': fk_data['from_table'], 'to': fk_data['to_table'], 'from_columns': fk_data['from_columns'], 'to_columns': fk_data['to_columns']}
                result['relationships'][relationship_name] = relationship_entry
        return result

    def _analyze_table(self, table_name: str, table_info: Dict) -> Dict[str, Any]:
        """Analyse the knowledge of a single table."""
        table_comment = table_info.get('comment', '')
        columns = table_info.get('columns', [])
        field_knowledge_list = []
        datetime_fields = []
        default_datetime_field = None
        for column in columns:
            column_name = column.get('name', '')
            column_type_raw = str(column.get('type', ''))
            column_type = self._clean_column_type(column_type_raw)
            column_type_asksql = self._get_asksql_column_type(column_type)
            column_comment = column.get('comment', '')
            column_ai_dict = get_ai_name(self.language, column_comment)
            if 'ai_name' in column_ai_dict:
                column_ai_name = column_ai_dict['ai_name']
            else:
                column_ai_name = ''
            if 'ai_type' in column_ai_dict:
                column_ai_type = column_ai_dict['ai_type']
            else:
                column_ai_type = ''
                if column_type == 'text':
                    if column_name is not None and 'date' in column_name.lower() or (column_ai_name is not None and 'date' in column_ai_name.lower()):
                        sample_values = column.get('sample_values', [])
                        column_format = detect_date_format_from_sample(sample_values)
                        if column_format is not None:
                            column_ai_type = column_format
            if 'property' in column_ai_dict:
                column_property = column_ai_dict['property']
            else:
                column_property = 'normal'
            if 'unit' in column_ai_dict:
                column_unit = column_ai_dict['unit']
            else:
                column_unit = ''
            if 'num_level' in column_ai_dict:
                num_level = column_ai_dict['num_level']
            else:
                num_level = ''
            if 'num_decimal' in column_ai_dict:
                num_decimal = column_ai_dict['num_decimal']
            else:
                num_decimal = ''
            field_knowledge = {'name': column_name, 'type': column_type_asksql, 'description': column_comment, 'ai_context': {'ai_name': column_ai_name}}
            if column_unit or num_level or num_decimal:
                field_knowledge['num_format'] = {'unit': column_unit, 'num_level': num_level, 'num_decimal': num_decimal}
            ai_context = field_knowledge['ai_context']
            if column_ai_type:
                ai_context['ai_type'] = column_ai_type
            ai_context['property'] = column_property
            unique_count = column.get('unique_count')
            total_count = column.get('total_count')
            sample_values = column.get('sample_values', [])
            null_count = column.get('null_count', 0)
            enum_result = self._detect_enum(column_name, column_type, sample_values, unique_count, total_count)
            if enum_result:
                if column_type_asksql == 'NUMBER':
                    field_knowledge['description'] = 'The value is numeric. Please explain it here.'
                else:
                    ai_context['ai_type'] = 'enum'
                ai_context['value_list'] = enum_result['values']
                if enum_result.get('is_explicit'):
                    ai_context['property'] = 'dimension'
            if self._is_datetime_type(column_type):
                score = self._calculate_datetime_score(column_name, column_type, column)
                datetime_fields.append({'field': column_name, 'type': column_type, 'score': score, 'ai_context': ai_context})
            is_detail_result = self._is_display_column(column_name, column_type, sample_values)
            if is_detail_result:
                ai_context['property'] = 'detail_only'
            field_knowledge_list.append(field_knowledge)
        self._save_filter_detail_json(table_name, field_knowledge_list, columns)
        if datetime_fields:
            default_datetime_field = max(datetime_fields, key=lambda x: x['score'])
            for field in field_knowledge_list:
                if field['name'] == default_datetime_field['field']:
                    field['ai_context']['property'] = 'dimension'
                    break
        if table_comment:
            db_name = None
            table_ai_dict = get_ai_name(self.language, table_comment.strip())
        else:
            if '.' in table_name:
                db_name = table_name.split('.')[0]
                t_name = table_name.split('.')[1]
            else:
                db_name = None
                t_name = table_name
            table_ai_dict = get_ai_name('english', t_name)
            if 'ai_name' in table_ai_dict and table_ai_dict['ai_name'] == t_name:
                del table_ai_dict['ai_name']
        if 'ai_name' in table_ai_dict:
            if db_name:
                table_ai_name = db_name + '.' + table_ai_dict['ai_name']
            else:
                table_ai_name = table_ai_dict['ai_name']
        else:
            table_ai_name = ''
        if table_ai_name.endswith('表'):
            table_ai_name = table_ai_name[:-1]
        elif table_ai_name.endswith('table'):
            table_ai_name = table_ai_name[:-5].strip()
        return {'name': table_name, 'description': table_comment, 'ai_context': {'ai_name': table_ai_name, 'weight': 3, 'synonyms': [], 'default_datetime_field': default_datetime_field['field'] if default_datetime_field else ''}, 'fields': field_knowledge_list}

    def _detect_enum(self, column_name: str, column_type: str, sample_values: List, unique_count: Optional[int], total_count: Optional[int]) -> Optional[Dict]:
        """
            Detect enum-like columns.

            Exclusion rules:
            1. Skip identifier columns (name ends with id or contains _id)
            2. Skip datetime columns
            3. Skip long-text columns (more than 80% of samples longer than 10 characters)
            4. Skip long-text keyword columns
            5. Skip sequence-like columns (serial numbers, order numbers, and similar)
            6. Skip person-name columns (owner and similar)
            7. Skip floating-point columns
            8. Make no decision when the sample has fewer than 10 rows
            9. Skip large numbers (string representation longer than 8 characters)
            10. Skip columns with more than 5 or fewer than 2 distinct values

            Decision rules:
            A. distinct values <= 20 and distinct / sample <= 5%
            B. column name contains an enum keyword and distinct values <= 10
            C. numeric enum (all values small integers in 0-100, distinct <= 10)

            Args:
                column_name: column name
                column_type: column type
                sample_values: sampled values
                unique_count: number of distinct values
                total_count: total row count

            Returns:
                Enum metadata when the column is recognised as an enum.
            """
        if column_name in self._enum_columns:
            enum_info = self._enum_columns[column_name]
            if enum_info.get('values') and len(enum_info['values']) > 0:
                return {'values': enum_info['values'], 'is_explicit': enum_info.get('is_explicit', False), 'unique_count': enum_info.get('distinct_count', len(enum_info['values'])), 'unique_ratio': enum_info.get('unique_ratio', 0.05)}
        column_name_lower = column_name.lower()
        if 'enum(' in column_type or 'set(' in column_type:
            enum_values = re.findall("'([^']+)'", column_type)
            self._enum_columns[column_name] = {'table_name': None, 'column_name': column_name, 'column_type': column_type, 'values': enum_values}
            return {'values': enum_values, 'is_explicit': True}
        if column_name_lower.endswith('id') or '_id' in column_name_lower or column_name_lower == 'id':
            return None
        ignored_types = ['uniqueidentifier', 'date', 'datetime', 'timestamp', 'time', 'float', 'double', 'decimal', 'numeric', 'real', 'bigint', 'binary', 'longtext']
        column_type_lower = column_type.lower()
        for dt_type in ignored_types:
            if dt_type in column_type_lower:
                return None
        long_text_keywords = ['description', 'content', 'remark', 'note', 'comment', '描述', '详情', '备注', '说明', '内容']
        for kw in long_text_keywords:
            if kw in column_name_lower:
                return None
        sequence_keywords = ['sequence', 'seq', 'serial', 'order', 'no', 'num', 'number', '序列', '序号', '订单', '编号', '号', '码']
        for kw in sequence_keywords:
            if kw in column_name_lower:
                return None
        person_name_keywords = self.enum_config.get('person_name_keywords', [])
        for kw in person_name_keywords:
            if column_name_lower.endswith(kw):
                return None
        if not sample_values and unique_count is None:
            return None
        has_english_count = 0
        has_chinese_count = 0
        for value in sample_values:
            is_phrase, has_english, has_chinese = is_likely_phrase(value)
            if not is_phrase:
                return None
            else:
                if has_english:
                    has_english_count = has_english_count + 1
                if has_chinese:
                    has_chinese_count = has_chinese_count + 1
        if self.language.lower() == 'chinese' and has_english_count > has_chinese_count:
            return None
        non_null_values = [v for v in sample_values if v is not None]
        if not non_null_values:
            return None
        if len(non_null_values) * 2 < len(sample_values):
            return None
        has_float = any((isinstance(v, float) for v in non_null_values))
        if has_float:
            return None
        long_value_count = 0
        max_long_text_length = self.enum_config.get('long_text_length_threshold', 10)
        if self.language.lower() != 'chinese':
            max_long_text_length = max_long_text_length * 2
        for v in non_null_values:
            str_len = len(str(v))
            if str_len > max_long_text_length:
                long_value_count += 1
        if long_value_count > 0:
            long_value_ratio = long_value_count / len(non_null_values)
            original_values = non_null_values.copy()
            if long_value_ratio > self.enum_config.get('long_text_ratio_threshold', 0.6):
                stripped_values, prefix, suffix = self._strip_common_affixes(non_null_values)
                if stripped_values and len(stripped_values) >= 3:
                    non_null_values = stripped_values
                    long_value_count = sum((1 for v in stripped_values if len(str(v)) > self.enum_config.get('long_text_length_threshold', 10)))
                    long_value_ratio = long_value_count / len(stripped_values)
                    if long_value_ratio <= self.enum_config.get('long_text_ratio_threshold', 0.6):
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
        max_distinct_values = self.enum_config.get('max_distinct_values', 50)
        if unique_count > max_distinct_values or unique_count < 2:
            return None
        if total_count and total_count > 0:
            unique_ratio = unique_count / total_count
        else:
            unique_ratio = unique_count / len(non_null_values) if non_null_values else 0
        condition_a = False
        if unique_ratio >= 1.0:
            condition_a = True
        elif total_count > 500 and unique_ratio < 0.1:
            condition_a = True
        elif total_count <= 500 and unique_ratio < 0.2:
            condition_a = True
        condition_b = any((keyword in column_name_lower for keyword in self.enum_config['enum_keywords']))
        condition_c = self._is_enum_numeric(column_type, non_null_values)
        if condition_a or condition_b or condition_c:
            original_unique_values = list(set(original_values))
            str_values = [v for v in original_unique_values]
            self._enum_columns[column_name] = {'table_name': None, 'column_name': column_name, 'column_type': column_type, 'values': str_values}
            return {'values': str_values, 'is_explicit': False, 'unique_count': unique_count, 'unique_ratio': round(unique_ratio, 4)}
        return None

    def _is_enum_numeric(self, column_type: str, non_null_values: List) -> bool:
        """
            Decide whether a numeric column is an enum (status code).

            Rules:
            - all values are integers
            - distinct values <= 10
            - maximum value <= 100 (excludes identifiers and amounts)
            - the type must be INT

            Args:
                non_null_values: non-null sampled values

            Returns:
                Whether the column is a numeric enum.
            """
        if not non_null_values:
            return False
        if 'int' not in column_type:
            return False
        try:
            all_integers = all((isinstance(v, (int,)) for v in non_null_values))
            if all_integers:
                unique_vals = set(non_null_values)
                if len(unique_vals) <= 10 and max(unique_vals) <= 100:
                    return True
        except (TypeError, ValueError):
            pass
        return False

    def _strip_common_affixes(self, values: List[str], min_ratio: float=0.6, min_length: int=2) -> Tuple[List[str], str, str]:
        """
            Detect and strip a common prefix/suffix from string samples.

            A prefix or suffix shared by at least 60% of the samples is treated as common
            and removed.

            Args:
                values: string values
                min_ratio: minimum share of values that must carry the affix (default 60%)
                min_length: minimum affix length in characters (default 2)

            Returns:
                (processed values, stripped prefix, stripped suffix)
            """
        if not values or len(values) < 3:
            return (values, '', '')
        str_values = [str(v) for v in values if v is not None]
        if len(str_values) < 3:
            return (values, '', '')
        stripped_values = str_values.copy()
        prefix_removed = ''
        suffix_removed = ''
        max_suffix_len = max((len(v) for v in stripped_values)) if stripped_values else 15
        for suffix_len in range(min_length, min(max_suffix_len + 1, 15)):
            if len(stripped_values) < 3:
                break
            current_min_len = min((len(v) for v in stripped_values))
            if suffix_len > current_min_len:
                continue
            suffix_candidates = {}
            for v in stripped_values:
                suffix = v[-suffix_len:] if len(v) >= suffix_len else v
                suffix_candidates[suffix] = suffix_candidates.get(suffix, 0) + 1
            common_suffix = max(suffix_candidates.items(), key=lambda x: x[1])
            if common_suffix[1] / len(stripped_values) >= min_ratio:
                suffix_removed = common_suffix[0] + suffix_removed
                stripped_values = [v[:-suffix_len] if len(v) >= suffix_len else '' for v in stripped_values]
                stripped_values = [v for v in stripped_values if v]
        max_prefix_len = max((len(v) for v in stripped_values)) if stripped_values else 15
        for prefix_len in range(min_length, min(max_prefix_len + 1, 15)):
            if len(stripped_values) < 3:
                break
            current_min_len = min((len(v) for v in stripped_values))
            if prefix_len > current_min_len:
                continue
            prefix_candidates = {}
            for v in stripped_values:
                prefix = v[:prefix_len] if len(v) >= prefix_len else v
                prefix_candidates[prefix] = prefix_candidates.get(prefix, 0) + 1
            common_prefix = max(prefix_candidates.items(), key=lambda x: x[1])
            if common_prefix[1] / len(stripped_values) >= min_ratio:
                prefix_removed = common_prefix[0] + prefix_removed
                stripped_values = [v[prefix_len:] if len(v) >= prefix_len else '' for v in stripped_values]
                stripped_values = [v for v in stripped_values if v]
        return (stripped_values, prefix_removed, suffix_removed)

    def _clean_column_type(self, column_type: str) -> str:
        """
            Normalise a column type string.

            Steps:
            1. strip surrounding whitespace
            2. keep the first space-separated token
            3. drop parenthesised content (varchar(255) -> varchar)
            4. lower-case the result

            Args:
                column_type: raw column type

            Returns:
                The normalised column type.
            """
        if not column_type:
            return ''
        cleaned = column_type.strip()
        parts = cleaned.split()
        if parts:
            cleaned = parts[0]
        cleaned = re.sub('\\([^)]*\\)', '', cleaned)
        cleaned = re.sub('\\(.*', '', cleaned)
        cleaned = cleaned.lower()
        return cleaned

    def _get_asksql_column_type(self, col_type: str) -> str:
        if col_type in ['int', 'bigint', 'number', 'float', 'binary', 'bit', 'decimal', 'numeric', 'smallint', 'tinyint', 'real', 'double', 'integer']:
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
        """Return whether the column type is a datetime type."""
        for dt_type in self.datetime_config['datetime_types']:
            if dt_type in column_type:
                return True
        return False

    def _calculate_datetime_score(self, column_name: str, column_type: str, column: Dict) -> float:
        """Score the importance of a datetime column."""
        score = 0
        column_name_lower = column_name.lower()
        for keyword in self.datetime_config['preferred_keywords']:
            if keyword in column_name_lower:
                score += 30
                break
        for keyword in self.datetime_config['datetime_keywords']:
            if keyword in column_name_lower:
                score += 10
                break
        if not column.get('nullable', True):
            score += 15
        if column.get('primary_key', False):
            score += 5
        return score

    def _is_display_column(self, column_name: str, column_type: str, sample_values: List) -> bool:
        """
            Decide whether a column is a detail column (is_detail: true).

            Rules:
            1. the type is long text (longtext, varchar(>500), blob)
            2. average length > 200 and the name contains a descriptive keyword
            3. average length > 500
            4. exclusion: a name containing "id" is never a detail column
            """
        column_name_lower = column_name.lower()
        for exclude_keyword in self.display_config['exclude_keywords']:
            if exclude_keyword in column_name_lower:
                return False
        for long_type in self.display_config['long_text_types']:
            if long_type in column_type:
                return True
        varchar_match = re.search('varchar\\((\\d+)\\)', column_type)
        if varchar_match:
            varchar_length = int(varchar_match.group(1))
            if varchar_length > self.display_config['varchar_threshold']:
                return True
        if sample_values:
            str_values = [v for v in sample_values if v is not None and isinstance(v, str)]
            if str_values:
                stripped_values, prefix, suffix = self._strip_common_affixes(str_values)
                if stripped_values and len(stripped_values) >= 3:
                    str_values = stripped_values
                avg_length = sum((len(str(v)) for v in str_values)) / len(str_values)
                if avg_length > self.display_config['avg_length_threshold_unconditional']:
                    return True
                has_description_keyword = any((keyword in column_name_lower for keyword in self.display_config['description_keywords']))
                if avg_length > self.display_config['avg_length_threshold_with_keyword'] and has_description_keyword:
                    return True
        return False

    def _tokenize_column_name(self, column_name: str) -> List[str]:
        """
            Split a column name into tokens on underscores or camel-case boundaries.

            Args:
                column_name: column name

            Returns:
                List of tokens.
            """
        if not column_name or len(column_name) <= 1:
            return []
        column_lower = column_name.lower()
        tokens = []
        current_token = ''
        for i, char in enumerate(column_lower):
            if char == '_':
                if current_token:
                    tokens.append(current_token)
                    current_token = ''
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
            Detect whether a string column stores numbers implicitly.

            Returns True when more than 90% of the non-null samples parse as numbers.

            Args:
                sample_values: sampled values

            Returns:
                Whether the column is an implicit numeric string.
            """
        if not sample_values:
            return False
        non_null_values = [v for v in sample_values if v is not None]
        if not non_null_values:
            return False
        numeric_count = 0
        check_limit = min(100, len(non_null_values))
        numeric_pattern = re.compile('^[+-]?\\d+(\\.\\d+)?$')
        for i in range(check_limit):
            v = str(non_null_values[i])
            if numeric_pattern.match(v):
                numeric_count += 1
            else:
                return False
        return numeric_count / check_limit >= 0.9

    def _calculate_filter_constraint_score(self, column: Dict, unique_count: Optional[int], total_count: Optional[int]) -> float:
        """
            Compute the constraint factor.

            constraint factor = base score x selectivity coefficient
            selectivity coefficient = min(2, (distinct_count / total_rows) * 10)

            Args:
                column: column metadata
                unique_count: number of distinct values
                total_count: total row count

            Returns:
                Constraint factor score.
            """
        base_score = 0
        if column.get('primary_key', False):
            base_score = self.parameters['CONSTRAINT_CONFIG']['primary_key']
        elif column.get('foreign_key', False):
            base_score = self.parameters['CONSTRAINT_CONFIG']['foreign_key']
        elif column.get('unique_key', False):
            base_score = self.parameters['CONSTRAINT_CONFIG']['unique_key']
        elif column.get('indexed', False):
            base_score = self.parameters['CONSTRAINT_CONFIG']['index']
        else:
            base_score = self.parameters['CONSTRAINT_CONFIG']['no_index']
        if not total_count or total_count == 0 or (not unique_count):
            selectivity_coefficient = 0
        else:
            selectivity = unique_count / total_count
            selectivity_coefficient = min(2, selectivity * 10)
        return base_score * selectivity_coefficient

    def _calculate_filter_data_type_score(self, column_type: str, sample_values: List) -> float:
        """
            Compute the data-type factor.

            data-type factor = base type score x performance coefficient + implicit penalty

            Args:
                column_type: column type
                sample_values: sampled values

            Returns:
                Data-type factor score.
            """
        column_type_lower = column_type.lower()
        type_scores = self.parameters['FILTER_DATA_TYPE_CONFIG']['type_scores']
        base_score = 0
        is_string_type = False
        varchar_length = None
        for key, config in type_scores.items():
            if key == 'short_string':
                varchar_match = re.search('varchar\\((\\d+)\\)', column_type_lower)
                if varchar_match:
                    varchar_length = int(varchar_match.group(1))
                    if varchar_length <= config['max_length']:
                        base_score = config['score']
                        is_string_type = True
            elif key == 'long_text':
                for t in config['types']:
                    if t in column_type_lower:
                        base_score = config['score']
                        is_string_type = True
                        break
            else:
                for t in config['types']:
                    if t in column_type_lower:
                        base_score = config['score']
                        break
        if base_score == 0:
            base_score = type_scores.get('other', {}).get('score', 0)
        performance_coef = self.parameters['FILTER_DATA_TYPE_CONFIG']['performance_coefficient']['other']
        if any((t in column_type_lower for t in ['int', 'bigint', 'smallint', 'tinyint', 'decimal', 'float', 'double'])):
            performance_coef = self.parameters['FILTER_DATA_TYPE_CONFIG']['performance_coefficient']['numeric_datetime']
        elif any((t in column_type_lower for t in ['date', 'datetime', 'timestamp', 'time'])):
            performance_coef = self.parameters['FILTER_DATA_TYPE_CONFIG']['performance_coefficient']['numeric_datetime']
        elif 'enum' in column_type_lower or 'set' in column_type_lower:
            performance_coef = self.parameters['FILTER_DATA_TYPE_CONFIG']['performance_coefficient']['enum']
        score = base_score * performance_coef
        if is_string_type and base_score < 0 and sample_values:
            str_values = [v for v in sample_values if v is not None and isinstance(v, str)]
            if str_values:
                stripped_values, prefix, suffix = self._strip_common_affixes(str_values)
                if stripped_values and len(stripped_values) >= 3:
                    str_values = stripped_values
                avg_length = sum((len(v) for v in str_values)) / len(str_values)
                if avg_length <= self.parameters['FILTER_DATA_TYPE_CONFIG']['varchar_threshold']:
                    score = 0
                    is_string_type = False
        implicit_penalty = 0
        if is_string_type and sample_values:
            if self._check_implicit_numeric(sample_values):
                implicit_penalty = self.parameters['FILTER_DATA_TYPE_CONFIG']['implicit_numeric_penalty']
        return score + implicit_penalty

    def _calculate_filter_cardinality_score(self, unique_count: Optional[int], total_count: Optional[int], column_name: str, tokens: List[str]) -> float:
        """
            Compute the cardinality factor.

            cardinality factor = cardinality score x query-mode coefficient x detail penalty

            Args:
                unique_count: number of distinct values
                total_count: total row count
                column_name: column name
                tokens: tokenised column name

            Returns:
                Cardinality factor score.
            """
        if not total_count or total_count == 0 or (not unique_count):
            return 0
        selectivity = unique_count / total_count
        thresholds = self.parameters['CARDINALITY_CONFIG']['selectivity_thresholds']
        scores = self.parameters['CARDINALITY_CONFIG']['cardinality_scores']
        if total_count < self.parameters['CARDINALITY_CONFIG']['small_sample_threshold']:
            high_threshold = self.parameters['CARDINALITY_CONFIG']['small_sample_high_threshold']
        else:
            high_threshold = thresholds['high']
        if selectivity >= high_threshold:
            cardinality_score = scores['high']
        elif selectivity >= thresholds['low']:
            cardinality_score = selectivity * scores['medium_multiplier']
        else:
            cardinality_score = selectivity * scores['low_multiplier']
        query_mode_coefs = self.parameters['CARDINALITY_CONFIG']['query_mode_coefficients']
        column_name_lower = column_name.lower()
        max_coef = 1.0
        for mode, config in query_mode_coefs.items():
            for keyword in config['keywords']:
                if keyword in column_name_lower:
                    max_coef = max(max_coef, config['coefficient'])
                    break
        has_detail_keyword = False
        detail_keywords = self.parameters['FILTER_KEYWORD_CONFIG']['detail']['keywords']
        strong_detail_keywords = self.parameters['FILTER_KEYWORD_CONFIG']['strong_detail']['keywords']
        for token in tokens:
            if token in detail_keywords or token in strong_detail_keywords:
                has_detail_keyword = True
                break
        has_exact_match = any((kw in column_name_lower for kw in query_mode_coefs['exact_match']['keywords']))
        if has_detail_keyword and (not has_exact_match):
            cardinality_score *= self.parameters['CARDINALITY_CONFIG']['detail_penalty_coefficient']
        return cardinality_score * max_coef

    def _calculate_filter_keyword_score(self, tokens: List[str]) -> float:
        """
            Compute the keyword-match factor.

            keyword factor = sum of keyword scores by level + synonym bonus
            The score is capped to the range -12..+12.

            Args:
                tokens: tokenised column name

            Returns:
                Keyword-match factor score.
            """
        if not tokens:
            return 0
        keyword_config = self.parameters['FILTER_KEYWORD_CONFIG']
        synonyms = keyword_config['synonyms']
        level1_keywords = keyword_config['level1_filter']['keywords']
        level2_keywords = keyword_config['level2_filter']['keywords']
        level3_keywords = keyword_config['level3_filter']['keywords']
        detail_keywords = keyword_config['detail']['keywords']
        strong_detail_keywords = keyword_config['strong_detail']['keywords']
        score = 0
        has_level1 = False
        has_level2_or_level3 = False
        for token in tokens:
            if token in level1_keywords:
                score += keyword_config['level1_filter']['score']
                has_level1 = True
            elif token in level2_keywords:
                score += keyword_config['level2_filter']['score']
                has_level2_or_level3 = True
            elif token in level3_keywords:
                score += keyword_config['level3_filter']['score']
                has_level2_or_level3 = True
            elif token in detail_keywords:
                score += keyword_config['detail']['score']
            elif token in strong_detail_keywords:
                score += keyword_config['strong_detail']['score']
            else:
                for syn_keyword, syn_values in synonyms.items():
                    if token in syn_values:
                        if syn_keyword in level1_keywords:
                            score += keyword_config['level1_filter']['score']
                            has_level1 = True
                        elif syn_keyword in level2_keywords:
                            score += keyword_config['level2_filter']['score']
                            has_level2_or_level3 = True
                        elif syn_keyword in level3_keywords:
                            score += keyword_config['level3_filter']['score']
                            has_level2_or_level3 = True
                        break
        if has_level1 and has_level2_or_level3:
            score += keyword_config['bonus_score']
        max_score = keyword_config['score_limits']['max']
        min_score = keyword_config['score_limits']['min']
        return max(min_score, min(max_score, score))

    def _calculate_filter_null_penalty(self, null_count: Optional[int], total_count: Optional[int], column: Dict) -> float:
        """
            Compute the null-ratio penalty.

            null penalty = banded deduction + primary-key penalty, halved for optional fields

            Args:
                null_count: number of nulls
                total_count: total row count
                column: column metadata

            Returns:
                Null-ratio penalty (a negative score).
            """
        if not total_count or total_count == 0:
            null_rate = 1.0
        else:
            null_rate = (null_count or 0) / total_count
        penalty_config = self.parameters['NULL_PENALTY_CONFIG']['penalty_thresholds']
        penalty = 0
        for threshold in penalty_config:
            if threshold['min'] < null_rate <= threshold['max']:
                penalty = threshold['penalty']
                break
        is_pk_or_fk = column.get('primary_key', False) or column.get('foreign_key', False)
        if is_pk_or_fk and null_count and (null_count > 0):
            penalty = self.parameters['NULL_PENALTY_CONFIG']['primary_key_penalty']
        column_name_lower = column.get('name', '').lower()
        optional_keywords = self.parameters['NULL_PENALTY_CONFIG']['optional_keywords']
        has_optional_keyword = any((kw in column_name_lower for kw in optional_keywords))
        if has_optional_keyword and penalty < 0:
            penalty = int(penalty / 2)
        return float(penalty)

    def _calculate_filter_length_penalty(self, sample_values: List) -> float:
        """
            Compute the average-length penalty (string columns only).

            length penalty = min(10, average length / 100)

            Args:
                sample_values: sampled values

            Returns:
                Average-length penalty (a negative score).
            """
        if not sample_values:
            return 0
        str_values = [v for v in sample_values if v is not None and isinstance(v, str)]
        if not str_values:
            return 0
        stripped_values, prefix, suffix = self._strip_common_affixes(str_values)
        if stripped_values and len(stripped_values) >= 3:
            str_values = stripped_values
        total_length = sum((len(v) for v in str_values))
        avg_length = total_length / len(str_values)
        config = self.parameters['FILTER_LENGTH_PENALTY_CONFIG']
        penalty = min(config['max_penalty'], int(avg_length / 100))
        return float(-penalty)

    def _is_filter_column(self, column_name: str, column_type: str, sample_values: List, unique_count: Optional[int], total_count: Optional[int], null_count: Optional[int]=0, column: Dict=None) -> bool:
        """
            Decide whether a column is a filter column (is_filter: true).

            total score = constraint + data-type + cardinality + keyword + null penalty
                          - average-length penalty

            Classification:
            - filter column: total score >= 8
            - detail column: total score < 8 and the detail conditions hold

            Args:
                column_name: column name
                column_type: column type
                sample_values: sampled values
                unique_count: number of distinct values
                total_count: total row count
                null_count: number of nulls
                column: full column metadata

            Returns:
                Whether the column is a filter column.
            """
        if column is None:
            column = {'name': column_name, 'type': column_type}
        tokens = self._tokenize_column_name(column_name)
        constraint_score = self._calculate_filter_constraint_score(column, unique_count, total_count)
        data_type_score = self._calculate_filter_data_type_score(column_type, sample_values)
        cardinality_score = self._calculate_filter_cardinality_score(unique_count, total_count, column_name, tokens)
        keyword_score = self._calculate_filter_keyword_score(tokens)
        null_penalty = self._calculate_filter_null_penalty(null_count, total_count, column)
        length_penalty = self._calculate_filter_length_penalty(sample_values)
        total_score = constraint_score + data_type_score + cardinality_score + keyword_score + null_penalty - length_penalty
        return total_score >= self.parameters['FILTER_THRESHOLD']['filter_threshold']

    def _get_filter_column_detail(self, column_name: str, column_type: str, sample_values: List, unique_count: Optional[int], total_count: Optional[int], null_count: Optional[int]=0, column: Dict=None) -> Dict[str, Any]:
        """Return the per-factor score breakdown behind the filter-column decision."""
        if column is None:
            column = {'name': column_name, 'type': column_type}
        tokens = self._tokenize_column_name(column_name)
        constraint_score = self._calculate_filter_constraint_score(column, unique_count, total_count)
        data_type_score = self._calculate_filter_data_type_score(column_type, sample_values)
        cardinality_score = self._calculate_filter_cardinality_score(unique_count, total_count, column_name, tokens)
        keyword_score = self._calculate_filter_keyword_score(tokens)
        null_penalty = self._calculate_filter_null_penalty(null_count, total_count, column)
        length_penalty = self._calculate_filter_length_penalty(sample_values)
        total_score = constraint_score + data_type_score + cardinality_score + keyword_score + null_penalty - length_penalty
        threshold = self.parameters['FILTER_THRESHOLD']['filter_threshold']
        is_filter = total_score >= threshold
        property_value = 'normal' if is_filter else 'detail_only'
        return {'column_name': column_name, 'column_type': column_type, 'constraint_score': constraint_score, 'data_type_score': data_type_score, 'cardinality_score': cardinality_score, 'keyword_score': keyword_score, 'null_penalty': null_penalty, 'length_penalty': length_penalty, 'total_score': total_score, 'threshold': threshold, 'property': property_value, 'unique_count': unique_count, 'total_count': total_count, 'null_count': null_count, 'tokens': tokens}

    def _save_filter_detail_json(self, table_name, field_knowledge_list, columns):
        details = []
        for column in columns:
            detail = self._get_filter_column_detail(column['name'], self._clean_column_type(column['type']),
                column.get('sample_values', []), column.get('unique_count'), column.get('total_count'),
                column.get('null_count', 0), column)
            details.append(detail)
        self.filter_details[table_name] = details
        if self.diagnostics is not None:
            path = Path(self.diagnostics)
            path.mkdir(parents=True, exist_ok=True)
            target = path / f'table_{len(self.filter_details)}_filter_detail.json'
            target.write_text(json.dumps({'table': table_name, 'details': details}, ensure_ascii=False,
                                        indent=2, default=json_default), encoding='utf-8')

    def generate_yaml(self, output_path=None):
        from .dd_export import render_knowledge
        import yaml
        document = render_knowledge(self.generate_knowledge(), source_id=self.data['source_id'],
                                    database_type=self.data['database_type'])
        content = yaml.safe_dump(document, allow_unicode=True, sort_keys=False)
        if output_path is not None:
            with Path(output_path).open('x', encoding='utf-8', newline='\n') as stream:
                stream.write(content)
        return content

    def generate_json(self, output_path=None):
        content = json.dumps(self.generate_knowledge(), ensure_ascii=False, indent=2, default=json_default)
        if output_path is not None:
            with Path(output_path).open('x', encoding='utf-8') as stream:
                stream.write(content)
        return content

    def enrich_from_database(self, reader, sample_size=None):
        if sample_size is None:
            sample_size = self.parameters['SAMPLE_CONFIG']['default_sample_size']
        original = reader.sample_size
        try:
            reader.sample_size = sample_size
            self.data = reader.read_with_samples()
            self.tables = self.data['tables']
            self._enum_by_table = {}
            self._enum_columns = {}
        finally:
            reader.sample_size = original
