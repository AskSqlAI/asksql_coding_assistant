"""Small prompt profiles; SP parameters remain natural-language requirements."""
from .sql_coder_contracts import CoderError

SP_RULES = """
The user selected stored-procedure (SP) authoring. Guide them to parameterize meaningful
business scope and write controls, using natural language and the existing clarification
hook when an essential choice is unclear. Do not require a parameter form, fixed names,
JSON contract, types/defaults checklist or mandatory complete parameter specification.
Accept incremental development: propose sensible parameters, distinguish suggestions from
human confirmations, and let the user add, rename, remove or change parameters later.
Do not repeatedly ask answered questions or demand irrelevant parameters for read-only SPs.
For writing procedures recommend a preview branch with no business INSERT/UPDATE/DELETE
and an explicit execution parameter; discuss missing material choices rather than silently
assuming human approval. Use dialect-appropriate syntax and transaction behavior, not a
universal execute-and-rollback template. Existing parameters must actually constrain SQL.
Decompose business data selection, joins, aggregation and candidate-row queries into query
nodes; generate those with generate_sql, then compose DML/control flow/procedure wrapping
with write_sql. Do not invent dummy queries for a procedure with no business read.
Pure syntax/comment fixes can reuse existing queries. Changed query logic needs generation.
Pass complete requirements, parameters in natural language and upstream SQL to the stateless
generator. Never fetch business rows. In Plan mode publish query/model dependencies for
human review before initial generation. Once approved and implemented, revise the current
procedure directly for SQL changes, including scope or execution behavior changes. Return to
planning only when the user explicitly asks to change the Plan or its analysis steps.
"""


def profile_rules(context):
    rules = SP_RULES if context.coding_profile == "sp" else ""
    if context.deliverable() == "explain":
        rules += "\nExplicit SQL EXPLAIN intent: explain the selected SQL, not database EXPLAIN. " \
                 "Only read metadata/history, clarify if essential, and reply. Never write, restore, " \
                 "publish a Plan, commit or execute SQL. Preserve any pending review."
    elif context.request_intent == "sql_fix":
        target = "revise the current complete SQL" if context.has_sql else \
                 "produce the complete corrected SQL with write_sql"
        rules += f"\nExplicit SQL FIX intent: {target} using the user request and matching " \
                 "debug evidence if present. Execution is not a prerequisite. Do not invent errors or " \
                 "claim successful execution. A selection locates the issue; return the full artifact. " \
                 "If neither a useful request nor matching error identifies an issue, clarify first."
    return rules


def resolve_target(sql, version, raw):
    if not isinstance(raw, dict):
        raise CoderError("Invalid SQL target format", code="SQL_TARGET_INVALID")
    # A checkpoint stored while the workspace had no SQL carries reference=None ("no baseline
    # yet"). Treat that as unspecified, otherwise resuming a clarification fails the version check
    # before the agent gets to write anything. A workspace with no version has nothing to point at,
    # so the default is None rather than a sql_v0 that can never be valid.
    if not version:
        reference = None
    else:
        reference = raw.get("reference") or f"sql_v{version}"
        if reference != f"sql_v{version}":
            raise CoderError("The SQL target version changed; select it again", code="SQL_TARGET_VERSION_CHANGED")
    start, end = raw.get("start", 0), raw.get("end", len(sql))
    if (type(start) is not int or type(end) is not int or
            not 0 <= start <= end <= len(sql)):
        raise CoderError("Invalid SQL selection", code="SQL_TARGET_SELECTION_INVALID")
    if start == end:
        start, end = 0, len(sql)
    return {"reference": reference, "start": start, "end": end,
            "sql": sql[start:end], "is_selection": start != 0 or end != len(sql)}
