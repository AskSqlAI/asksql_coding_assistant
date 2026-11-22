from copy import deepcopy
from . import defaults
from ..errors import ContractError


GROUPS = (
    "ENUM_CONFIG", "DISPLAY_CONFIG", "FILTER_CONFIG", "DATETIME_CONFIG",
    "SAMPLE_CONFIG", "CONSTRAINT_CONFIG", "FILTER_DATA_TYPE_CONFIG",
    "CARDINALITY_CONFIG", "FILTER_KEYWORD_CONFIG", "NULL_PENALTY_CONFIG",
    "FILTER_LENGTH_PENALTY_CONFIG", "FILTER_THRESHOLD",
)


def merge_known(base, supplied, path="scan.knowledge"):
    if not isinstance(supplied, dict):
        raise ContractError(f"{path} must be a mapping")
    for key, value in supplied.items():
        if key not in base and path != "scan.knowledge.FILTER_KEYWORD_CONFIG.synonyms":
            raise ContractError(f"Unknown extraction parameter: {path}.{key}")
        if key in base and isinstance(base[key], dict):
            merge_known(base[key], value, path + "." + key)
        else:
            base[key] = deepcopy(value)
    return base


class ExtractionParameters(dict):
    """Independent per-generator copy of all original groups, with explicit overrides."""
    def __init__(self, supplied=None):
        super().__init__({name: deepcopy(getattr(defaults,name)) for name in GROUPS})
        if supplied is not None:
            merge_known(self,supplied)
