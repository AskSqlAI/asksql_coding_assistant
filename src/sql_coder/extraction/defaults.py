# -*- coding: utf-8 -*-
"""
Configuration values for database knowledge discovery.

This module holds the thresholds used for enum detection, filter-column scoring,
detail-column detection and datetime-column detection. Each group is documented
below so that maintainers can see what a parameter changes.

## Parameter groups

### 1. ENUM_CONFIG - enum detection
    - max_unique_values: maximum distinct values for the cardinality rule (condition A)
    - max_unique_ratio: maximum distinct ratio for the cardinality rule (condition A)
    - enum_keywords: field-name keywords that mark an enum (condition B)
    - max_keyword_unique_values: maximum distinct values for keyword fields (condition B)
    - max_distinct_values: hard cap on the number of enum values
    - person_name_keywords: person-name keywords (exclusion list)
    - sample_size: number of sampled rows
    - long_text_length_threshold: length above which a value counts as long text
    - long_text_ratio_threshold: ratio of long values that triggers prefix/suffix handling

### 2. DISPLAY_CONFIG - detail-column detection
    - long_text_types: data types treated as long text
    - varchar_threshold: varchar length above which the column counts as long text
    - description_keywords: descriptive keywords that relax the length requirement
    - exclude_keywords: keywords that disqualify a column as a detail column
    - avg_length_threshold_with_keyword: average-length threshold when a description keyword matches
    - avg_length_threshold_unconditional: average-length threshold without keywords

### 3. FILTER_CONFIG - base filter-column settings
    - cardinality_threshold: cardinality threshold for filter suitability
    - filter_keywords: filter-column keywords
    - numeric_types: numeric data types

### 4. DATETIME_CONFIG - datetime-column detection
    - datetime_types: datetime data types
    - datetime_keywords: datetime field keywords
    - preferred_keywords: keywords that make a datetime column preferred

### 5. SAMPLE_CONFIG - sampling
    - default_sample_size: default sample size
    - max_sample_size: maximum sample size

### 6. CONSTRAINT_CONFIG - constraint factor
    constraint factor = base score x selectivity coefficient
    - primary_key: base score for a primary key
    - foreign_key: base score for a foreign key
    - unique_key: base score for a unique key
    - index: base score for an indexed column
    - no_index: base score for an unindexed column

### 7. FILTER_DATA_TYPE_CONFIG - data-type factor
    data-type factor = base type score x performance coefficient + implicit-conversion penalty
    - type_scores: base score per data type
    - performance_coefficient: performance coefficient per type
    - implicit_numeric_penalty: penalty for implicit numeric conversion
    - varchar_threshold: varchar length threshold used to detect long text

### 8. CARDINALITY_CONFIG - cardinality factor
    cardinality factor = cardinality score x query-mode coefficient x detail penalty
    - selectivity_thresholds: selectivity thresholds (high/low)
    - cardinality_scores: score per cardinality bucket
    - query_mode_coefficients: coefficient per query mode
    - detail_penalty_coefficient: penalty for detail columns
    - small_sample_threshold: small-sample threshold
    - small_sample_high_threshold: high-selectivity threshold for small samples

### 9. FILTER_KEYWORD_CONFIG - keyword factor
    keyword factor = token match score + synonym bonus - detail penalty
    - level1_filter: primary filter keywords (high relevance)
    - level2_filter: secondary filter keywords (medium relevance)
    - level3_filter: tertiary filter keywords (low relevance)
    - detail: detail-column keywords
    - strong_detail: strong detail-column keywords
    - synonyms: synonym table
    - bonus_score: synonym bonus
    - score_limits: score caps

### 10. NULL_PENALTY_CONFIG - null penalty
    null penalty = penalty score derived from the null ratio
    - penalty_thresholds: null-ratio to penalty mapping
    - primary_key_penalty: extra penalty for primary keys
    - optional_keywords: keywords for optional fields

### 11. FILTER_LENGTH_PENALTY_CONFIG - length penalty
    length penalty = min(10, average length / 100)
    - penalty_per_100_chars: penalty per 100 characters
    - max_penalty: maximum penalty

### 12. FILTER_THRESHOLD - filter-column decision
    total score = constraint + data type + cardinality + keyword + null penalty - length penalty
    A column is a filter column when total score >= threshold.
    - filter_threshold: decision threshold
    - detail_conditions: conditions for detail columns
"""

ENUM_CONFIG = {
    "max_unique_values": 20,
    "max_unique_ratio": 0.05,
    "enum_keywords": [
        "status", "type", "flag", "state", "category", "mode",
        "状态", "类型", "标识", "类别", "模式"
    ],
    "max_keyword_unique_values": 50,
    "max_distinct_values": 50,
    "person_name_keywords": [
        "owner", "user", "person", "employee", "staff", "customer", "client",
        "负责人", "用户", "员工", "客户", "联系人", "创建人", "修改人"
    ],
    "sample_size": 2000,
    "long_text_length_threshold": 10,
    "long_text_ratio_threshold": 0.6
}

