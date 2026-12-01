"""Single database -> knowledge -> DD snapshot -> convert_dd_to_yaml pipeline."""
from .extraction.data_source import DatabaseReader
from .extraction.knowledge import DatabaseKnowledgeGenerator
from .extraction.dd_export import render_knowledge


def scan(config, *, database=None, schemas=None, tables=None, sample_rows=None, enrich=False, model=None,
         progress=None):
    if enrich:
        from .errors import ContractError
        raise ContractError("--enrich is unavailable for source-equivalent YAML export")
    options = config.data.get("scan", {})
    reader_options = dict(options.get("reader", {}))
    # Follow the original DatabaseReader default; explicit zero disables sampling.
    reader_options.setdefault("sample_size", 2000)
    if sample_rows is not None:
        reader_options["sample_size"] = sample_rows
    if schemas is not None:
        reader_options["schemas"] = schemas
    if tables is not None:
        reader_options["tables"] = tables
    report = progress or (lambda step, done, total: None)
    reader = DatabaseReader(config, database=database, **reader_options)
    try:
        report("connect", 0, 1)
        inventory = reader.read()
        names = inventory["table_names"]
        # The table list is what the progress bar can honestly report before any column is read.
        report("tables", len(names), len(names))
        data = reader.read_with_samples(
            names, progress=lambda done, total: report("columns", done, total))
    finally:
        reader.close()
    generator_options = dict(options.get("generator", {}))
    generator_options.setdefault("model_name", data["source_id"])
    diagnostics = options.get("diagnostics")
    # print(data)
    generator = DatabaseKnowledgeGenerator(data, parameters=options.get("knowledge"),
        diagnostics=config.path(diagnostics) if diagnostics is not None else None,
        **generator_options)
    knowledge = generator.generate_knowledge()
    document = render_knowledge(knowledge, source_id=data["source_id"], database_type=data["database_type"])
    return document
