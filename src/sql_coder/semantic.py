from copy import deepcopy
from pathlib import Path
import yaml
from .errors import ContractError


class SemanticCatalog:
    def __init__(self, semantic, *, source_id=None, dialect=None):
        if not isinstance(semantic, dict) or semantic.get("version") != "0.0.1":
            raise ContractError("semantic YAML version must be '0.0.1'")
        self.document = deepcopy(semantic)
        model = self.document["semantic_model"]
        declared = model.get("source_id")
        if declared is None and source_id is None:
            raise ContractError("Semantic file has no source_id; rescan it", semantic=model.get("name"))
        if declared is not None and source_id is not None and declared != source_id:
            raise ContractError("Semantic source_id differs from runtime database",
                                declared=declared, expected=source_id)
        self.source_id = source_id or declared
        if dialect is not None and semantic.get("database_type", dialect) != dialect:
            raise ContractError("Semantic database_type differs from runtime database")
        # Native AskSQL tables are the canonical scan output. The old standalone
        # example's datasets shape remains readable, with no second scan writer.
        if "tables" in model:
            if not isinstance(model["tables"], dict):
                raise ContractError("semantic_model.tables must be a mapping")
            self.schema = model
        else:
            self.schema = {**model, "tables": {d["source"]:d for d in model["datasets"]}}

    @classmethod
    def from_file(cls, path, **binding):
        return cls(yaml.safe_load(Path(path).read_text(encoding="utf-8")), **binding)

    def load(self, *unused):
        return self.schema