DISPLAY_CONFIG = {
    "long_text_types": ["longtext", "blob", "mediumtext", "longvarchar"],
    "varchar_threshold": 500,
    "description_keywords": [
        "desc", "description", "content", "detail", "remark",
        "comment", "note", "描述", "详情", "备注", "说明"
    ],
    "exclude_keywords": ["id", "ID"],
    "avg_length_threshold_with_keyword": 200,
    "avg_length_threshold_unconditional": 500
}

FILTER_CONFIG = {
    "cardinality_threshold": 0.1,
    "filter_keywords": [
        "id", "code", "type", "status", "no", "num",
        "编号", "类型", "状态", "号码"
    ],
    "numeric_types": ["int", "bigint", "smallint", "tinyint", "decimal", "float", "double", "number"]
}

DATETIME_CONFIG = {
    "datetime_types": ["date", "datetime", "timestamp", "time"],
    "datetime_keywords": [
        "date", "time", "at", "created", "updated", "modified",
        "日期", "时间", "创建", "更新", "修改"
    ],
    "preferred_keywords": [
        "signing", "order", "transaction", "create", "effective",
        "签约", "订单", "交易", "生效", "开始", "结束"
    ]
}

SAMPLE_CONFIG = {
    "default_sample_size": 1000,
    "max_sample_size": 10000
}

CONSTRAINT_CONFIG = {
    "primary_key": 10,
    "foreign_key": 8,
    "unique_key": 6,
    "index": 4,
    "no_index": 0
}

FILTER_DATA_TYPE_CONFIG = {
    "type_scores": {
        "status_code": {"types": ["tinyint", "smallint"], "score": 4},
        "id_class": {"types": ["int", "bigint"], "score": 6},
        "decimal": {"types": ["decimal", "float", "double", "numeric", "real"], "score": 5},
        "datetime": {"types": ["date", "datetime", "timestamp", "time"], "score": 5},
        "enum": {"types": ["enum", "set"], "score": 5},
        "boolean": {"types": ["bit", "boolean"], "score": 4},
        "short_string": {"types": ["text", "char", "varchar"], "max_length": 100, "score": 3},
        "long_text": {"types": ["longtext", "blob", "mediumtext"], "score": -3},
        "other": {"types": ["json", "geometry"], "score": -2}
    },
    "performance_coefficient": {
        "numeric_datetime": 1.5,
        "enum": 1.2,
        "other": 1.0
    },
    "implicit_numeric_penalty": -3,
    "varchar_threshold": 500
}

CARDINALITY_CONFIG = {
    "selectivity_thresholds": {
        "high": 0.8,
        "low": 0.1
    },
    "cardinality_scores": {
        "high": 12,
        "medium_multiplier": 12,
        "low_multiplier": 5
    },
    "query_mode_coefficients": {
        "exact_match": {"keywords": ["id", "code", "no", "key"], "coefficient": 1.2},
        "category": {"keywords": ["type", "status", "category", "class"], "coefficient": 0.8},
        "range_query": {"keywords": ["time", "date", "start", "end"], "coefficient": 0.7}
    },
    "detail_penalty_coefficient": 0.3,
    "small_sample_threshold": 1000,
    "small_sample_high_threshold": 0.5
}

FILTER_KEYWORD_CONFIG = {
    "level1_filter": {"keywords": ["id", "code", "no", "key"], "score": 4},
    "level2_filter": {"keywords": ["name", "title", "type", "status", "flag", "time", "date"], "score": 3},
    "level3_filter": {"keywords": ["create", "created", "update", "updated", "modify", "modified", "is_", "has_"], "score": 2},
    "detail": {"keywords": ["desc", "description", "remark", "comment", "note", "content", "detail"], "score": -3},
    "strong_detail": {"keywords": ["text", "body", "html", "json", "xml", "intro", "summary"], "score": -4},
    "synonyms": {
        "status": ["state", "phase", "stage"],
        "name": ["title", "label", "caption"],
        "type": ["category", "class", "kind"],
        "code": ["num", "number"]
    },
    "bonus_score": 1,
    "score_limits": {"max": 12, "min": -12}
}

NULL_PENALTY_CONFIG = {
    "penalty_thresholds": [
        {"min": 0.8, "max": 1.0, "penalty": -4},
        {"min": 0.5, "max": 0.8, "penalty": -2},
        {"min": 0.2, "max": 0.5, "penalty": -1},
        {"min": 0.0, "max": 0.2, "penalty": 0}
    ],
    "primary_key_penalty": -5,
    "optional_keywords": ["optional", "description", "remark"]
}

FILTER_LENGTH_PENALTY_CONFIG = {
    "penalty_per_100_chars": 1,
    "max_penalty": 10
}

FILTER_THRESHOLD = {
    "filter_threshold": 8,
    "detail_conditions": {
        "long_text_max_length": 500,
        "detail_keyword_avg_length": 100,
        "unconditional_avg_length": 500
    }
}
