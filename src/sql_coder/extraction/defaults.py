# -*- coding: utf-8 -*-
"""
数据库知识发现配置参数

本配置文件包含枚举值识别、筛选列判断、展示列判断、时间列判断等相关配置参数。
每个配置项都附带详细说明，便于开发和维护人员理解各参数的作用。

## 配置项说明

### 1. ENUM_CONFIG - 枚举值识别配置
    - max_unique_values: 枚举判断的最大唯一值数量（条件A）
    - max_unique_ratio: 枚举判断的最大唯一值占比（条件A）
    - enum_keywords: 枚举字段名关键词列表（条件B）
    - max_keyword_unique_values: 含关键词字段的最大唯一值数量（条件B）
    - max_distinct_values: 枚举值的最大个数限制
    - person_name_keywords: 人名相关关键词（排除列表）
    - sample_size: 样本数据采集数量
    - long_text_length_threshold: 长文本长度阈值（超过此长度视为长文本）
    - long_text_ratio_threshold: 长文本占比阈值（超过此比例触发前后缀处理）

### 2. DISPLAY_CONFIG - 展示列(详情列)判断配置
    - long_text_types: 长文本数据类型列表
    - varchar_threshold: varchar类型长度阈值（超过此长度视为长文本）
    - description_keywords: 描述性关键词列表（含此关键词时降低长度要求）
    - exclude_keywords: 排除关键词列表（含此关键词不判定为详情列）
    - avg_length_threshold_with_keyword: 含描述关键词时的平均长度阈值
    - avg_length_threshold_unconditional: 无条件平均长度阈值

### 3. FILTER_CONFIG - 筛选列基础配置
    - cardinality_threshold: 基数阈值（用于判断字段是否适合筛选）
    - filter_keywords: 筛选列关键词列表
    - numeric_types: 数值类型列表

### 4. DATETIME_CONFIG - 时间列判断配置
    - datetime_types: 时间类型列表
    - datetime_keywords: 时间字段关键词列表
    - preferred_keywords: 优先时间字段关键词列表

### 5. SAMPLE_CONFIG - 样本采集配置
    - default_sample_size: 默认样本大小
    - max_sample_size: 最大样本大小

### 6. CONSTRAINT_CONFIG - 约束因子配置
    约束因子 = 基础分 × 选择性系数
    - primary_key: 主键基础分
    - foreign_key: 外键基础分
    - unique_key: 唯一键基础分
    - index: 索引基础分
    - no_index: 无索引基础分

### 7. FILTER_DATA_TYPE_CONFIG - 数据类型因子配置
    数据类型因子 = 基础类型分 × 性能系数 + 隐式转换惩罚
    - type_scores: 各数据类型的基础分配置
    - performance_coefficient: 各类型性能系数
    - implicit_numeric_penalty: 隐式数字惩罚分
    - varchar_threshold: varchar长度阈值（用于判断是否为长文本）

### 8. CARDINALITY_CONFIG - 基数因子配置
    基数因子 = 基数分 × 查询模式系数 × 详情惩罚系数
    - selectivity_thresholds: 选择性阈值（high/low）
    - cardinality_scores: 基数分配置
    - query_mode_coefficients: 查询模式系数配置
    - detail_penalty_coefficient: 详情惩罚系数
    - small_sample_threshold: 小样本阈值
    - small_sample_high_threshold: 小样本高选择性阈值

### 9. FILTER_KEYWORD_CONFIG - 关键词因子配置
    关键词匹配因子 = 分词后匹配得分 + 同义词加分 - 详情惩罚
    - level1_filter: 一级筛选关键词（高相关性）
    - level2_filter: 二级筛选关键词（中等相关性）
    - level3_filter: 三级筛选关键词（低相关性）
    - detail: 详情列关键词
    - strong_detail: 强详情列关键词
    - synonyms: 同义词配置
    - bonus_score: 同义词加分
    - score_limits: 得分限制

### 10. NULL_PENALTY_CONFIG - 空值惩罚配置
    空值率惩罚 = 根据空值率区间确定惩罚分
    - penalty_thresholds: 空值率与惩罚分对应关系
    - primary_key_penalty: 主键额外惩罚
    - optional_keywords: 可选字段关键词

### 11. FILTER_LENGTH_PENALTY_CONFIG - 长度惩罚配置
    长度惩罚 = min(10, 平均长度 / 100)
    - penalty_per_100_chars: 每100字符惩罚分
    - max_penalty: 最大惩罚分

### 12. FILTER_THRESHOLD - 筛选列判断阈值配置
    综合评分 = 约束因子 + 数据类型因子 + 基数因子 + 关键词匹配因子 + 空值率惩罚 - 平均长度惩罚
    筛选列判定：总分 ≥ 阈值
    - filter_threshold: 筛选列判定阈值
    - detail_conditions: 详情列判定条件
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
