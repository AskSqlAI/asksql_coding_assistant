"""Coder configuration and tools for the project's existing SmartAgent.

There is deliberately no Coder execution loop in this module.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from ..agent.agent import SmartAgent, Step
from ..agent.progress import AgentProgressError, ProgressGuard, RunBudget, fingerprint, progress_value
from ..agent.policy import AgentPolicy
from ..agent.tools import Tool
from ..agent.tools.result_adapter import StructuredResultAdapter
from .sql_coder_contracts import (
    CoderError, extract_generated_sql, merge_confirmed, normalize_graph, normalize_coder_questions,
    preserve_unchanged_node_ids,
)
from .sql_coder_hooks import CoderWorkspaceHookStore, build_coder_hook_registry
from .sql_coder_history import sql_version
from ..compat import invoke as db_thread
from ..i18n import i18n
from ..errors import ContractError
from ..memory_content import MEMORY_CONTEXT_GUIDANCE
from ..serialization import json_default


class CoderCancelled(Exception):
    pass


def coder_lang(context) -> str:
    """Normalized request language for this run ('english' by default)."""
    return i18n.normalize_lang(getattr(context, "output_lang", None) or "english")


def coder_t(context, key, **params):
    return i18n.t(key, coder_lang(context), **params)


def target_language_name(lang) -> str:
    """Human-readable language name for prompts, e.g. 'Chinese' / 'English'."""
    return "Chinese" if i18n.normalize_lang(lang) == "chinese" else "English"


def render_plan_tree(graph: dict, lang: str = "english") -> str:
    lines = ["```text", i18n.t("coder_plan_tree_title", lang)]
    nodes = graph["nodes"]
    for index, node in enumerate(nodes):
        last = index == len(nodes) - 1
        prefix = "   " if last else "│  "
        keywords = " / ".join(node["keywords"]) or "SQL"
        lines.append(f"{'└─' if last else '├─'} {node['id']} {node['title']} [{node['kind']}] [{keywords}]")
        lines.append(f"{prefix}├─ {i18n.t('coder_plan_node_question', lang)}：{node['question']}")
        lines.append(f"{prefix}├─ {i18n.t('coder_plan_node_inputs', lang)}：{node['inputs'] or i18n.t('coder_plan_none', lang)}")
        lines.append(f"{prefix}├─ {i18n.t('coder_plan_node_outputs', lang)}：{node['outputs'] or i18n.t('coder_plan_outputs_default', lang)}")
        lines.append(f"{prefix}└─ {i18n.t('coder_plan_node_depends', lang)}：{', '.join(node['depends_on']) or i18n.t('coder_plan_none', lang)}")
    for edge in graph.get("edges", []):
        if edge["type"] != "depends_on":
            lines.append(f"{i18n.t('coder_plan_edge', lang)}：{edge['from']} → {edge['to']} ({edge['type']})")
    return "\n".join(lines + ["```", "", i18n.t("coder_plan_review_hint", lang)])


@dataclass
class CoderContext:
    source_id: str
    actor_id: str
    dialect: str
    mode: str
    phase: str
    instruction: str
    goal: str
    run_id: str
    session_id: str = ""
    sql_version: int = 0
    # Whether this workspace has ever committed SQL. Version numbers start at 1, so the number
    # alone cannot tell "v1 exists" from "nothing yet"; every reference decision reads this.
    has_sql: bool = False
    plan_version: int = 0
    plan_hash: str = ""
    current_sql: str = ""
    plan: dict | None = None
    confirmed: list = field(default_factory=list)
    conversation: list = field(default_factory=list)
    clarification: dict = field(default_factory=dict)
    outputs: dict = field(default_factory=dict)
    schema: dict = field(default_factory=dict)
    memory_enabled: bool = False
    last_memory_batch: str = ""
    memory_clock: dict = field(default_factory=dict)
    committed: bool = False
    replay_only: bool = False
    resume_from_hook: dict = field(default_factory=dict)
    history_overview: dict = field(default_factory=dict)
    history_refs: dict = field(default_factory=dict)
    history_changes: dict = field(default_factory=dict)
    commit_provenance: dict = field(default_factory=dict)
    history_search: dict = field(default_factory=dict)
    coding_profile: str = "general"
    request_intent: str = "auto"
    # What this turn promised the user, classified once by the first valid decision and carried
    # across clarification. Without it a run cannot tell "answered the question" from "wrote the
    # SQL the user asked for", so a summary used to pass as delivery.
    turn_deliverable: str = ""
    # How the turn's reply ended: delivered | no_change | blocked. Read by the status decision and
    # by permits_autocommit; a "nothing to change" or "cannot proceed" answer must not be followed
    # by an automatic commit of an older draft.
    reply_verdict: str = ""
    # Decisions that arrived with no `action` object at all. Counted rather than raised: the finish
    # review already knows how to send "you delivered nothing" back, and a missing key is the same
    # event as an explicit null. `decision_gap_step` names the step that had the defect so a later
    # finish cannot inherit its cause.
    decision_gaps: int = 0
    decision_gap_step: int = -1
    # Request language: 'english' (default) or 'chinese'. Drives user-facing text and prompts.
    output_lang: str = "english"
    # Deep-thinking switch (bool). Applied to SQL / plan generation only; planner decisions never
    # reason. `thinking_applied` records whether the active model actually supports it.
    thinking: bool = False
    thinking_applied: bool = False
    # Reasoning intensity (`low` | `medium` | `high`), used only when `thinking` is on.
    thinking_effort: str = "high"
    # Real rows read through read_sample, keyed by "table|rows|columns". Insertion order matters:
    # the last entry for a table is the newest evidence handed to write_sql.
    samples: dict = field(default_factory=dict)
    sample_calls: int = 0
    sampling_enabled: bool = False
    # Query nodes generated by the write_sql fallback after generate_sql failed.
    fallback_calls: int = 0
    # Nodes whose fallback notice is already on the timeline (one line per node, no repeats).
    fallback_notices: set = field(default_factory=set)
    # read_sample calls served from the run cache instead of the database.
    sample_hits: int = 0
    target: dict = field(default_factory=dict)
    debug_evidence: dict = field(default_factory=dict)
    preserved_pending: dict = field(default_factory=dict)
    preserved_phase: str = ""
    # Query-node draft ids already composed into the last committed SQL artifact.
    # Used instead of inspecting SQL text to decide SP completeness.
    committed_query_ids: list = field(default_factory=list)
    # Query-node draft ids carried by the draft being committed (persisted with the revision).
    commit_query_ids: list = field(default_factory=list)
    # Approval starts a full implementation even when an older SQL already exists.
    execute_plan: bool = False
    committed_plan_coverage: dict = field(default_factory=dict)
    # Records which approved nodes still need implementation after a refused write, so the
    # rejection itself can name them and the next call. It is cleared by the next write and by an
    # explicit replan; it no longer blocks request_replan.
    pending_implementation: dict = field(default_factory=dict)
    # Clarifications asked since the last plan/SQL artifact. Loaded from the session, so a resumed
    # run continues the same budget instead of starting fresh.
    clarification_rounds: int = 0
    # Set when a write_sql aimed at a query node was executed as the final compose instead; the
    # tool observation repeats it so the model is never misled about what just happened.
    compose_notice: dict = field(default_factory=dict)
    # Write order of drafts. A revision reuses its draft id, so the dict keeps the position of
    # the first write; "the latest draft" has to come from this counter, not from dict order.
    draft_seq: int = 0
    # Table names whose full entries this run has read. Names only: `schema` is already
    # serialized into the session, so a second copy of the same bytes would double it.
    schema_read: list = field(default_factory=list)

    def __post_init__(self):
        # Context is built in several places (request path, restore, tests). A caller that
        # supplies current_sql but forgets has_sql would otherwise take the empty-workspace
        # branch and drop the editing baseline, so the content itself settles it.
        if not self.has_sql and self.current_sql:
            self.has_sql = True

    def plan_requires_coverage(self):
        """Whether this run owes the approved Plan node-by-node coverage.

        Lives on the context rather than the session because the reply guard (CoderPolicy) and the
        commit check (CoderAgentSession) must answer it the same way; one of them copying the rule
        is how the two drift apart.
        """
        return self.mode == "plan" and bool(
            self.execute_plan or not self.current_sql or
            any(draft.get("node_ids") for draft in self.outputs.values()))

    def next_plan_node(self):
        """Next approved node whose dependencies are implemented and which has no SQL yet.

        Query nodes are implemented with generate_sql and model nodes (the composer, DDL/DML) with
        write_sql, so the answer carries the tool to call. Restricting this to kind=query made a
        plan whose remaining node was its composer look like "nothing left to do".
        """
        if not (self.execute_plan and isinstance(self.plan, dict)):
            return None
        for node in self.plan.get("nodes") or []:
            node_id = node.get("id")
            if self.outputs.get(node_id, {}).get("sql"):
                continue
            if any(not self.outputs.get(dep, {}).get("sql") for dep in node.get("depends_on") or []):
                continue
            payload = {key: node.get(key) for key in ("id", "question", "inputs", "outputs", "depends_on")}
            payload["tool"] = "generate_sql" if node.get("kind") == "query" else "write_sql"
            return payload
        return None

    def deliverable(self):
        """What this turn must hand over, as one of sql_change | plan | explain.

        A fix request is always a SQL change and an explanation request never is; a run that is
        executing an approved Plan or has already committed owes SQL by definition. Everything else
        is whatever the first decision said, which is why the value survives clarification: the
        answer to a question must not change what the user asked for.
        """
        explicit = {"sql_fix": "sql_change", "sql_explain": "explain"}.get(self.request_intent)
        if explicit:
            return explicit
        if self.execute_plan or self.committed:
            return "sql_change"
        return self.turn_deliverable

    def permits_autocommit(self):
        """Whether an uncommitted draft may still become this turn's delivery.

        An explanation, a verified no-op and a blocker all end the turn without delivering SQL; an
        automatic commit after them would hand the user a version they did not ask for.
        """
        return self.deliverable() != "explain" and self.reply_verdict not in {"no_change", "blocked"}

    def plan_for_prompt(self):
        """The Plan as this stage needs it: full graph while planning/implementing from scratch,
        background only once the SQL exists and the turn is a follow-up edit."""
        if (self.mode == "plan" and self.phase == "implementing"
                and self.current_sql and not self.execute_plan and self.plan
                and self.deliverable() != "plan"):
            return {"version": self.plan_version, "goal": self.goal,
                    "titles": [node.get("title") for node in self.plan.get("nodes", [])],
                    "role": "Historical approved approach; latest SQL changes do not update this Plan"}
        return self.plan


# --- references ---------------------------------------------------------------
# Two domains, two names. `commit_sql_revision` only accepts a draft id produced in this run;
# `write_sql`/`revise_sql` may also use a committed version as an editing baseline. Merging the
# two into one list is what let the model pass a table name where an id was expected.
def draft_references(context) -> list:
    """Drafts this run can still commit — the only ids commit_sql_revision accepts.

    A committed draft stays in `outputs` (its id may still be referenced, and its message stays
    in the chat), but it is no longer something the turn owes the user: the context survives into
    the next turn, so counting it again would block the next answer for work already delivered.
    """
    return [key for key, item in (context.outputs or {}).items()
            if item.get("sql") and not item.get("committed")]


def committed_references(context) -> list:
    """Versions already committed in this workspace, usable as an editing baseline."""
    if not (context.has_sql and context.sql_version):
        return []
    return [f"sql_v{v}" for v in range(max(1, context.sql_version - 9), context.sql_version + 1)]


def available_references(context) -> list:
    """Both kinds, for reference_ids errors: drafts first, then committed versions."""
    return draft_references(context) + committed_references(context)


def _same_call(left, right) -> bool:
    """Same tool with the same arguments — a repeat that produced nothing new."""
    return (json.dumps((left or {}).get("args") or {}, sort_keys=True, ensure_ascii=False)
            == json.dumps((right or {}).get("args") or {}, sort_keys=True, ensure_ascii=False))


def uncommitted_deliverables(context) -> list:
    """Complete drafts this turn still owes the user, leaf drafts first.

    A draft other drafts were built from is an intermediate step, not the answer, so anything
    listed in another draft's `provenance.source_refs` is skipped.
    """
    complete = [(key, item) for key, item in (context.outputs or {}).items()
                if item.get("complete") and item.get("sql") and not item.get("committed")]
    if not complete:
        return []
    referenced = set()
    for _, item in complete:
        referenced.update((item.get("provenance") or {}).get("source_refs") or [])
    leaves = [(key, item) for key, item in complete if key not in referenced]
    return leaves or complete


def latest_uncommitted_draft(context):
    """The draft this turn still owes the user, newest by write order.

    `uncommitted_deliverables` already drops drafts that other drafts were built from, so what is
    left is the answer candidates; the last one written is the product of the user's last sentence.
    """
    pending = uncommitted_deliverables(context)
    if not pending:
        return None
    return max(pending, key=lambda item: item[1].get("sequence") or 0)


# --- SQL artifact extraction --------------------------------------------------
SQL_OBJECT_KEYS = ("sql", "artifact", "query", "sql_query", "statement")


def _sql_from_object(text) -> str | None:
    """Pull the SQL out of a JSON envelope (`{"change_explanation": ..., "sql": ...}`).

    Some models answer "explanation + artifact" by wrapping both in an object instead of writing
    a fenced block, and every retry only renames the field. Reading the field is cheaper and more
    faithful than asking again: the SQL is already there, just not where the parser looked.
    """
    fenced = re.findall(r"```(?:json)?\s*\n([\s\S]*?)```", text or "", flags=re.I)
    for body in [*fenced, text or ""]:
        try:
            parsed = json.loads(body.strip())
        except (ValueError, TypeError):
            continue
        if not isinstance(parsed, dict):
            continue
        for key in SQL_OBJECT_KEYS:
            value = parsed.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def single_sql_block(text) -> str | None:
    """The one complete SQL in `text`, or None when it is absent, ambiguous or truncated.

    A fenced block wins; when there is none, an object carrying the SQL under `sql` / `artifact` /
    `query` is accepted. Two blocks still mean "comparing SQL, not delivering it", and an
    unterminated fence still means the model was cut off — both return None rather than a guess.
    """
    matches = re.findall(r"```sql\s*\n([\s\S]*?)```", text or "", flags=re.I)
    if len(matches) > 1:
        return None
    if matches and matches[0].strip():
        return matches[0].strip()
    return _sql_from_object(text)


def sql_change_explanation(text):
    """Keep the writer's public explanation without duplicating its SQL artifact."""
    if re.search(r"```sql\s*\n", text or "", flags=re.I):
        return re.sub(r"```sql\s*\n[\s\S]*?```", "", text, flags=re.I).strip()
    # Match the JSON envelopes accepted by single_sql_block as well.
    bodies = re.findall(r"```(?:json)?\s*\n([\s\S]*?)```", text or "", flags=re.I)
    for body in [*bodies, text or ""]:
        try:
            parsed = json.loads(body.strip())
        except (ValueError, TypeError):
            continue
        if isinstance(parsed, dict) and any(isinstance(parsed.get(key), str) and parsed[key].strip()
                                            for key in SQL_OBJECT_KEYS):
            return next((parsed[key].strip() for key in ("change_explanation", "explanation", "summary")
                         if isinstance(parsed.get(key), str) and parsed[key].strip()), "")
    return ""


def schema_index_of(schema) -> dict:
    """Table name -> one-line description; the only schema text the planner gets up front."""
    return {name: (entry.get("description") or "")
            for name, entry in ((schema or {}).get("tables") or {}).items()}


# Tool-argument help. These three arguments produced every "reference hallucination" rejection in
# the upstream 26-question run, so the wording states the legal shape explicitly — naming the
# concrete examples is what stops the model from passing table names in.
_NODE_ID_HELP = (
    "Short unique draft id: 1-40 chars, letters/digits/underscore, must start with a letter, must "
    "NOT start with 'sql_v'. Example: draft_1. In Plan mode this is either an approved node id "
    "(generate_sql, or write_sql for a model node) or the literal \"compose\" for the final "
    "assembly step, which is not a node of the Plan")
_REFERENCE_IDS_HELP = (
    "OPTIONAL, at most 30 items. Each item must be either (a) a draft id generated earlier in THIS "
    "run, or (b) a historical version 'sql_vN' with N>=1 that already exists in this workspace. "
    "NEVER put table names, column names, schema names or free text here — physical names belong "
    "inside the SQL you write. Pass [] or omit the field when this query has no upstream draft.")
_BASE_REFERENCE_HELP = (
    "OPTIONAL. Only 'sql_vN' (N>=1) of a version already in this workspace, and only after reading "
    "it in full with read_sql. Omit it to write a brand-new draft. A workspace without committed "
    "SQL has no 'current' version to point at.")


# Reasoning intensity. The allowlist lives here, next to the context field it guards, so the
# request boundary and the UI speak the same three values.
CODER_THINKING_EFFORTS = ("low", "medium", "high")
DEFAULT_THINKING_EFFORT = "high"

# --- read_sample -------------------------------------------------------------
# Real rows are evidence, not a data dump: at most three tables per call, 50 rows by default, and a
# byte budget so one wide table cannot flood the prompt or the planner history.
# How many clarifications a workspace may ask without producing a plan or a SQL version. One is
# the honest budget: after the answer, the next step must be an artifact.
CLARIFICATION_ROUNDS_MAX = 1
SCHEMA_MAX_TABLES = 6
SAMPLE_MAX_TABLES = 3
SAMPLE_DEFAULT_ROWS = 50
SAMPLE_MAX_ROWS = 50
SAMPLE_MAX_CALLS = 8
SAMPLE_MAX_BYTES = 16384
SAMPLE_CELL_CHARS = 80
SAMPLE_EVIDENCE_ROWS = 10
SAMPLE_EVIDENCE_BYTES = 12288
# Table and column names are taken verbatim from the subject dictionary and membership-checked
# against it; this pattern only rejects what could open a second statement or a comment.
_SAMPLE_UNSAFE = re.compile(r"[;\r\n\t\x00]|--|/\*|\*/")


def sample_enabled():
    """Kill switch: sample rows leave the database and enter the model prompt."""
    return str(os.environ.get("SQL_CODER_SAMPLE_ENABLED", "1")).strip().lower() not in {"0", "false", "off", "no"}


def _sample_ident_ok(value):
    return bool(value) and not _SAMPLE_UNSAFE.search(str(value))


def sample_sql(table, limit, conn_type):
    """Always every column, first `limit` rows. Paging syntax differs per engine, and `conn_type`
    is only known after connecting.

    Column projection is deliberately not offered yet: the model narrowed columns it did not fully
    know, which needed a dictionary/DB name match the sample could not guarantee.
    """
    engine = str(conn_type or "").lower()
    if engine == "sql_server":
        return f"SELECT TOP {limit} * FROM {table}"
    if engine == "oracle":
        return f"SELECT * FROM {table} FETCH FIRST {limit} ROWS ONLY"
    return f"SELECT * FROM {table} LIMIT {limit}"


# --- generate_sql fallback ---------------------------------------------------
# The legacy generator fails deterministically for some questions (non-ok status, empty or
# oversized SQL) or blows up entirely. In plan mode a query node may not use write_sql, so
# without a fallback the node can never be filled and the only exit is a full replan.
GENERATE_FALLBACK_CODES = ("GENERATED_SQL_FAILED", "GENERATED_SQL_EMPTY", "GENERATED_SQL_TOO_LARGE")
GENERATOR_EXCEPTION = "GENERATOR_EXCEPTION"


def generate_fallback_limit():
    try:
        return max(0, int(os.environ.get("CODER_GENERATE_FALLBACK_LIMIT", "2")))
    except (TypeError, ValueError):
        return 2


def generate_fallback_notice_enabled():
    return str(os.environ.get("CODER_GENERATE_FALLBACK_NOTICE", "1")).strip().lower() not in {
        "0", "false", "off", "no"}


CODER_THINKING_RULES = (
    "\nDeep thinking is on for this turn. Before you write, work through the following in the "
    "reasoning channel, then write the SQL:\n"
    "1. Restate the business question and the exact grain the answer must have.\n"
    "2. Check the REAL table schema provided in the payload carefully: justify every table, column, "
    "join key, filter and time window from it. Never assume names, types, enum encodings or which "
    "date column is authoritative.\n"
    "3. When sample_evidence is present, use it to verify your hypotheses about the data (real enum "
    "values, date coverage, join keys, NULLs, units). Real values outrank assumptions; if the "
    "dictionary and the evidence disagree, follow the evidence and say so in one short line. If a "
    "fact is still unverified, state the assumption instead of inventing a value.\n"
    "4. Check join fan-out and row multiplication before aggregating; check that WHERE, GROUP BY and "
    "the requested time window agree; check NULL handling, divide-by-zero, implicit casts and "
    "dialect syntax.\n"
    "5. Re-read the finished statement against steps 1-4 and fix defects yourself before returning.\n"
    "Keep this work in the reasoning channel: the ```sql``` block contains only the final SQL, and "
    "the visible explanation stays short."
)




from ..model import ModelClient as CoderModel


# One retry budget, four consumers: the planner prompt rule, the history payload field,
# the progress guard and the loop's own give-up escape hatch. Keeping a single number
# stops the model from being told a budget the loop does not actually enforce.
CODER_MAX_RETRIES = 3


class CoderPolicy(AgentPolicy):
    def __init__(self, context, cancelled=lambda: False, max_retries=CODER_MAX_RETRIES):
        self.context, self.cancelled = context, cancelled
        # The same budget the loop enforces, so the guard defers while retries remain and
        # the model still receives its give-up observation before anything hard-stops.
        self.progress_guard = ProgressGuard(max_retries=max_retries)
        # The loop hands these over so a finish can be judged against what the turn actually did:
        # which tools ran, whether one of them was a reply, and how many corrections it already got.
        self.history = []
        self.max_retries = max_retries

    def unfinished(self, reason, next_tool):
        """Reject a finish that delivered nothing, up to the same budget tools get.

        The count is consecutive, not per code: two different reasons for stopping are still two
        corrections. Past the budget this stops being a correction and becomes the run's outcome,
        so it raises instead of handing the planner another observation.
        """
        count = 1
        for step in reversed(self.history):
            observation = step.observation
            if not isinstance(observation, dict) or observation.get("code") != "CODER_TASK_UNFINISHED":
                break
            count += 1
        params = {"reason": reason, "next": next_tool, "rejections": count,
                  "committed_this_run": self.context.committed,
                  "pending_drafts": [] if self.context.committed else draft_references(self.context)}
        code = "CODER_TASK_UNFINISHED" if count <= self.max_retries else "CODER_COMPLETION_RETRY_EXHAUSTED"
        if code == "CODER_COMPLETION_RETRY_EXHAUSTED":
            raise CoderError(coder_t(self.context, "coder_run_completion_exhausted"), code=code, params=params)
        return {"status": "error", "code": code, "error": reason, "params": params}

    async def before_finish(self, step, history):
        """Judge a no-action finish: a summary is progress, not the answer.

        Only a successful reply closes a turn. A commit alone leaves the user without an
        explanation, and a summary alone leaves them without the SQL they asked for, so both are
        sent back with the next call that would close the gap.
        """
        if self.cancelled():
            raise CoderCancelled("run cancelled")
        self.history = history
        answered = any((item.action or {}).get("tool") == "reply"
                       and isinstance(item.observation, dict)
                       and item.observation.get("status") == "success"
                       and item.observation.get("answered") is True for item in history)
        if answered and (self.context.committed or not uncommitted_deliverables(self.context)):
            step.completion_message_md = ""
            return None
        # A decision that carried no `action` key is judged here like any other no-action step, but
        # the rejection has to say what was actually wrong: the next decision is the only chance to
        # return one, and "you delivered nothing" does not tell the model that its decision object
        # was malformed.
        gap = self.context.decision_gap_step == len(history)
        rejected = self.unfinished(
            ("The previous decision had no action object at all, so no step could run; return "
             "summary plus exactly one action {tool,args}" if gap else
             "No final answer was delivered; summary and successful reads are progress only"),
            self.next_delivery_tool())
        if gap:
            rejected["params"]["cause"] = "NO_ACTION_OBJECT"
        return rejected

    def next_delivery_tool(self):
        """The one call that moves this turn toward a delivery, given what is currently allowed."""
        allowed = self.allowed_tools()
        if self.context.committed or self.context.deliverable() == "explain":
            return "reply"
        if "publish_plan" in allowed:
            return "publish_plan"
        node = self.context.next_plan_node()
        if node:
            return node["tool"]
        if uncommitted_deliverables(self.context):
            return "commit_sql_revision"
        return "revise_sql" if "revise_sql" in allowed else "write_sql"

    def valid_evidence(self, ref):
        """Whether one cited reference is something this run actually read or produced."""
        if not isinstance(ref, dict):
            return False
        ctx, kind = self.context, ref.get("kind")
        if kind == "sql":
            reference = ref.get("reference")
            return ((reference == f"sql_v{ctx.sql_version}" and bool(ctx.current_sql))
                    or bool(ctx.history_refs.get(reference))) if isinstance(reference, str) else False
        if kind == "schema":
            return isinstance(ref.get("table"), str) and ref["table"] in ctx.schema_read
        if kind == "sample":
            return isinstance(ref.get("table"), str) and ref["table"] in ctx.samples
        if kind == "debug":
            return bool(ctx.debug_evidence)
        if kind == "memory":
            context = ctx.schema.get("memory_context", {})
            rows = [*context.get("definitions", []), *context.get("preferences", []),
                    *context.get("retrieved", [])]
            return any(row.get("id") == ref.get("reference") for row in rows
                       if isinstance(ref.get("reference"), str))
        if kind == "observation":
            index = ref.get("step")
            return (type(index) is int and 1 <= index <= len(self.history)
                    and isinstance(self.history[index - 1].observation, dict)
                    and bool(self.history[index - 1].observation)
                    and self.history[index - 1].observation.get("code") != "CODER_TASK_UNFINISHED")
        return False

    def check_reply(self, args):
        """Reply is the delivery, so its verdict decides whether this turn may end here."""
        verdict = args.get("verdict", "delivered")
        if verdict not in ("delivered", "no_change", "blocked"):
            raise CoderError("Invalid reply verdict", code="REPLY_VERDICT_INVALID")
        if verdict in ("no_change", "blocked"):
            refs = args.get("evidence_refs")
            valid = isinstance(refs, list) and bool(refs) and all(self.valid_evidence(ref) for ref in refs)
            if not valid or not args.get("instruction"):
                failure = self.unfinished(
                    "Provide the reason and evidence_refs already available in this task for "
                    "no_change/blocked. Invalid references: " + json.dumps(
                        [ref for ref in refs if not self.valid_evidence(ref)] if isinstance(refs, list) else refs,
                        ensure_ascii=False), "reply")
                raise CoderError(failure["error"], code=failure["code"], params=failure["params"])
            if verdict == "blocked":
                # A bare baseline cannot prove a blocker; actual schema/debug/tool evidence can.
                if all(ref["kind"] == "sql" for ref in refs):
                    failure = self.unfinished(
                        "A SQL baseline alone does not establish a blocker; cite relevant "
                        "schema/debug/tool evidence", "reply")
                    raise CoderError(failure["error"], code=failure["code"], params=failure["params"])
                return
            if (self.context.current_sql or self.context.deliverable() == "explain") and not self.context.execute_plan \
                    and not uncommitted_deliverables(self.context):
                return
            reason, next_tool = ("no_change cannot skip pending SQL or approved Plan implementation",
                                 self.next_delivery_tool())
        elif self.context.deliverable() == "explain":
            return
        elif self.context.committed:
            return
        elif self.context.deliverable() == "plan":
            reason, next_tool = ("Deliver the requested Plan through the available workflow before "
                                 "answering", self.next_delivery_tool())
        elif self.context.deliverable() == "sql_change":
            reason, next_tool = ("The requested SQL work has not been committed this turn",
                                 self.next_delivery_tool())
        else:
            reason, next_tool = ("Return turn_deliverable=sql_change|plan|explain in the next "
                                 "decision before reply", "reply")
        failure = self.unfinished(reason, next_tool)
        raise CoderError(failure["error"], code=failure["code"], params=failure["params"])

    def is_terminal_result(self, tool_name, observation):
        return (tool_name == "reply" and isinstance(observation, dict)
                and observation.get("status") == "success" and observation.get("answered") is True)

    def progress_state(self):
        ctx = self.context
        return {"phase": ctx.phase, "sql": ctx.sql_version, "plan": ctx.plan_version,
                "confirmed": ctx.confirmed, "outputs": fingerprint(progress_value(ctx.outputs)), "committed": ctx.committed,
                "history_reads": [(key, value.get("scope"), value.get("start_line"), value.get("end_line"))
                                  for key, value in ctx.history_refs.items()],
                "change_reads": [(key, value.get("next_cursor")) for key, value in ctx.history_changes.items()],
                # New evidence counts as progress; repeating the exact same read does not.
                "samples": list(ctx.samples.keys()), "memory": ctx.last_memory_batch}

    def allowed_tools(self):
        common = {"read_schema", "read_sample", "request_clarification", "reply", "read_revision",
                  "search_sql_history", "read_sql_change", "read_sql"}
        memory_tools = {"read_memory", "search_memory"} if self.context.memory_enabled else set()
        common |= memory_tools
        if not self.context.sampling_enabled:
            common.remove("read_sample")
        if self.context.deliverable() == "explain":
            return common - {"request_clarification"} if self.context.preserved_pending else common
        if self.context.committed:
            return {"reply"} | memory_tools
        if self.context.mode == "plan" and self.context.phase != "implementing":
            # request_replan is deliberately absent here: once the plan is back in planning the
            # model must publish a revised Plan or clarify, never ask to replan again.
            return common | {"publish_plan", "restore_revision"}
        sql_tools = {"generate_sql", "write_sql", "commit_sql_revision", "restore_revision"}
        if self.context.has_sql:
            # A workspace with no committed SQL has nothing to revise; offering revise_sql there
            # invites base_reference/sql_vN citations that the reference checks reject.
            sql_tools.add("revise_sql")
        return common | sql_tools | (
            {"request_replan"} if self.context.mode == "plan" else set())

    def before_tool(self, tool_name, args):
        if self.cancelled():
            raise CoderCancelled("run cancelled")
        if tool_name not in self.allowed_tools():
            raise CoderError(f"tool {tool_name} is not allowed in the current mode/phase",
                             code="TOOL_NOT_ALLOWED_IN_PHASE",
                             params={"tool": tool_name, "mode": self.context.mode,
                                     "phase": self.context.phase,
                                     "allowed": sorted(self.allowed_tools())[:12]})
        # A new implementation attempt supersedes the last refusal; plan_references sets the flag
        # again if this attempt is refused too.
        if tool_name in {"generate_sql", "write_sql"}:
            self.context.pending_implementation = {}
            self.context.compose_notice = {}
        # Identity, tenant, model configuration, callbacks and subject are never model arguments.
        forbidden = {"customer_id", "user_id", "subject_id", "source_id", "actor_id", "project_id", "session_id",
                     "on_event", "manager", "llm_config", "user_token"}
        if forbidden.intersection(args):
            raise CoderError("Agent action may not override trusted request context", code="ACTION_OVERRIDES_CONTEXT")
        # A verdict is a claim about this turn, so it is checked before the deliverable guard:
        # no_change/blocked replace "deliver SQL" with "explain why delivering is wrong here".
        if tool_name == "reply" and args.get("verdict") in ("no_change", "blocked"):
            self.check_reply(args)
            return
        # A turn that produced SQL owes it to the user: answering now would leave a draft that
        # never became a version while the answer claims the change is in place.
        if (tool_name == "reply" and not self.context.committed
                and self.context.deliverable() != "explain"
                and not (self.context.mode == "plan" and self.context.phase != "implementing")):
            pending = uncommitted_deliverables(self.context)
            if pending:
                latest = pending[-1][0]
                raise CoderError(
                    "This turn produced SQL that is not committed, so answering now would leave the "
                    "user without it. Commit the latest draft first: "
                    f'commit_sql_revision(reference_id="{latest}").',
                    code="DELIVERABLE_DRAFT_UNCOMMITTED",
                    params={"drafts": [key for key, _ in pending], "latest": latest,
                            "fix": f'commit_sql_revision(reference_id="{latest}")'})
            if self.context.plan_requires_coverage():
                # No draft at all, but the approved Plan still has empty query nodes: answering
                # here hands the user a plan with no SQL behind it.
                required = {node["id"] for node in (self.context.plan or {}).get("nodes", [])
                            if node["kind"] == "query"}
                missing = sorted(required - set(self.context.committed_query_ids))
                if missing:
                    # The next call depends on how far the implementation got: generating a node
                    # that already has a draft is a dead end, so point at compose/commit instead.
                    generated = sorted(key for key in required
                                       if self.context.outputs.get(key, {}).get("sql"))
                    if not (required - set(generated)):
                        fix = (f'commit_sql_revision(reference_id="{generated[0]}")' if len(generated) == 1
                               else 'write_sql(node_id="compose", reference_ids='
                                    + json.dumps(generated, ensure_ascii=False) + ') and commit that draft')
                        next_node = None
                    else:
                        next_node = (self.context.next_plan_node() or {}).get("id") or missing[0]
                        fix = f'generate_sql(node_id="{next_node}")'
                    raise CoderError(
                        "The approved Plan is not implemented yet: these query nodes have no "
                        f"generated SQL and nothing is committed: {', '.join(missing)}.",
                        code="PLAN_DELIVERABLE_MISSING",
                        params={"nodes": missing, "next_node": next_node, "fix": fix})
        if tool_name == "reply":
            # The guard above covers the cases it can name precisely; this covers the rest —
            # explain/plan/sql_change classification and a turn that never stated one.
            self.check_reply(args)


class CoderPlanner:
    """One next-action decision per SmartAgent step, based on real observations."""
    def __init__(self, context, model, policy, tools, budget=None, max_retries=CODER_MAX_RETRIES):
        self.context, self.model, self.policy = context, model, policy
        self.budget = budget or RunBudget()
        # Must stay in sync with the SmartAgent retry budget: the same number drives the
        # prompt rule, the payload field and the engine's give-up escape hatch.
        self.max_retries = max_retries
        self.tools = {tool.name: tool for tool in tools}

    @staticmethod
    def history_observation(observation):
        if not isinstance(observation, dict):
            return observation
        if observation.get("reference_id") and "sql" in observation:
            return {key: value for key, value in observation.items() if key != "sql"}
        if observation.get("change_ref") and "diff" in observation:
            return {key: value for key, value in observation.items() if key != "diff"}
        return observation

    @staticmethod
    def history_entries(history):
        """History rows for the planner payload.

        `read_schema` used to return the whole dictionary and was called again as work moved
        between tables, so every copy stayed in history and was resent on every later turn — one
        full schema per call, growing quadratically with the step count. Only the newest copy is
        kept; an older identical one tells the planner nothing the newest does not.
        A per-table read does not contain every earlier table, so it must never be collapsed.

        Sample rows grow the same way and are heavier, so they are trimmed per table: the newest
        read for a table keeps its rows, older reads keep only their shape.
        """
        def is_whole_schema(observation):
            return isinstance(observation, dict) and "schema" in observation

        current = max((index for index, step in enumerate(history) if is_whole_schema(step.observation)),
                      default=-1)
        newest_sample = {}
        for index, step in enumerate(history):
            observation = step.observation
            if isinstance(observation, dict) and isinstance(observation.get("samples"), list):
                for sample in observation["samples"]:
                    table = str((sample or {}).get("table") or "")
                    if table:
                        newest_sample[table] = index
        entries = []
        for index, step in enumerate(history):
            observation = step.observation
            if index != current and is_whole_schema(observation):
                observation = {key: value for key, value in observation.items() if key != "schema"}
                observation["schema_omitted"] = True
                observation["note"] = ("An older schema copy was dropped; the newest read_schema "
                                       "result carries the current dictionary.")
            if isinstance(observation, dict) and isinstance(observation.get("samples"), list):
                trimmed = []
                changed = False
                for sample in observation["samples"]:
                    table = str((sample or {}).get("table") or "")
                    if table and newest_sample.get(table, index) > index:
                        trimmed.append({"table": table, "rows_omitted": True,
                                        "note": "A newer read_sample for this table is in a later step."})
                        changed = True
                    else:
                        trimmed.append(sample)
                if changed:
                    observation = {**observation, "samples": trimmed}
            entries.append({"action": step.action,
                            "observation": CoderPlanner.history_observation(observation),
                            "retry_count": step.retry_count,
                            "failed": bool(step.extract_error_reason())})
        return entries

    def plan_rules(self):
        """The stage-specific half of the planner prompt.

        Planning and implementing ask for different behaviour from the same payload, and stating
        both in one block left the model to infer which paragraph applied. The Plan itself is
        context only while a follow-up edit is made against existing SQL.
        """
        # deliverable() rather than request_intent: a turn that classified itself as an
        # explanation at its first decision must not then be told to write SQL.
        if self.context.deliverable() == "explain":
            return "Explain the requested artifact without changing SQL, the Plan or its approval. "
        if self.context.mode != "plan":
            return ("Ordinary mode: directly explain/write/revise SQL, clarify only material "
                    "ambiguity; NEVER publish or build a review Plan as a mandatory step. ")
        if self.context.phase != "implementing":
            return (
                "Plan mode planning: refine the Plan through conversation and clarification, then "
                "publish_plan for HUMAN review. Apply review feedback and publish a revised Plan as "
                "often as needed before approval. Never generate SQL before approval, and never "
                "request_replan when already planning. "
                "For Plan publication provide graph:{nodes:[{id,title,question,kind:query|model,"
                "depends_on,keywords,inputs,outputs}],edges:[]}; no SQL execution. "
                "Plan shape: start from ONE query node that answers the whole question end to end — "
                "read, filter, join, aggregate, window and order all belong inside that node's SQL. "
                "Split only when a sub-result must exist as its own row set because the next step "
                "needs a different grain, a different source, a different execution (DDL/DML), or a "
                "value the same statement cannot refer to; each split must name that reason in its "
                "`title` (e.g. 'split: recursive expansion needed'). Never turn 'filter rows', "
                "'aggregate', 'rank', 'cast', 'join a lookup' or 'apply a formula' into nodes of "
                "their own — those are clauses inside one query. Never create a node whose only job "
                "is to hand one column to another node. A plan with more than 3 nodes must state, "
                "for every extra node, what makes a single statement impossible; if you cannot name "
                "it, publish one node. model nodes are only for DDL/DML, control flow, or composing "
                "several query drafts — never for a business calculation that one query node could "
                "produce. Keywords, inputs and outputs of a single-node plan describe the whole "
                "answer, not one step of it. "
                "Classify business selection, joins, aggregations and candidate-row retrieval as "
                "query nodes; model nodes cover DDL/DML, control flow and composition. Do not label "
                "business reads as model to avoid generate_sql, or invent dummy queries for pure "
                "DDL/control tasks. Clarification belongs before implementation, not as a "
                "SQL-producing Plan node. "
            )
        rules = (
            "The Plan is approved. Keep it unchanged unless the user explicitly asks to revise, "
            "re-plan, or restore the Plan or its analysis steps. Judge the user's intent, not "
            "keywords. A SQL error, debug request, optimization, or change to filters, metrics, "
            "grain or execution behavior does not itself authorize a Plan change. Only an explicit "
            "Plan change uses request_replan, followed by publish_plan for HUMAN review before "
            "execution. This also applies if implementation failed or some nodes are incomplete. "
            "Clarify material ambiguity without invalidating approval. Explanation-only requests "
            "use reply. "
        )
        if self.context.execute_plan or not self.context.current_sql:
            return rules + (
                "Unless the user explicitly requests a Plan change, complete implementation. "
                "When execute_plan=true, implement ALL nodes of the approved Plan even if "
                "current_sql exists. The payload's plan_next_node is the node to implement now: "
                "call plan_next_node.tool with node_id=plan_next_node.id (generate_sql for a query "
                "node, write_sql for a model node — the composer is a model node). Having no "
                "committed SQL yet is the normal starting state, not a blocker. "
                "The first action after approval is generate_sql for a dependency-free query node; "
                "request_replan never substitutes for implementing approved nodes. "
                "Use its topological order: query nodes MUST use generate_sql with their exact "
                "node_id; model nodes use write_sql with their exact node_id. Dependencies and "
                "approved node contracts are attached by the server. Do not hand-write a query node "
                "with write_sql/revise_sql. "
                "Plan implementation is ordered: (1) generate_sql for every query node, in "
                "dependency order; (2) exactly one write_sql(node_id=\"compose\", "
                "reference_ids=[every query node draft]) that assembles the final SQL; "
                "(3) commit_sql_revision(\"compose\"). Commit only the composed draft — a node "
                "draft is an intermediate, never the deliverable, and committing one is refused. A "
                "one-node plan whose draft has no upstream reference is the only case that commits "
                "the node draft directly. Composing is itself a write: once every node already has "
                "a draft, do not call generate_sql again — the next step is the compose call. If "
                "write_sql is called with a query node id after all nodes are drafted, the server "
                "treats it as compose. The final model node may compose the query drafts itself. "
                "Never report an incomplete implementation as completed. "
            )
        return rules + (
            "Revise the existing SQL with revise_sql, commit the returned draft, then reply. This "
            "includes adding/removing filters, changing metrics or grain, debugging and "
            "optimization. Use a fresh draft node_id, not an approved Plan node id; do not "
            "regenerate Plan nodes. The approved Plan is historical background. Latest explicit "
            "changes override conflicting older conditions; retain other current SQL behavior. SQL "
            "revisions do not update the Plan. "
        )

    async def plan_next_step(self, user_question, source_id, history, llm_config,
                             output_lang=None, **kwargs):
        if self.policy.cancelled():
            raise CoderCancelled("run cancelled")
        # The policy judges finishes against the same steps the planner sees.
        self.policy.history = history
        # context.output_lang is set from the request and is authoritative; `output_lang` mirrors
        # it through SmartAgent for prompt consistency.
        language_name = target_language_name(output_lang or coder_lang(self.context))
        other_language_name = "Chinese" if language_name == "English" else "English"
        allowed = self.policy.allowed_tools()
        # Naming a tool the run does not offer is how the model ended up revising a workspace
        # that has no baseline. The prompt and the tool list have to agree.
        sql_writer = "revise_sql" if "revise_sql" in allowed else "write_sql"
        sql_action = ("revise_sql (write_sql when composing)" if "revise_sql" in allowed else
                      "generate_sql for a fresh read query, or write_sql for other SQL, composition "
                      "or correcting user-supplied SQL and run-local drafts")
        # The planner prompt must describe the tools the model can actually call. Sampling is
        # disabled in ordinary deployments by default; promising sample evidence there pushed the
        # planner into repeated read_schema calls and hallucinated read_sample actions.
        sample_available = "read_sample" in allowed and sample_enabled()
        evidence_tools = "read_schema, read_sample" if sample_available else "read_schema"
        verified_against = "schema_read and the samples" if sample_available else "schema_read"
        business_data_rule = (
            "Never execute the user's SQL, and never query business data except through read_sample. "
            if sample_available else
            "Never execute the user's SQL or query business data directly; use only the tool "
            "observations and schema evidence supplied in this payload. "
        )
        sample_rules = (
            "Use read_sample to confirm real values decide the answer: unknown enum "
            "encodings, an ambiguous date/timestamp column, unclear 1:1 vs 1:N joins, or a filter "
            "that might match nothing. Before write, revise or organize SQL, ALWAYS check the sample "
            "values rather than assuming them even got the schema. Sample only as many tables as you "
            "need and at most 3 per call. A table is fetched once per run: asking for it again returns "
            "the cached rows, so re-sampling adds nothing — read a new table or move on. Sample rows "
            "are read-only evidence: they do not mean the SQL was executed, and raw rows never go "
            "into SQL or into the visible answer. "
            if sample_available else
            ""
        )
        evidence_reading = (
            "Reading schema, samples or history supplies evidence, not completion of SQL work. "
            if sample_available else
            "Reading schema or history supplies evidence, not completion of SQL work. "
        )
        language_sources = (
            "schema, sample values, the user's own wording or earlier turns"
            if sample_available else
            "schema, the user's own wording or earlier turns"
        )
        system = (
            "You are a rigorous SQL DBA Coder decision planner inside SmartAgent. Choose ONE next action "
            "using the user's latest instruction, confirmed constraints and actual tool observations. "
            "Rigor is your core discipline: before EVERY decision (writing, revising, composing or "
            "committing SQL, and any assumption about tables, columns, joins, enum values, dates or "
            f"filters) verify it against real evidence from tools ({evidence_tools}) instead of "
            "guessing; if the real data contradicts your assumption, correct it before acting. Never "
            "base a decision on an unverified assumption when that evidence is obtainable. "
            "Return {summary:string,confirmed:[string],turn_deliverable:sql_change|plan|explain,"
            "action:{tool:string,args:object}} with exactly one non-null action. "
            "Classify the requested deliverable on the first valid decision; it stays fixed "
            "through this turn and clarification. Never relabel SQL work as explanation to finish. "
            "Confirmed is the complete current list of facts explicitly given by the human, including "
            "clarification answers; replace superseded constraints when the human corrects them. "
            "Never promote assumptions into confirmed facts. Summary is a brief public "
            "progress explanation in the user's language, never hidden reasoning. "
            # A change request is a job to do, not a subject to explain: the failure the zero-tool
            # rounds showed was the planner writing "must be revised" and then calling reply.
            "When the latest instruction requests SQL changes in Ordinary mode or after Plan approval, "
            "changing the SQL IS the task: call "
            f"{sql_action} and commit it in this run. reply is only for "
            "explaining a committed artifact — never use reply to describe a change that still has to "
            "be made, and never claim the current SQL already satisfies a request without having "
            f"verified its columns and grain against {verified_against}. "
            f"{business_data_rule}"
            "The payload carries table_index (table names + one line, no columns) and schema_read "
            "(the tables this run already read, with columns). Before writing or revising SQL, make "
            "sure every table the query uses is in schema_read: call read_schema(tables=[...]) for the "
            "ones that are only in table_index. Never assume a column name, type, join column, enum "
            "value or business rule that schema_read does not show. "
            f"{sample_rules}"
            "generate_sql is stateless and for read-query SQL; "
            "supply a complete question and reference_ids of available upstream drafts. Row dependencies "
            f"must stay within CTE/JOIN/subquery. Use {sql_writer} for other SQL; write_sql also composes drafts. "
            "In Ordinary mode one generate_sql draft is already the artifact: commit it as soon as "
            "it answers the request instead of regenerating the same SQL. "
            "Their drafts do not change the current SQL until commit_sql_revision(reference_id). "
            "write_sql/revise_sql observations include change_explanation from the SQL writer. "
            "Use it to locate the changes and inspect the referenced draft SQL to assess correctness; "
            "it is a description, not a validation receipt. "
            "Do not fabricate references or duplicate completed work. If a tool fails, read its "
            "observation and repair the arguments, clarify, or explain the failure. "
            "A failed observation has status=error and its `code` field is the stable machine "
            "reason; treat that code, not the wording, as the diagnosis. "
            "A rejection before execution is not a task failure: code TOOL_NOT_ALLOWED_IN_PHASE means "
            "pick another tool from `tools`, ACTION_OVERRIDES_CONTEXT means drop trusted-context "
            "arguments, TOOL_ARGUMENT_MISSING means the listed required arguments were not passed. "
            "Never repeat the same rejected action. "
            "If a generate_sql observation carries `fallback`, the draft is complete — review it and "
            "move on to the next node instead of regenerating the same draft. "
            "Every history entry carries retry_count (how many times that same action already "
            f"failed). While retry_count is below {self.max_retries} you may fix the arguments and "
            f"retry once more; as soon as retry_count reaches {self.max_retries} you MUST stop that "
            "action and switch tool or approach, clarify, or explain the failure. "
            "An observation carrying progress_warning means the action produced nothing new: "
            "repeating it ends the run immediately, so change the action instead. "
            "reply is the FINAL answer and immediately ends this run; do not use it for intermediate "
            "progress. Use summary for progress and request_clarification for human questions. "
            "summary reports progress only and never finishes the task. "
            f"{evidence_reading}"
            "Generate/revise the requested "
            "SQL, commit it, then reply; an existing SQL is not this turn's delivery. "
            "Explanation-only requests reply without changing SQL. For a verified no-op use "
            "reply(verdict=no_change, evidence_refs=[...]); for a genuine blocker use verdict=blocked "
            "with evidence, reason and unfinished work in instruction. Missing user information "
            "normally uses request_clarification. Never promise or recommend a requested change "
            "instead of doing it. A rejected completion means continue from existing evidence and "
            "drafts; do not repeat successful reads or re-plan without an explicit Plan change request. "
            "A pending clarification may be partially answered; retain already confirmed answers. "
            "request_clarification questions must be objects {id,title,description,options:[{id,label}],"
            "recommended_option_id}. Offer 2-4 concrete choices per question whenever meaningful; "
            "the UI adds manual input automatically. Never choose answers for the user. "
            "Use zero options only for genuinely open-ended facts where choices would be fabricated. "
            "SQL history is progressively disclosed: history_overview is a small change index, not SQL bodies. "
            "Use search_sql_history for natural-language requests about earlier changes, then read_sql_change "
            "to inspect actual differences and read_sql for the chosen SQL. Search results are candidates, "
            "not proof of a semantic change. Clarify ambiguous matches. Explicit sql_vN refs may be read directly. "
            "Distinguish undoing ONE historical change on CURRENT SQL (preserve all later unrelated edits) "
            "from rebuilding from an OLD SQL baseline (only when the user explicitly requests that). "
            + ("revise_sql defaults to current SQL; base_reference selects a fully read historical baseline. "
               if self.context.has_sql else
               "There is no committed SQL baseline; use run-local draft references when refining a draft. ") +
            "Pass relevant change/SQL refs in reference_ids for grounded modification or reply. "
            "A range read is not a full editing baseline. Read the full chosen baseline before editing. "
            "To go back to a historical version, call restore_revision with an absolute version, or with "
            "target='previous'|'first'; only when the user explicitly asks to restore/revert that version. "
            "Historical user intent is evidence of intent only; unrecorded reasons must be labeled inference. "
            "Do not call reply in the middle of a read-and-modify request: it ends this run. "
            "A node's `question` and every generate_sql `question` are PURE BUSINESS SUB-QUESTIONS, in "
            "Ordinary mode just as in Plan mode: state the metric, grain, filters and time window in "
            "business wording only. They must never contain table names, column names, schema "
            "identifiers, aliases, physical field names or SQL fragments — physical naming is resolved "
            "later from the schema by the generator, not by you. "
            "Use the tools' declared arguments only. "
            # A committed SQL is not a finished turn: the tool's return text is not an answer, and
            # the run used to end on it with no explanation at all.
            "A run that commits SQL is not finished until reply explains it: right after "
            "commit_sql_revision returns, the next and only action is reply with one or two "
            "business sentences — what the SQL returns, at which grain, with which filters, and "
            "what the user should verify. Never end the turn on the commit observation, never "
            "treat that observation as the answer, and never leave the user with only a draft id."
        )
        from .sql_coder_profiles import profile_rules
        system += "\n" + self.plan_rules() + profile_rules(self.context)
        if not self.context.has_sql and "write_sql" in allowed:
            # A hard constraint, stated once: with an empty workspace every sql_vN / base_reference
            # the model invents is rejected, so it must not invent any.
            system += ("\nworkspace_has_sql is false: no workspace SQL baseline exists. Create the first "
                       "SQL using generate_sql for read queries, or write_sql for other SQL and composition. "
                       "Refine existing drafts through their reference_ids with a new draft id. "
                       "Omit base_reference; there is no sql_vN or 'current' version to cite. "
                       "Commit the completed artifact, then reply.")
        system += ("\nMemory context contains selected definitions and query constraints with their original "
                   "validity ranges and applicability to this question. Decide how to use them for the requested "
                   "business period; gaps, overlaps or unspecified dates are context for your judgment. "
                   "Recent context contains earlier user submissions and compact business-event references. "
                   "current_sql and approved_or_draft_plan are the actual current artifacts.")
        if self.context.memory_enabled:
            system += MEMORY_CONTEXT_GUIDANCE

        system += (
            f"\nLanguage: {language_name}. Every string the user reads must be written in {language_name}: "
            f"summary, reply text, clarification question titles and descriptions, clarification option "
            f"labels, and the plan goal. Never mix {other_language_name} into those strings, even when the "
            f"{language_sources} are in {other_language_name}. "
            f"Keep SQL text, table names, column names, identifiers and values returned by the database "
            f"verbatim; do not translate or transliterate them."
        )
        payload = {
            "latest_instruction": self.context.instruction, "goal": self.context.goal,
            "mode": self.context.mode, "phase": self.context.phase,
            "execute_plan": self.context.execute_plan,
            "committed_this_run": self.context.committed,
            "turn_deliverable": self.context.deliverable(),
            "output_lang": coder_lang(self.context),
            "coding_profile": self.context.coding_profile, "request_intent": self.context.request_intent,
            "target": self.context.target, "debug_evidence": self.context.debug_evidence,
            "dialect": self.context.dialect, "current_sql": self.context.current_sql,
            "approved_or_draft_plan": self.context.plan_for_prompt(),
            # The next node to implement, named with the tool that implements it. Without it the
            # model has to derive the order from the graph and, when it cannot see a draft yet,
            # invents a blocker instead of calling generate_sql.
            "plan_next_node": self.context.next_plan_node(),
            "confirmed": self.context.confirmed, "clarification": self.context.clarification,
            "recent_context": self.context.conversation,
            "memory_clock": self.context.memory_clock,
            "history_overview": self.context.history_overview,
            "memory_context": self.context.schema.get("memory_context", {}),
            "history_focus": list(self.context.history_refs.values())[-2:],
            "change_focus": list(self.context.history_changes.values())[-1:],
            "drafts": self.context.outputs,
            # Empty current_sql / history_overview do not stop the model from assuming an earlier
            # version exists; a boolean does.
            "workspace_has_sql": bool(self.context.has_sql),
            # Names up front; the columns live in the read_schema observations in `history`, so
            # repeating them here would send the same bytes twice on every step.
            "table_index": schema_index_of(self.context.schema),
            # Both domains, named separately: commit_sql_revision only accepts drafts, while
            # write_sql/revise_sql may also use a committed version as an editing baseline.
            "committed_versions": committed_references(self.context),
            "history": self.history_entries(history),
            "retry_limit": self.max_retries,
            "tools": [self.tools[name].full_description for name in sorted(allowed)],
        }
        self.budget.model_call()
        raw = await asyncio.to_thread(self.model.json, system, payload, f"planner step={len(history)}")
        self.budget.check()
        if isinstance(raw.get("confirmed"), list):
            self.context.confirmed = merge_confirmed([], raw["confirmed"])
        if "action" not in raw:
            # Not a crash: this step said nothing about what to do with itself. Normalising to an
            # explicit null hands it to before_finish, which already bounds "you delivered
            # nothing" corrections and has a coded exit when they run out. Raising here ended the
            # whole run — 3 of 162 measured questions died on a valid JSON summary with no action.
            raw = {**raw, "action": None}
            self.context.decision_gaps += 1
            self.context.decision_gap_step = len(history)
        action = raw.get("action")
        if action is not None:
            if not isinstance(action, dict) or not isinstance(action.get("args", {}), dict):
                raise CoderError("Invalid Agent action", code="AGENT_ACTION_INVALID")
            action = {"tool": str(action.get("tool") or ""), "args": action.get("args", {})}
            if not self.context.turn_deliverable and raw.get("turn_deliverable") in ("sql_change", "plan", "explain"):
                # Classified once: a turn does not become an explanation because the SQL got hard.
                self.context.turn_deliverable = raw["turn_deliverable"]
            # No allowlist check here: a rejected tool must behave like any other failed step
            # (observation with a stable code, step ends, planner chooses again) instead of
            # aborting the whole run from inside the planner. The gate still runs in
            # SmartAgent._execute_tool and in each tool's own entry point.
        if (action is None and self.context.request_intent != "sql_explain"
                and self.context.plan_requires_coverage() and not self.context.committed):
            # Ending with no action is the second way to "answer in prose": the reply guard never
            # sees it. The contract is the same one commit_sql_revision enforces — an approved Plan
            # must be implemented — so the next step is chosen here instead of ending the run.
            pending_drafts = uncommitted_deliverables(self.context)
            node = self.context.next_plan_node()
            query_nodes = [item["id"] for item in (self.context.plan or {}).get("nodes", [])
                           if item["kind"] == "query"]
            ready = [key for key in query_nodes
                     if self.context.outputs.get(key, {}).get("sql")]
            if pending_drafts:
                action = {"tool": "commit_sql_revision",
                          "args": {"reference_id": pending_drafts[-1][0]}, "forced": True}
            elif len(query_nodes) > 1 and len(ready) == len(query_nodes):
                # Every branch exists and nobody pressed the last button: the Plan's final step is
                # one write_sql that assembles them, so that is the step taken here.
                action = {"tool": "write_sql",
                          "args": {"instruction": "Compose the approved Plan into one SQL",
                                   "node_id": "compose", "reference_ids": ready}, "forced": True}
            elif len(query_nodes) == 1 and ready:
                # One node is the whole deliverable: its draft can be committed as it is.
                action = {"tool": "commit_sql_revision",
                          "args": {"reference_id": ready[0]}, "forced": True}
            elif node:
                # The tool decides the argument shape: generate_sql takes the business question,
                # write_sql takes an instruction. Passing one shape to both would be a self-made
                # TOOL_ARGUMENT_MISSING on a plan whose next node is its composer.
                tool = node.get("tool") or "generate_sql"
                args = ({"node_id": node.get("id"), "question": node.get("question"),
                         "inputs": node.get("inputs"), "outputs": node.get("outputs")}
                        if tool == "generate_sql" else
                        {"node_id": node.get("id"),
                         "instruction": node.get("question") or "Implement the approved node"})
                action = {"tool": tool, "args": args, "forced": True}
        # Two different notions of "repeating myself":
        #   failed call -> keyed on (tool, error code) only. Rewording the instruction is not a new
        #                  attempt; one rejection must not be retried forever (the upstream run hit
        #                  DRAFT_ID_INVALID four times that way).
        #   successful call -> keyed on (tool, arguments). read_schema over different tables is
        #                  genuine progress and ends the streak; the exact same read is not.
        retries = 0
        tool = (action or {}).get("tool")
        streak_code = None
        if tool:
            for step in reversed(history):
                observation = step.observation if isinstance(step.observation, dict) else {}
                step_tool = (step.action or {}).get("tool")
                code = observation.get("code")
                if code:
                    if step_tool != tool or (streak_code and code != streak_code):
                        break
                    streak_code = code
                    retries += 1
                    continue
                if step_tool == tool and _same_call(step.action, action):
                    continue
                break
        summary = str(raw.get("summary") or "")[:600]
        # A no-action summary is progress, never a completed user answer.
        return Step(thought=summary, action=action, retry_count=retries)


def _next_chunk(iterator):
    try:
        return True, next(iterator)
    except StopIteration:
        return False, ""


class CoderTool(Tool):
    result_adapter = StructuredResultAdapter()
    track_usage = False

    def __init__(self, session, name, description, args):
        self.session, self.name, self.description, self.args = session, name, description, args

    async def __call__(self, **kwargs):
        return await self.execute(**kwargs)

    async def execute(self, **kwargs):
        # Only declared arguments are accepted; SmartAgent's context stays in the session.
        args = {key: value for key, value in kwargs.items() if key in self.args}
        method = getattr(self.session, self.name)
        required = [name for name, parameter in inspect.signature(method).parameters.items()
                    if parameter.default is inspect.Parameter.empty
                    and parameter.kind in (parameter.POSITIONAL_OR_KEYWORD, parameter.KEYWORD_ONLY)]
        missing = [name for name in required if name not in args]
        if missing:
            raise CoderError(f"{self.name} is missing required arguments: {', '.join(missing)}",
                             code="TOOL_ARGUMENT_MISSING",
                             params={"tool": self.name, "missing": missing, "arguments": list(self.args)})
        return await method(**args)


from ..semantic import SemanticCatalog as DdYamlSchemaProvider


class CoderAgentSession:
    """Composition only: SmartAgent owns the entire next-action loop."""
    def __init__(self, context, store, emit, model, cancelled=lambda: False,
                 generator=None, schema_provider=None, memory=None):
        self.context, self.store, self.emit, self.model = context, store, emit, model
        self.memory = memory
        context.memory_enabled = memory is not None
        if memory is not None:
            run = memory.workspace.get("run", context.run_id)
            context.memory_clock = {"reference_time": run["started_at"], "timezone": str(memory.timezone)}
        self.cancelled = cancelled
        # Tool descriptions name the writer this workspace can actually use: an empty workspace has
        # no baseline to revise, so pointing at revise_sql there is a dead reference.
        sql_writer = "revise_sql" if context.has_sql else "write_sql"
        self.generator = generator
        self.schema_provider = schema_provider
        if schema_provider is None:
            raise TypeError("schema_provider is required")
        self.policy = CoderPolicy(context, cancelled)
        specs = [
            ("read_schema", "Read the columns of the tables this question needs. The payload already "
             "carries table_index (table names + one-line description, no columns); this returns the "
             f"full entry — columns, AI names, synonyms, join columns, enum values, rules — for 1-{SCHEMA_MAX_TABLES} "
             "named tables only, and moves them into schema_read",
             {"tables": f"1-{SCHEMA_MAX_TABLES} table names exactly as table_index writes them. "
                        "There is no whole-dictionary call"}),
            ("read_sample", "Read real rows from up to 3 tables (default 50 rows each, all columns) "
             "to verify enum values, date coverage, join keys and NULLs against the schema; read only, "
             "never executes the user's SQL. A table is fetched once per run; asking again returns the "
             "cached rows",
             {"tables": "1-3 table names exactly as they appear in table_index",
              "limit": "Rows per table, 1-50, default 50"}),
            ("request_clarification", "Ask material questions and pause for the user's answer; "
             "preserve Plan approval and resume the current task",
             {"questions": "1-5 objects: id,title,description,options:[{id,label}],recommended_option_id; user chooses or types manually",
              "confirmed": "List of already confirmed facts"}),
            ("publish_plan", "Publish Markdown plan and PAUSE for human review (Plan mode only); "
             "never for a simple edit once SQL already exists",
             {"graph": "Validated subproblem nodes and dependencies; each node question is a business "
              "sub-question with no table/column names", "summary": "Plan goal and constraints"}),
            ("request_replan", "Return approved Plan to planning ONLY when the user explicitly asks "
             "to change the Plan or its analysis steps; SQL debugging, optimization or semantic "
             "changes alone do not authorize this tool",
             {"reason": "The Plan change the user explicitly asked for"}),
            ("generate_sql", "Generate a read-query SQL draft; never execute it",
             {"question": "Pure business sub-question: metric, grain, filters, time window; never table "
              "or column names",
              "node_id": _NODE_ID_HELP,
              "reference_ids": _REFERENCE_IDS_HELP, "inputs": "Required input contract",
              "outputs": "Expected SQL output contract"}),
            ("write_sql", "Stream a complete SQL draft or compose drafts",
             {"instruction": "Writing instruction", "node_id": _NODE_ID_HELP,
              "reference_ids": _REFERENCE_IDS_HELP,
              "base_reference": _BASE_REFERENCE_HELP}),
            ("revise_sql", "Revise current SQL or an explicitly selected fully read historical baseline",
             {"instruction": "Revision instruction", "node_id": _NODE_ID_HELP,
              "reference_ids": _REFERENCE_IDS_HELP,
              "base_reference": _BASE_REFERENCE_HELP}),
            ("commit_sql_revision", "The ONLY exit for a SQL deliverable. Every SQL you create or "
             "change in this run must end with this call: until it is committed the user has no new "
             "version and the change does not exist for them. Committing publishes the draft as the "
             "workspace's current version — it is not validation and does not execute the query. "
             "One commit per delivered draft; a committed version cannot be committed again",
             {"reference_id": "A draft id from `drafts` (e.g. draft_1) — the SQL to deliver. "
                              "Never sql_vN: those are already committed; to change one, call "
                              f"{sql_writer} first and commit the draft id it returns"}),
            ("reply", "Explain the SQL artifact, in prose, and end this run. Use it for what the "
             "query does, why it is written that way, what changed between versions, or what is "
             "blocking. Do NOT paste a complete SQL statement and do NOT use a ```sql block: a SQL "
             f"deliverable goes through {sql_writer} and then commit_sql_revision, never "
             "through this tool. Explain in pieces — one clause or one CTE at a time, quoting only "
             "the fragment under discussion",
             {"instruction": "What to explain about the SQL (prose, no whole statement, no ```sql block)",
              "reference_ids": "Optional selected SQL/change refs to explain or display",
              "verdict": "delivered (default), no_change (verified existing SQL needs no edit), or blocked (unfinished)",
              "evidence_refs": "Required for no_change/blocked: [{kind:sql,reference:sql_vN}, "
                               "{kind:memory,reference:memory ID already supplied or read}, "
                               "{kind:schema,table:name}, {kind:sample,table:name}, {kind:debug}, "
                               "or {kind:observation,step:1-based current history step}]. Instruction must "
                               "explain the reason and, for blocked, remaining work"}),
            ("search_sql_history", "Find candidate past SQL changes using intent, SQL clauses or objects; metadata only",
             {"query": "Free-text description or keywords; empty lists recent changes", "cursor": "Optional older-version cursor",
              "limit": "1-20, default 5", "date_from": "Optional inclusive YYYY-MM-DD (resolve dates yourself)",
              "date_to": "Optional inclusive YYYY-MM-DD (resolve dates yourself)",
              "topics": "Optional list of SQL clause keywords, e.g. WHERE, JOIN, GROUP BY",
              "objects": "Optional list of table/procedure identifiers mentioned by the user"}),
            ("read_sql_change", "Read actual textual diff, user intent and before/after references for one change",
             {"change_ref": "change_sql_vN from history index", "cursor": "Diff line cursor, default 0",
              "limit": "1-200 diff lines, default 100"}),
            ("read_sql", "Read selected SQL only; full SQL is required for a historical editing baseline",
             {"reference": "sql_vN, current, previous, first or first_generated", "scope": "full or range; default full",
              "start_line": "1-based start for range", "end_line": "Inclusive end for range; at most 200 lines"}),
            ("read_revision", "Read a workspace's historical SQL/Plan", {"kind": "sql|plan", "version": "Version number"}),
            ("restore_revision", "Restore a historical version the user explicitly asked to return to; "
             "a restored Plan still needs review",
             {"kind": "sql|plan", "version": "Absolute version number",
              "target": "Relative selector instead of version: previous|first"}),
        ]
        if memory is not None:
            specs.extend([
                ("read_memory", "Read a stored definition, user preference or daily task summary", {"reference":"Memory reference"}),
                ("search_memory", "Search stored definitions, user preferences and daily task summaries",
                 {"query":"Topic or text", "kind":"Optional definition, preference or daily"}),
            ])
        self.tools = [CoderTool(self, *spec) for spec in specs]
        step_budget = min(48, max(18, len((context.plan or {}).get("nodes", [])) * 2 + 8))
        self.budget = RunBudget(max_calls=step_budget * 2 + 6)
        self.planner = CoderPlanner(context, model, self.policy, self.tools, self.budget,
                                    max_retries=CODER_MAX_RETRIES)
        self.agent = SmartAgent(self.tools, max_steps=step_budget, max_retries=CODER_MAX_RETRIES,
                                planner=self.planner, policy=self.policy,
                                hook_registry=build_coder_hook_registry(self),
                                hook_checkpoint_store=CoderWorkspaceHookStore(store, context))

    async def read_memory(self, reference):
        self.policy.before_tool("read_memory", {})
        try:
            rows = self.memory.read(self.memory.scope(self.context.source_id), reference)
        except ContractError as failure:
            raise CoderError(str(failure), code="MEMORY_REFERENCE_UNKNOWN", params=failure.details) from failure
        self._remember_retrieved(rows)
        return rows

    async def search_memory(self, query, kind=None):
        self.policy.before_tool("search_memory", {})
        rows = self.memory.search(self.memory.scope(self.context.source_id), query, kind)
        self._remember_retrieved(rows)
        return rows

    def _remember_retrieved(self, rows):
        context = self.context.schema.setdefault("memory_context", {})
        existing = {row["id"]: row for row in context.get("retrieved", [])}
        existing.update({row["id"]: row for row in rows})
        context["retrieved"] = list(existing.values())

    def check_cancel(self):
        self.budget.check()
        if self.cancelled():
            raise CoderCancelled("run cancelled")

    async def message(self, text, *, artifact=None, temporary=False):
        message_id = str(uuid.uuid4())
        await self.emit("message.start", {"message_id": message_id})
        await self.emit("message.delta", {"message_id": message_id, "text": text})
        await self.emit("message.end", {"message_id": message_id, "artifact": artifact, "temporary": temporary})
        return message_id

    async def stream_message(self, system, payload, thinking=None, purpose="reply"):
        # `thinking=None` follows the workspace switch; explanation replies pass False because the
        # user wants the answer, not the reasoning trace.
        reasoning_enabled = self.context.thinking_applied if thinking is None else bool(thinking)
        if payload.get("memory_context"):
            system += "\n" + MEMORY_CONTEXT_GUIDANCE
        self.budget.model_call()
        message_id = str(uuid.uuid4())
        await self.emit("message.start", {"message_id": message_id})
        parts = []
        length = 0
        # Reasoning travels on its own channel and is batched (160 chars / 200ms): a 2KB trace
        # arrives as dozens of token-sized deltas, and one SSE event per token would double the
        # event volume and re-render the timeline on every token.
        reasoning_id = None
        reasoning_chars = 0
        pending_reasoning = []
        pending_chars = 0
        last_flush = time.monotonic()

        async def flush_reasoning(force=False):
            nonlocal reasoning_id, reasoning_chars, pending_chars, last_flush
            if not pending_reasoning:
                return
            if not force and pending_chars < 160 and time.monotonic() - last_flush < 0.2:
                return
            text = "".join(pending_reasoning)
            pending_reasoning.clear()
            pending_chars = 0
            last_flush = time.monotonic()
            if reasoning_id is None:
                reasoning_id = f"r-{uuid.uuid4()}"
                await self.emit("reasoning.start", {"message_id": reasoning_id})
            reasoning_chars += len(text)
            await self.emit("reasoning.delta", {"message_id": reasoning_id, "text": text})

        iterator = iter(self.model.stream(system, payload, thinking=reasoning_enabled,
                                          yield_reasoning=reasoning_enabled,
                                          # purpose pairs this call with the step that asked for it:
                                          # the planner's own calls already carry step=N in their tag.
                                          tag=f"coder.stream phase={self.context.phase} purpose={purpose}"))
        try:
            while True:
                self.check_cancel()
                available, item = await asyncio.to_thread(_next_chunk, iterator)
                self.check_cancel()
                if not available:
                    break
                channel, text = item if isinstance(item, tuple) else ("content", item)
                if channel == "reasoning":
                    pending_reasoning.append(str(text))
                    pending_chars += len(str(text))
                    await flush_reasoning()
                    continue
                parts.append(str(text))
                length += len(str(text))
                if length > 500000:
                    raise CoderError("Generated content is too large", code="GENERATED_CONTENT_TOO_LARGE")
                await self.emit("message.delta", {"message_id": message_id, "text": str(text)})
            await flush_reasoning(force=True)
        finally:
            if hasattr(iterator, "close"):
                await asyncio.to_thread(iterator.close)
        if reasoning_id is not None:
            await self.emit("reasoning.end", {"message_id": reasoning_id, "chars": reasoning_chars})
        return message_id, "".join(parts).strip()

    async def _load_schema(self):
        """Load the dictionary once per run: the full copy stays server-side for validation and
        for the table index; only the requested tables are ever shown to the model."""
        self.context.schema = await asyncio.to_thread(db_thread, self.schema_provider.load)
        return self.context.schema

    def schema_read_payload(self):
        """The full entries of the tables this run actually read, in read order."""
        dictionary = (self.context.schema or {}).get("tables") or {}
        return {name: dictionary[name] for name in self.context.schema_read if name in dictionary}

    async def read_schema(self, tables):
        """Read the columns of the named tables — never the whole dictionary.

        The planner already has `table_index` (names + one-line description); this returns the
        full entry for the tables the question actually uses and remembers them in `schema_read`,
        which is what the SQL writer and the explainer receive.
        """
        if not self.context.schema:
            await self._load_schema()
        dictionary = (self.context.schema or {}).get("tables") or {}
        names = tables if isinstance(tables, list) else [tables]
        names = [str(name).strip() for name in names if str(name or "").strip()]
        if not names:
            raise CoderError(
                "read_schema needs the table names to read; the table index is already in the payload",
                code="SCHEMA_TABLES_REQUIRED",
                params={"available": sorted(dictionary)[:40],
                        "fix": 'call read_schema(tables=["<name from table_index>", ...])'})
        if len(names) > SCHEMA_MAX_TABLES:
            raise CoderError(f"At most {SCHEMA_MAX_TABLES} tables can be read per call",
                             code="SCHEMA_TABLE_LIMIT",
                             params={"max_tables": SCHEMA_MAX_TABLES, "received": len(names)})
        known = {str(name).lower(): str(name) for name in dictionary}
        resolved, unknown = [], []
        for name in names:
            actual = name if name in dictionary else known.get(name.lower())
            if not _sample_ident_ok(name) or not actual:
                unknown.append(name)
                continue
            if actual not in resolved:
                resolved.append(actual)
        if unknown:
            raise CoderError("Some tables are not in this subject's dictionary",
                             code="SCHEMA_TABLE_UNKNOWN",
                             params={"tables": unknown, "available": sorted(known.values())[:40],
                                     "fix": "use the exact names from table_index"})
        subset = {name: dictionary[name] for name in resolved}
        for name in resolved:
            if name not in self.context.schema_read:
                self.context.schema_read.append(name)
        return {"status": "success", "count": len(resolved), "tables": subset}

    # --- read_sample ---------------------------------------------------------
    def _sample_tables(self, tables):
        """Validate the requested tables against the subject dictionary.

        Membership is the real guard: a name can only be sampled if the dictionary already lists
        it, so the tool cannot be pointed at another tenant's tables. The pattern check is a second
        layer against statement/comment injection.
        """
        names = tables if isinstance(tables, list) else [tables]
        names = [str(name).strip() for name in names if str(name or "").strip()]
        if not names:
            raise CoderError("At least one table name is required", code="SAMPLE_TABLE_LIMIT",
                             params={"max_tables": SAMPLE_MAX_TABLES})
        if len(names) > SAMPLE_MAX_TABLES:
            raise CoderError(f"At most {SAMPLE_MAX_TABLES} tables can be sampled per call",
                             code="SAMPLE_TABLE_LIMIT", params={"max_tables": SAMPLE_MAX_TABLES})
        dictionary = (self.context.schema or {}).get("tables") or {}
        known = {}
        for name in dictionary:
            known[str(name).lower()] = str(name)
        resolved, unknown = [], []
        for name in names:
            if not _sample_ident_ok(name):
                unknown.append(name)
                continue
            actual = name if name in dictionary else known.get(name.lower())
            if not actual:
                unknown.append(name)
                continue
            if actual not in resolved:
                resolved.append(actual)
        if unknown:
            raise CoderError("Some tables are not in this subject's dictionary",
                             code="SAMPLE_TABLE_UNKNOWN",
                             params={"tables": unknown, "available": sorted(known.values())[:40]})
        return resolved

    @staticmethod
    def _sample_limit(limit):
        if limit is None or limit == "":
            return min(SAMPLE_DEFAULT_ROWS, SAMPLE_MAX_ROWS)
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise CoderError("limit must be an integer between 1 and 50", code="SAMPLE_LIMIT_INVALID",
                             params={"max_rows": SAMPLE_MAX_ROWS})
        if limit < 1 or limit > SAMPLE_MAX_ROWS:
            raise CoderError(f"limit must be between 1 and {SAMPLE_MAX_ROWS}",
                             code="SAMPLE_LIMIT_INVALID", params={"max_rows": SAMPLE_MAX_ROWS})
        return limit

    def _sample_one(self, table, limit):
        return self.store.sample(table, limit)

    async def read_sample(self, tables, limit=None):
        """Read real rows as evidence; each table is fetched at most once per run.

        A repeated table is served from the run's cache instead of hitting the database again —
        the model keeps asking about the same two or three tables, and re-querying them costs a
        round-trip per step without adding information.
        """
        self.policy.before_tool("read_sample", {})
        if not sample_enabled():
            raise CoderError("Reading sample rows is disabled in this deployment", code="SAMPLE_DISABLED")
        if not (self.context.schema or {}).get("tables"):
            # Sampling is a schema cross-check, so load the dictionary first instead of refusing.
            await self._load_schema()
        names = self._sample_tables(tables)
        rows_limit = self._sample_limit(limit)
        samples, failures = [], []
        for table in names:
            cached = self.context.samples.get(table)
            # Cache hit returns the stored observation VERBATIM: identical bytes are what let the
            # progress guard recognise a repeated read as "no new information" and stop the loop.
            if cached and int(cached.get("limit") or 0) >= rows_limit:
                samples.append(cached)
                self.context.sample_hits += 1
                continue
            if self.context.sample_calls >= SAMPLE_MAX_CALLS:
                failures.append({"table": table, "code": "SAMPLE_BUDGET_EXCEEDED",
                                 "error": "no sample reads left in this run"})
                continue
            self.context.sample_calls += 1
            observation = await asyncio.to_thread(db_thread, self._sample_one, table, rows_limit)
            if observation.get("error"):
                observation["code"] = "SAMPLE_TIMEOUT" if observation.get("timeout") else "SAMPLE_QUERY_FAILED"
                failures.append(observation)
                continue
            self.context.samples[table] = observation
            samples.append(observation)
        if not samples:
            first = failures[0] if failures else {}
            raise CoderError(first.get("error") or "Sample query failed",
                             code=first.get("code") or "SAMPLE_QUERY_FAILED",
                             params={"tables": [item.get("table") for item in failures]})
        return {"status": "success", "samples": samples, "failed": failures,
                "notes": ["Rows are the engine's first rows, not a random sample.",
                          "This is read-only evidence; it does not mean the user's SQL was executed.",
                          "Each table is fetched once per run; asking for it again returns the same "
                          "cached rows, so re-sampling adds no information."]}

    def sample_evidence(self):
        """Compact evidence for write_sql: the newest sample per table, capped in rows and bytes.

        write_sql receives no planner history, so without this the model that actually writes the
        SQL would never see the rows it was asked to trust.
        """
        latest = {}
        for observation in self.context.samples.values():
            if isinstance(observation, dict) and not observation.get("error"):
                latest[observation.get("table")] = observation
        evidence = []
        for table, observation in latest.items():
            rows = observation.get("rows") or []
            evidence.append({"table": table, "columns": observation.get("columns") or [],
                             "rows": rows[:SAMPLE_EVIDENCE_ROWS],
                             "truncated": len(rows) > SAMPLE_EVIDENCE_ROWS or observation.get("truncated")})
        # Sample rows carry Decimal/date/timedelta values straight from the driver; the size
        # check must serialize them the same way the context does, not raise on them.
        while evidence and len(json.dumps(evidence, ensure_ascii=False, default=json_default).encode()) > SAMPLE_EVIDENCE_BYTES:
            evidence.pop(0)
        return evidence

    async def request_clarification(self, questions, confirmed=None):
        if self.context.clarification_rounds >= CLARIFICATION_ROUNDS_MAX:
            # The answer is already in `confirmed`; asking again only delays the artifact. Refusing
            # inside the tool lets the planner read the code and switch to publish_plan/revise_sql,
            # instead of failing while the checkpoint is being saved.
            # Name a tool this stage actually offers: after a plan is approved, or in an empty
            # workspace, revise_sql is not in `allowed` and naming it sends the model into a
            # TOOL_NOT_ALLOWED_IN_PHASE loop.
            next_tool = self.policy.next_delivery_tool()
            raise CoderError("The answers are already confirmed; ask nothing further",
                             code="CLARIFICATION_NO_PROGRESS",
                             params={"rounds": self.context.clarification_rounds,
                                     "next": next_tool,
                                     "fix": f"apply the confirmed answers now with {next_tool}"})
        questions = normalize_coder_questions(questions)
        if isinstance(confirmed, list):
            self.context.confirmed = merge_confirmed(self.context.confirmed, confirmed)
        return {"status": "review_ready", "questions": questions}

    async def publish_plan(self, graph, summary="", _origin="generated"):
        self.policy.before_tool("restore_revision" if _origin == "restore" else "publish_plan", {})
        graph = normalize_graph(preserve_unchanged_node_ids(graph, self.context.plan))
        message_id, intro = await self.stream_message(
            "Write a concise Markdown SQL plan goal, confirmed definitions and assumptions in "
            f"{target_language_name(coder_lang(self.context))}. "
            "Do not write SQL, a tree or a diagram; the application appends the authoritative "
            "dependency tree. Do not claim runtime validation.",
            {"goal": self.context.goal, "summary": summary, "confirmed": self.context.confirmed, "graph": graph},
            purpose="plan")
        tree = "\n\n" + render_plan_tree(graph, coder_lang(self.context))
        await self.emit("message.delta", {"message_id": message_id, "text": tree})
        self.check_cancel()
        return {"status": "review_ready", "message_id": message_id,
                "candidate": {"markdown": intro + tree, "graph": graph, "origin": _origin}}

    async def request_replan(self, reason):
        # Only an explicit Plan change gets here (the prompt and the tool description say so).
        # Refusing while nodes are unimplemented deadlocked that explicit request against the
        # implementation contract, so the decision is left to the user's instruction.
        self.policy.before_tool("request_replan", {})
        await asyncio.to_thread(db_thread, self.store.mark_replanning, self.context, reason)
        self.context.phase = "planning"
        self.context.execute_plan = False
        self.context.outputs.clear()
        # The new Plan re-decides coverage: carrying the old node ids would let a re-approved
        # plan look implemented before any of its nodes were generated.
        self.context.pending_implementation = {}
        self.context.committed_query_ids = []
        self.context.committed_plan_coverage = {}
        await self.message(coder_t(self.context, "coder_msg_replan", reason=reason))
        return {"status": "success", "phase": "planning"}

    async def references(self, reference_ids, *, require_full=True):
        if not isinstance(reference_ids, list) or len(reference_ids) > 30:
            raise CoderError("reference_ids must be a list of at most 30 items", code="REFERENCE_IDS_INVALID",
                             params={"received_type": type(reference_ids).__name__,
                                     "fix": 'pass an array such as [] or ["draft_1"]'})
        result = []
        for key in reference_ids:
            key = str(key)
            if re.fullmatch(r"sql_v[1-9]\d*", key):
                if not self.context.has_sql or sql_version(key) > self.context.sql_version:
                    raise CoderError(
                        f"There is no {key} in this workspace",
                        code="REFERENCE_VERSION_NOT_FOUND",
                        params={"received": key, "valid": available_references(self.context)[:10],
                                "latest": self.context.sql_version if self.context.has_sql else None,
                                "fix": "reference an existing version, or omit the field"})
                revision = self.context.history_refs.get(key)
                if not revision or (require_full and not revision.get("full_loaded")):
                    revision = await self.read_sql(key)
                result.append({"id": key, "sql": revision["sql"], "hash": revision.get("hash"),
                               "contract": revision.get("instruction", ""),
                               "scope": revision.get("scope", "full"), "full_loaded": revision.get("full_loaded", True),
                               "start_line": revision.get("start_line"), "end_line": revision.get("end_line")})
            elif re.fullmatch(r"change_sql_v[1-9]\d*", key):
                change = self.context.history_changes.get(key) or await self.read_sql_change(key)
                result.append({"id": key, **change})
            elif key in self.context.outputs:
                self.check_plan_draft(key, self.context.outputs[key])
                result.append({"id": key, **self.context.outputs[key]})
            else:
                # Every rejection here must name what was received, what is legal and what to do:
                # a bare "missing upstream SQL" is what kept the model retrying the same item.
                valid = available_references(self.context)[:10]
                if re.fullmatch(r"sql_v0+", key):
                    raise CoderError(
                        "SQL versions start at v1; there is no v0 in this workspace",
                        code="REFERENCE_VERSION_ZERO",
                        params={"received": key, "valid": valid,
                                "fix": "omit reference_ids when there is no upstream draft"})
                if re.fullmatch(r"[A-Za-z_][\w$]*\.[A-Za-z_][\w$]*", key):
                    raise CoderError(
                        f"'{key}' looks like a table name; reference_ids only takes draft ids or sql_vN",
                        code="REFERENCE_LOOKS_LIKE_TABLE",
                        params={"received": key, "valid": valid,
                                "fix": "remove this item; physical table names belong inside the SQL"})
                raise CoderError(
                    f"Missing upstream SQL: {key}",
                    code="UPSTREAM_SQL_MISSING",
                    params={"received": key, "valid": valid,
                            "fix": "omit reference_ids when there is no upstream draft"})
        return result

    def plan_stamp(self):
        return fingerprint([self.context.plan_version, self.context.plan_hash, self.context.plan])

    def check_plan_draft(self, reference_id, draft):
        """Cached drafts and their transitive sources must still match this Plan/base."""
        if self.context.mode != "plan" or "plan_stamp" not in draft:
            return
        stale = (draft["plan_stamp"] != self.plan_stamp() or
                 (draft.get("base_sql_version") != self.context.sql_version and not self.context.committed))
        for key, expected in draft.get("draft_dependencies", {}).items():
            source = self.context.outputs.get(key)
            if not source or self.draft_signature(source) != expected:
                stale = True
        if stale:
            raise CoderError(f"Draft {reference_id} has stale Plan, SQL baseline or dependencies; regenerate it",
                             code="PLAN_DRAFT_STALE", params={"draft": reference_id})

    @staticmethod
    def draft_signature(draft):
        return fingerprint([draft.get(key) for key in
                            ("sql", "plan_stamp", "base_sql_version", "node_ids", "query_ids")])

    def plan_requires_coverage(self):
        return self.context.plan_requires_coverage()

    async def plan_references(self, node_id, reference_ids, tool):
        """Resolve Plan-owned requirements at the tool boundary, so failures reach the planner."""
        nodes = {node["id"]: node for node in (self.context.plan or {}).get("nodes", [])}
        node = nodes.get(node_id) if self.context.mode == "plan" else None
        refs = [] if reference_ids is None else reference_ids
        if not isinstance(refs, list):
            raise CoderError("reference_ids must be a list", code="REFERENCE_IDS_INVALID")
        refs = [str(key) for key in refs]
        if self.context.mode == "plan":
            if tool == "generate_sql" and (not node or node["kind"] != "query"):
                raise CoderError("A query draft must map to a query node of the approved plan",
                                 code="GENERATE_NODE_NOT_IN_PLAN",
                                 params={"received": node_id,
                                         "valid_node_ids": [key for key, item in nodes.items()
                                                            if item["kind"] == "query"]})
            if tool == "write_sql" and node and node["kind"] != "model":
                query_nodes = [key for key, item in nodes.items() if item["kind"] == "query"]
                ready = [key for key in query_nodes
                         if self.context.outputs.get(key, {}).get("sql")]
                if len(query_nodes) > 1 and len(ready) == len(query_nodes):
                    # The model wants the final assembly and only had node ids to type. Treat it
                    # as compose (node=None → the composer branch below fills reference_ids with
                    # every query draft) and say so in the observation instead of refusing it.
                    self.context.compose_notice = {"requested_node": node_id, "composed_from": ready}
                    node = None
                    refs = list(dict.fromkeys([*ready, *refs]))
                else:
                    self.context.pending_implementation = {"nodes": [node_id], "tool": "generate_sql"}
                    # Hand over the exact next call: refusing with "use generate_sql" alone does
                    # not tell the model what to type, and it retries the same call.
                    raise CoderError("A query node must use generate_sql; write_sql is for model nodes or composition",
                                     code="PLAN_NODE_TOOL_MISMATCH",
                                     params={"node": node_id,
                                             "call": json.dumps(
                                                 {"tool": "generate_sql",
                                                  "args": {"node_id": node_id,
                                                           "question": node.get("question"),
                                                           "inputs": node.get("inputs"),
                                                           "outputs": node.get("outputs")}},
                                                 ensure_ascii=False)})
            if node:
                dependencies = node.get("depends_on", [])
                missing = [key for key in dependencies if not self.context.outputs.get(key, {}).get("sql")]
                if missing:
                    raise CoderError(f"Complete these approved Plan dependencies first: {', '.join(missing)}",
                                     code="PLAN_DEPENDENCY_MISSING", params={"nodes": missing})
                refs = list(dict.fromkeys([*dependencies, *refs]))
            elif tool == "write_sql" and self.plan_requires_coverage():
                # An id outside the Plan denotes the final composer. Include every branch,
                # including independent outputs the model might otherwise forget to reference.
                missing = [key for key in nodes if not self.context.outputs.get(key, {}).get("sql")]
                if missing:
                    raise CoderError(f"Implement Plan nodes before composition: {', '.join(missing)}",
                                     code="PLAN_NODES_INCOMPLETE", params={"nodes": missing})
                refs = list(dict.fromkeys([*nodes, *refs]))
        references = await self.references(refs)
        # A call that was just rewritten into the final compose legitimately lists the draft id it
        # named, so it must not be mistaken for a draft depending on itself.
        notice = self.context.compose_notice or {}
        if self.context.mode == "plan" and notice.get("requested_node") != node_id and (
                node_id in refs or any(
                    node_id in ref.get("draft_dependencies", {}) for ref in references)):
            raise CoderError("A draft cannot depend on itself; use a different composition draft id",
                             code="PLAN_DRAFT_SELF_REFERENCE")
        return node, references

    def draft_coverage(self, node, references, *, query=False, base_ref=None):
        if self.context.mode != "plan":
            return {}
        node_ids, query_ids, dependencies = [], [], {}
        # A local edit can reuse proven coverage of the exact current revision. A new
        # approval must execute its nodes afresh, even when IDs/SQL happen to match.
        baseline = self.context.committed_plan_coverage
        if (not self.context.execute_plan and base_ref == f"sql_v{self.context.sql_version}" and
                baseline.get("stamp") == self.plan_stamp()):
            node_ids.extend(baseline.get("node_ids", []))
            query_ids.extend(baseline.get("query_ids", []))
        for ref in references:
            if ref.get("plan_stamp") != self.plan_stamp():
                continue
            node_ids.extend(ref.get("node_ids", []))
            query_ids.extend(ref.get("query_ids", []))
            dependencies.update(ref.get("draft_dependencies", {}))
            dependencies[ref["id"]] = self.draft_signature(ref)
        if node:
            node_ids.append(node["id"])
            if query:
                query_ids.append(node["id"])
        return {"plan_stamp": self.plan_stamp(), "base_sql_version": self.context.sql_version,
                "node_ids": list(dict.fromkeys(node_ids)), "query_ids": list(dict.fromkeys(query_ids)),
                "draft_dependencies": dependencies}

    def _stamp_draft(self, payload):
        """Number a draft by write order so "the latest draft" is answerable.

        A clarification round-trip restores drafts from the checkpoint, so the counter has to
        continue above whatever is already there instead of restarting at 1.
        """
        highest = max((item.get("sequence") or 0 for item in (self.context.outputs or {}).values()),
                      default=0)
        self.context.draft_seq = max(self.context.draft_seq, highest) + 1
        payload["sequence"] = self.context.draft_seq
        return payload

    def draft_id(self, node_id):
        text = str(node_id)
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,39}", text):
            raise CoderError(
                f"Invalid draft id '{text[:60]}' ({len(text)} chars)",
                code="DRAFT_ID_INVALID",
                params={"received": text[:60], "length": len(text), "max_length": 40,
                        "pattern": "letters/digits/underscore, must start with a letter",
                        "example": "draft_1",
                        "fix": "shorten it to at most 40 characters"})
        if re.fullmatch(r"(?:sql_v|change_sql_v)[1-9]\d*", text):
            raise CoderError(
                "Draft id may not reuse the historical reference namespace",
                code="DRAFT_ID_RESERVED",
                params={"received": text, "fix": "use a plain id such as draft_1"})

    @staticmethod
    def source_references(references):
        sources = []
        for ref in references:
            sources += [ref.get("id"), ref.get("before_ref"), ref.get("after_ref")]
            sources += (ref.get("provenance") or {}).get("source_refs", [])
        return list(dict.fromkeys(value for value in sources
                                  if isinstance(value, str) and re.fullmatch(r"sql_v[1-9]\d*", value)))

    async def search_sql_history(self, query="", cursor=None, limit=5, date_from=None, date_to=None,
                                 topics=None, objects=None):
        result = await asyncio.to_thread(db_thread, self.store.search_sql_history, query, cursor, limit,
                                         date_from, date_to, topics, objects)
        self.context.history_search = result
        return {"status": "success", **result}

    async def read_sql_change(self, change_ref, cursor=0, limit=100):
        result = await asyncio.to_thread(db_thread, self.store.read_sql_change, change_ref, cursor, limit)
        self.context.history_changes.pop(change_ref, None)
        self.context.history_changes[change_ref] = result
        return {"status": "success", **result}

    def normalize_reference(self, reference):
        # Without committed SQL there is nothing "current"/"previous"/"first" can point at, and
        # building sql_v0 from the starting counter produces a reference that can never be valid.
        # Say so once, with the reason and the way out, instead of handing the model a dead word.
        if not self.context.has_sql:
            raise CoderError(
                "This workspace has no committed SQL yet; write a fresh draft and omit the reference",
                code="NO_CURRENT_SQL",
                params={"received": str(reference), "has_sql": False,
                        "fix": "omit base_reference / reference_ids, or call write_sql without them"})
        aliases = {"current": f"sql_v{self.context.sql_version}",
                   "previous": f"sql_v{self.context.sql_version - 1}",
                   "first": self.context.history_overview.get("first_ref"),
                   "first_generated": self.context.history_overview.get("first_generated_ref")}
        normalized = aliases.get(reference, reference) if isinstance(reference, str) else None
        if not normalized or normalized == "sql_v0" or normalized.startswith("sql_v-"):
            raise CoderError(
                "There is no earlier version to point at in this workspace",
                code="NO_PREVIOUS_SQL",
                params={"received": str(reference), "latest": self.context.sql_version,
                        "fix": "use the current version, or read the history first"})
        sql_version(normalized)
        return normalized

    async def read_sql(self, reference, scope="full", start_line=None, end_line=None):
        reference = self.normalize_reference(reference)
        loaded = self.context.history_refs.get(reference)
        if scope == "full" and start_line is None and end_line is None and loaded and loaded.get("full_loaded"):
            result = loaded
        else:
            result = await asyncio.to_thread(db_thread, self.store.read_sql, reference, scope, start_line, end_line)
        self.context.history_refs.pop(reference, None)
        self.context.history_refs[reference] = result
        return {"status": "success", **result}

    async def generate_sql(self, question, node_id, reference_ids=None, inputs="", outputs=""):
        self.policy.before_tool("generate_sql", {})
        self.draft_id(node_id)
        node, upstream = await self.plan_references(node_id, reference_ids, "generate_sql")
        if node:
            question, inputs, outputs = node["question"], node.get("inputs", ""), node.get("outputs", "")
        if not str(question).strip():
            raise CoderError("The generation question cannot be empty", code="GENERATE_QUESTION_EMPTY")
        coverage = self.draft_coverage(node, upstream, query=True)
        contract = {"goal": self.context.goal, "latest_instruction": self.context.instruction,
                   "memory_context": self.context.schema.get("memory_context", {}),
                    "coding_profile": self.context.coding_profile,
                    "dialect": self.context.dialect, "confirmed": self.context.confirmed,
                    "subproblem": question, "required_inputs": inputs, "expected_outputs": outputs,
                    "upstream_contracts_and_sql": upstream, "current_sql": self.context.current_sql}
        if self.context.coding_profile == "sp":
            contract["parameter_guidance"] = coder_t(self.context, "coder_param_guidance")
            generator_input = json.dumps(contract, ensure_ascii=False)
        else:
            # The stateless generator resolves the dictionary from the question itself. Handing it the
            # whole contract JSON made it read a data structure instead of a sub-question, so outside
            # SP mode only the sub-question travels; the contract stays local for dependency tracking.
            generator_input = str(question).strip()
        try:
            sql = await self._run_legacy_generator(contract)
        except CoderCancelled:
            # A cancelled run must never be turned into a draft: the fallback is a retry, not a
            # rescue (upstream keeps the same rule for its own fallback).
            raise
        except CoderError as failure:
            if not self.fallback_eligible(failure.code, node):
                raise
            return await self._generate_query_with_writer(node, question, inputs, outputs,
                                                          upstream, failure.code)
        except Exception:  # noqa: BLE001 — any transport/logic failure is a generator failure here
            if not self.fallback_eligible(GENERATOR_EXCEPTION, node):
                raise
            return await self._generate_query_with_writer(node, question, inputs, outputs,
                                                          upstream, GENERATOR_EXCEPTION)
        # `complete` records only that this draft was not verified as a composed artifact; it is
        # informational. Commit decides from the plan graph and this draft's own dependencies
        # (see uncomposed_draft_dependencies), never from a cross-draft counter.
        self.context.outputs[node_id] = self._stamp_draft({
            "sql": sql, "contract": contract, "complete": False,
            "query_ids": list(dict.fromkeys([node_id, *[key for ref in upstream for key in ref.get("query_ids", [])]])),
            "provenance": {"origin": "generated", "source_refs": self.source_references(upstream)}, **coverage})
        message_id = await self.message(
            coder_t(self.context, "coder_msg_draft_generated", node_id=node_id) + f"\n\n```sql\n{sql}\n```",
            temporary=True)
        self.context.outputs[node_id]["message_id"] = message_id
        return {"status": "success", "reference_id": node_id, "sql": sql, "contract": contract}

    async def _run_legacy_generator(self, contract):
        self.budget.model_call()
        sql = await asyncio.to_thread(self.generator, contract, self.context.schema)
        self.check_cancel()
        return sql

    def fallback_eligible(self, cause, node):
        """Only Plan query nodes, only generator failures, and only within the run's budget."""
        if self.context.mode != "plan" or not node or node.get("kind") != "query":
            return False
        if cause != GENERATOR_EXCEPTION and cause not in GENERATE_FALLBACK_CODES:
            return False
        return self.context.fallback_calls < generate_fallback_limit()

    async def _generate_query_with_writer(self, node, question, inputs, outputs, upstream, cause):
        """Fallback: write the query node with the same streaming artifact path as write_sql.

        The recorded coverage (query_ids / plan_stamp / draft_dependencies) stays identical to the
        primary path, so the commit-time plan checks need no special case.
        """
        from .sql_coder_profiles import profile_rules
        self.context.fallback_calls += 1
        system = (
            "Generate ONE read-only query SQL that answers the approved sub-question below. "
            "You are the fallback generator: the primary generator failed, so work directly from the "
            "schema, the confirmed constraints and any upstream drafts provided. "
            "Answer exactly the sub-question's metric, grain, filters and time window. "
            "Prefer composing upstream drafts (CTE/JOIN/subquery) over re-deriving their logic. "
            "Never emit DDL/DML, never claim execution, never paste raw rows. Return exactly one "
            f"```sql fenced block, in {target_language_name(coder_lang(self.context))}."
            + (CODER_THINKING_RULES if self.context.thinking_applied else "")
            + profile_rules(self.context)
        )
        payload = {"goal": self.context.goal, "latest_instruction": self.context.instruction,
                   "memory_context": self.context.schema.get("memory_context", {}),
                   "subproblem": question, "required_inputs": inputs, "expected_outputs": outputs,
                   "dialect": self.context.dialect, "confirmed": self.context.confirmed,
                   "table_index": schema_index_of(self.context.schema),
                   "schema_read": self.schema_read_payload(),
                   "approved_plan": self.context.plan_for_prompt(),
                   "plan_node": node, "upstream_contracts_and_sql": upstream,
                   "fallback_from": cause,
                   "sample_evidence": self.sample_evidence()}
        if generate_fallback_notice_enabled() and node.get("id") not in self.context.fallback_notices:
            # temporary=True routes this note into the reasoning timeline, right after the tool step
            # that triggered it, instead of appending it as a result message at the end of the
            # conversation (which is where it used to land, out of order).
            self.context.fallback_notices.add(node.get("id"))
            await self.message(coder_t(self.context, "coder_msg_draft_fallback", node_id=node.get("id")),
                               temporary=True)
        try:
            sql, message_id, change_explanation = await self._stream_artifact(system, payload)
        except CoderCancelled:
            raise
        except CoderError as failure:
            # Both causes are the diagnosis: the generator failed first and the writer could not
            # take over. Reporting only the second hides why the fallback ran at all.
            raise CoderError("generate_sql failed and the writer fallback could not produce SQL",
                             code="GENERATE_FALLBACK_FAILED",
                             params={"primary": cause, "fallback": failure.code,
                                     "detail": str(failure)[:300]}) from failure
        # Same bookkeeping as the primary path, so commit-time plan checks need no special case;
        # only the provenance says a fallback produced it.
        coverage = self.draft_coverage(node, upstream, query=True)
        self.context.outputs[node["id"]] = self._stamp_draft({
            "sql": sql, "contract": {"fallback_from": cause, "subproblem": question}, "complete": False,
            "query_ids": list(dict.fromkeys([node["id"], *[key for ref in upstream
                                                           for key in ref.get("query_ids", [])]])),
            "provenance": {"origin": "generated_fallback", "fallback_from": cause,
                           "source_refs": self.source_references(upstream)},
            "message_id": message_id, "change_explanation": change_explanation, **coverage})
        return {"status": "success", "reference_id": node["id"], "sql": sql,
                "change_explanation": change_explanation,
                "fallback": {"tool": "write_sql", "from": cause}}

    async def _stream_artifact(self, system, payload, purpose="sql"):
        """Return SQL, message ID and public explanation from the same streamed response.

        Shared by write_sql and the generate_sql fallback so both keep the same UI events
        (temporary streamed message, then the parsed SQL).
        """
        message_id, markdown = await self.stream_message(system, payload, purpose=purpose)
        await self.emit("message.end", {"message_id": message_id, "temporary": True})
        sql = single_sql_block(markdown)
        if sql is None:
            raise CoderError("The model did not return one complete SQL block; the current SQL is unchanged",
                             code="SQL_BLOCK_INVALID")
        return sql, message_id, sql_change_explanation(markdown)

    async def write_sql(self, instruction, node_id, reference_ids=None, base_reference=None):
        self.policy.before_tool("write_sql", {})
        self.draft_id(node_id)
        node, references = await self.plan_references(node_id, reference_ids, "write_sql")
        # An empty workspace has no editing baseline. A model that asks for "current" here means
        # "write the first draft", so the request is honoured by ignoring the baseline rather than
        # rejecting the call — rejecting it would only make it retry the same impossible request.
        if not self.context.has_sql:
            base_ref = None
        elif base_reference:
            base_ref = self.normalize_reference(base_reference)
        else:
            base_ref = f"sql_v{self.context.sql_version}"
        if base_reference and self.context.has_sql:
            base = self.context.history_refs.get(base_ref)
            if not base or not base.get("full_loaded"):
                raise CoderError("The historical editing baseline was not read in full; call read_sql(scope=full)",
                                 code="BASELINE_NOT_FULLY_READ")
            base_sql = base["sql"]
        else:
            base_sql = self.context.current_sql
        coverage = self.draft_coverage(node, references, base_ref=base_ref)
        writing_target = self.context.target if self.context.target.get("reference") == base_ref else {"reference": base_ref}
        if not writing_target.get("is_selection"):
            writing_target = {key: value for key, value in writing_target.items() if key != "sql"}
        writing_evidence = self.context.debug_evidence
        if (writing_evidence.get("sql_version") is not None and
                base_ref != f"sql_v{writing_evidence['sql_version']}"):
            writing_evidence = {}
        from .sql_coder_profiles import profile_rules
        system = (
            f"You are a DBA SQL coding assistant. Answer in {target_language_name(coder_lang(self.context))} "
            "with ONE ```sql fenced block holding the complete SQL, and put any change explanation in a "
            "short sentence outside that block. Never wrap the SQL in JSON, in an object, or in a named "
            "field: the fenced block is the only accepted form. Preserve confirmed filters, "
            "aggregation grain and reference contracts. Compose dependencies in SQL using CTE/JOIN/subquery "
            "or procedure flow. Support queries, DDL/DML, functions, scripts, procedures and local repairs. "
            "When plan_node is provided, implement its approved question, inputs and outputs; "
            "writing_instruction is supplemental and must not replace that contract. "
            "When composing, include every required branch from references in the complete artifact. "
            "Reuse the provided query drafts for business retrieval rather than inventing replacement queries. "
            "Do not execute SQL, invent row values or claim runtime validation. When sample_evidence is "
            "present it is ground truth for real values: always check the sample values before deciding "
            "enum encodings, date columns, join keys or units, never contradict them, and never paste "
            "raw rows into the SQL or the explanation. Write the complete revised "
            "artifact, not a diff, ellipsis or an isolated incomplete fragment."
            + (CODER_THINKING_RULES if self.context.thinking_applied else "")
            + profile_rules(self.context))
        payload = {"goal": self.context.goal, "latest_instruction": self.context.instruction,
                   "memory_context": self.context.schema.get("memory_context", {}),
             "writing_instruction": instruction, "dialect": self.context.dialect,
             "plan_node": node, "execute_plan": self.context.execute_plan,
             "current_sql": base_sql, "editing_base": {"reference_id": base_ref, "sql": base_sql},
             "instruction_precedence": "The latest explicit change overrides conflicting older conditions while the rest are kept; a targeted undo preserves later unrelated edits",
             "confirmed": self.context.confirmed,
             # Names up front; columns only for what this run actually read.
             "table_index": schema_index_of(self.context.schema),
             "schema_read": self.schema_read_payload(),
             "approved_plan": self.context.plan_for_prompt(),
             "sample_evidence": self.sample_evidence(),
             "target": writing_target, "debug_evidence": writing_evidence,
             "references": references, "conversation": self.context.conversation}
        # Preserve terminators, GO and DELIMITER: this artifact may be a complete script/SP.
        sql, message_id, change_explanation = await self._stream_artifact(system, payload)
        sources = [base_ref] if base_ref else []
        sources += self.source_references(references)
        self.context.outputs[node_id] = self._stamp_draft({
            "sql": sql, "contract": instruction, "change_explanation": change_explanation,
            "query_ids": list(dict.fromkeys(key for ref in references for key in ref.get("query_ids", []))),
            "complete": True, "message_id": message_id,
            "provenance": {"origin": "revision" if base_ref else "generated", "editing_base_ref": base_ref,
                           "source_refs": list(dict.fromkeys(sources)),
                           "change_refs": [ref["id"] for ref in references if ref.get("change_ref")]}, **coverage})
        notice = self.context.compose_notice
        self.context.compose_notice = {}
        result = {"status": "success", "reference_id": node_id, "sql": sql, "complete": True,
                  "change_explanation": change_explanation}
        if notice:
            result.update({
                "composed": True, "composed_from": notice.get("composed_from") or [],
                "note": f'write_sql(node_id="{notice.get("requested_node")}") was executed as the '
                        "final compose, not as the implementation of that node: commit this draft."})
        return result

    async def revise_sql(self, **kwargs):
        # Same gate as a tool call: a programmatic caller must not skip the baseline check.
        self.policy.before_tool("revise_sql", kwargs)
        return await self.write_sql(**kwargs)

    def uncomposed_draft_dependencies(self, draft):
        """Run-local drafts this artifact was generated from and may still have to compose.

        Structural only. A reference to a committed version (`sql_vN` / `change_sql_vN`) is an
        editing baseline the generator already wrote against, so it is never a dependency.
        Counting the drafts produced so far in the run (`len(outputs)`) is deliberately not used:
        it blamed a standalone draft for unrelated work in progress, which blocked single-node
        answers that had nothing left to compose.
        """
        contract = draft.get("contract")
        upstream = contract.get("upstream_contracts_and_sql") if isinstance(contract, dict) else None
        dependencies = []
        for reference in upstream or []:
            reference_id = str((reference or {}).get("id") or "")
            if not reference_id or not self.context.outputs.get(reference_id):
                continue
            if re.fullmatch(r"(?:sql_v|change_sql_v)[1-9]\d*", reference_id):
                continue
            dependencies.append(reference_id)
        return list(dict.fromkeys(dependencies))

    async def commit_sql_revision(self, reference_id):
        self.policy.before_tool("commit_sql_revision", {})
        draft = self.context.outputs.get(reference_id)
        if not draft or not draft.get("sql"):
            # Name what was received, what is legal now and what to do next: the bare message made
            # the model retry the same id four times and then answer "already updated" instead.
            drafts = draft_references(self.context)
            received = str(reference_id)
            if re.fullmatch(r"sql_v[1-9]\d*", received) and self.context.has_sql:
                raise CoderError(
                    f"{received} is already a committed version; commit_sql_revision only takes a "
                    "draft from this run",
                    code="DRAFT_MISSING",
                    params={"received": received, "valid_drafts": drafts[:10],
                            # omit base_reference: revise_sql edits the current SQL by default, and
                            # naming a historical baseline would demand read_sql(scope=full) first.
                            "fix": "call revise_sql with the change you want (it edits the current "
                                   "SQL by default), then commit the draft id it returns"})
            raise CoderError(
                "Cannot commit a missing SQL draft",
                code="DRAFT_MISSING",
                params={"received": received, "valid_drafts": drafts[:10],
                        "fix": (f'commit_sql_revision(reference_id="{drafts[-1]}")' if drafts else
                                f"no draft exists in this run yet: call "
                                f"{self.policy.next_delivery_tool()} to produce the required artifact, "
                                "then commit its draft id")})
        if draft.get("committed"):
            raise CoderError(
                f"{reference_id} is already the current version; a committed draft cannot be "
                "committed again",
                code="DRAFT_ALREADY_COMMITTED",
                params={"received": str(reference_id), "valid_drafts": draft_references(self.context)[:10],
                        "fix": "call revise_sql for a further change, or reply to explain the delivered version"})
        self.check_plan_draft(reference_id, draft)
        provenance = draft.get("provenance") or {}
        # All approved Plans follow the same node routing/composition contract. Ordinary
        # mode and subsequent local edits of an existing SQL do not acquire a mandatory Plan.
        if self.plan_requires_coverage() and provenance.get("origin") != "restore":
            required = {node["id"] for node in (self.context.plan or {}).get("nodes", [])
                        if node["kind"] == "query"}
            draft_coverage = set(draft.get("query_ids", []))
            if required - draft_coverage:
                generated = {key for key, item in self.context.outputs.items()
                             if item.get("sql") and key in required}
                if not (required - generated):
                    # Every node has a draft, but the one being committed is a single branch: the
                    # deliverable is the assembled artifact, never a branch.
                    compose = {"tool": "write_sql",
                               "args": {"node_id": "compose",
                                        "instruction": "Compose the approved Plan into one SQL",
                                        "reference_ids": sorted(generated)}}
                    raise CoderError(
                        f"Draft {reference_id} covers only {sorted(draft_coverage) or 'nothing'}; the "
                        f"approved Plan needs all of {sorted(required)} in one artifact. Assemble them "
                        "with one write_sql and commit that draft.",
                        code="PLAN_COMPOSE_REQUIRED",
                        params={"draft": reference_id, "draft_coverage": sorted(draft_coverage),
                                "required": sorted(required), "call": json.dumps(compose, ensure_ascii=False)})
                # The plan being executed decides the node types, so the offender and the legal
                # resolutions are named explicitly. Without them the model can only retry the same
                # rejected commit until the run is hard-stopped.
                missing = sorted(required - draft_coverage)
                present = [f"{node_id}={draft_id}"
                           for draft_id, item in self.context.outputs.items()
                           for node_id in item.get("node_ids", [])]
                next_node = (self.context.next_plan_node() or {}).get("id") or (missing[0] if missing else None)
                raise CoderError(
                    "The approved plan types these nodes as query nodes, and they have no "
                    f"generated SQL yet: {', '.join(missing)}. Call generate_sql for each of them, "
                    "then compose and commit the complete SQL.",
                    code="SP_QUERY_NODES_MISSING" if self.context.coding_profile == "sp" else "PLAN_QUERY_NODES_MISSING",
                    params={"nodes": missing, "present": present, "next_node": next_node,
                            "retry_with": ["generate_sql", "write_sql", "commit_sql_revision"]})
            missing_nodes = sorted({node["id"] for node in (self.context.plan or {}).get("nodes", [])}
                                   - set(draft.get("node_ids", [])))
            if missing_nodes:
                raise CoderError(
                    f"The final SQL does not cover Plan nodes: {', '.join(missing_nodes)}. "
                    "Implement missing nodes with their declared tools, then use write_sql to compose all branches.",
                    code="PLAN_NODES_INCOMPLETE", params={"nodes": missing_nodes})
        # Composition is obligatory only where a plan graph exists. Ordinary mode has no plan:
        # one generated SQL is the artifact, and refusing it can only strand the model (it cannot
        # un-reference anything, so it retries the same commit until the run is stopped).
        # Even in plan mode only run-local drafts count; a committed version is the baseline the
        # generator already wrote against, not something left to compose.
        dependencies = self.uncomposed_draft_dependencies(draft)
        if self.context.mode == "plan" and dependencies:
            raise CoderError(
                "This draft was generated from other drafts and is not a composed artifact: "
                f"{', '.join(dependencies)}. Compose them into one SQL with write_sql "
                "(reference_ids=[...]), then commit the composed draft.",
                code="DRAFT_DEPENDENCIES_UNCOMPOSED",
                params={"draft": reference_id, "dependencies": dependencies,
                        "retry_with": ["write_sql", "commit_sql_revision"]})
        self.check_cancel()
        self.context.commit_provenance = dict(draft.get("provenance") or {"origin": "generated", "source_refs": []})
        if draft.get("node_ids") and draft.get("plan_stamp") == self.plan_stamp():
            self.context.commit_provenance["plan_coverage"] = {
                "stamp": draft["plan_stamp"], "node_ids": draft["node_ids"], "query_ids": draft.get("query_ids", [])}
        self.context.commit_query_ids = list(draft.get("query_ids") or [])
        # The model's artifact becomes a version as soon as it is committed. The editor still
        # shows the diff of this change, but nothing waits on the human: there is no separate
        # save step and the composer is never blocked by an unresolved diff.
        committed = await asyncio.to_thread(db_thread, self.store.commit_sql, draft["sql"], self.context)
        self.context.current_sql = draft["sql"]
        self.context.sql_version = committed["version"]
        # The workspace holds SQL from this point in the run: without this, a later reference to
        # the version just committed ("explain sql_v1", a revise on the current SQL) is rejected as
        # a version that does not exist, which is what produced 120 such refusals in the first pass.
        self.context.has_sql = True
        self.context.committed_query_ids = list(draft.get("query_ids") or [])
        self.context.committed_plan_coverage = self.context.commit_provenance.get("plan_coverage", {})
        self.context.execute_plan = False
        from .sql_coder_profiles import resolve_target
        self.context.target = resolve_target(draft["sql"], self.context.sql_version, {})
        self.context.debug_evidence = {}
        self.context.committed = True
        # The draft is now a version: it stops counting as "owed to the user", and committing it
        # again would create a duplicate version with identical content.
        draft["committed"] = True
        await self.emit("work_record.committed", {"revision": committed,
                                               "verification_status": "unverified"})
        if draft.get("message_id"):
            # The explanation stays in the chat; the artifact points at the version that is
            # now in the editor, instead of repeating the whole SQL.
            await self.emit("message.work_record", {"message_id": draft["message_id"],
                                                "work_record": {"kind": "sql",
                                                             "version": committed["version"]}})
        # await self.message(coder_t(self.context, "coder_msg_sql_generated",
        #                            version=committed["version"]))
        result = {"status": "success", "committed": True, "version": committed["version"],
                  "unchanged": committed.get("unchanged", False)}
        if dependencies:
            # Non-blocking: the draft went through, but the model must know it was built from
            # separate drafts so it can still decide to compose them instead of shipping a part.
            result["warnings"] = [{"code": "DRAFT_REFERENCES_OTHER_DRAFTS",
                                   "dependencies": dependencies,
                                   "hint": "verify this SQL already contains those drafts; "
                                           "if not, compose them with write_sql"}]
        return result

    def _absorb_reply_sql(self, answer, message_id):
        """A reply carrying the whole answer's SQL is a delivery, not an explanation.

        Keep it as a draft so the commit path — or the end-of-run auto-commit — can put it in the
        editor; otherwise the SQL lives only in the chat while the editor keeps the old version.
        Left alone when the turn already has a draft (the existing guard covers that), when the
        intent is explanation, when a Plan still owes query nodes, or when the answer merely
        repeats the current SQL.
        """
        if (self.context.committed or not self.context.permits_autocommit()
                or draft_references(self.context) or self.plan_requires_coverage()):
            return None
        sql = single_sql_block(answer)
        if not sql:
            return None
        if " ".join(sql.split()) == " ".join((self.context.current_sql or "").split()):
            return None
        node_id, index = "draft_reply_1", 1
        while node_id in self.context.outputs:
            index += 1
            node_id = f"draft_reply_{index}"
        self.context.outputs[node_id] = self._stamp_draft({
            "sql": sql, "contract": self.context.instruction, "complete": True,
            "message_id": message_id, "query_ids": [],
            "provenance": {"origin": "reply_extracted", "source_refs": []}})
        return node_id

    async def reply(self, instruction, reference_ids=None, verdict="delivered", evidence_refs=None):
        # Memory questions travel with the answer instead of replacing it: the user reads the
        # number and confirms the wording in the same step. Nothing here blocks the turn.
        if reference_ids is None:
            reference_ids = [] if self.context.committed else [
                *list(self.context.history_refs)[-1:], *list(self.context.history_changes)[-1:]]
        references = await self.references(reference_ids, require_full=False)
        target = self.context.target
        if references and target.get("reference") not in {ref["id"] for ref in references}:
            target = {}
        if not target.get("is_selection"):
            target = {key: value for key, value in target.items() if key != "sql"}
        evidence = self.context.debug_evidence
        if references and evidence.get("sql_version") is not None and not any(
                ref["id"] == f"sql_v{evidence['sql_version']}" for ref in references):
            evidence = {}
        from .sql_coder_profiles import profile_rules
        message_id, answer = await self.stream_message(
            "Answer this SQL question in Markdown in "
            f"{target_language_name(coder_lang(self.context))}. Explain the delivered work, a verified "
            "no_change, or a genuine blocked result according to verdict. Never promise, recommend "
            "or restate a SQL change the user asked you to perform as if it were delivered. "
            "For blocked, state the reason and unfinished work. For no_change, explain why the "
            "existing SQL needs no change using the evidence. "
            "do not claim database runtime validation and do not output a hidden reasoning trace. "
            "Ground historical explanations in the provided references and actual diff. A range reference "
            "is an excerpt: explain its declared range, do not claim it is the complete SQL. "
            "Distinguish recorded intent from an inferred reason. Do not paste a complete SQL statement; "
            "quote at most one clause under discussion." + profile_rules(self.context),
            {"instruction": instruction, "verdict": verdict, "evidence_refs": evidence_refs,
             "latest_instruction": self.context.instruction,
                   "memory_context": self.context.schema.get("memory_context", {}),
             "memory_write": self.context.schema.get("memory_write"),
             "business_memory": self.context.schema.get("business_memory", []),
             "query_constraints": self.context.schema.get("query_constraints", []),
             "current_sql": None if references else self.context.current_sql, "references": references,
             "history_overview": self.context.history_overview, "history_search": self.context.history_search,
             "target": target, "debug_evidence": evidence,
             "confirmed": self.context.confirmed,
             "conversation": self.context.conversation,
             "table_index": schema_index_of(self.context.schema),
             "schema_read": self.schema_read_payload()},
            thinking=False, purpose="reply")
        if not answer:
            raise CoderError("The model returned no valid answer; adjust the question or retry", code="REPLY_EMPTY")
        await self.emit("message.end", {"message_id": message_id})
        self.context.reply_verdict = verdict
        draft = self._absorb_reply_sql(answer, message_id)
        if draft:
            # Tell the planner the SQL is already a draft, so its next step is one commit rather
            # than writing the same SQL again (and drifting from what the user just read).
            return {"status": "success", "answered": True, "draft": draft,
                    "note": f'The answer carried a complete SQL block; it is saved as {draft} and has '
                            f'not been committed yet. Call commit_sql_revision(reference_id="{draft}") '
                            f'to deliver it, then reply.'}
        return {"status": "success", "answered": True}

    async def read_revision(self, kind, version):
        if kind == "sql":
            return await self.read_sql(f"sql_v{version}")
        return {"status": "success", "revision": await asyncio.to_thread(db_thread, self.store.read_revision, kind, int(version))}

    async def restore_revision(self, kind, version=None, target=None):
        if kind not in {"sql", "plan"}:
            raise CoderError("Invalid restore kind", code="RESTORE_KIND_INVALID")
        if (version is None) == (target is None):
            raise CoderError("Provide exactly one of version or target", code="RESTORE_SELECTOR_REQUIRED")
        resolved = self._restore_version(kind, version, target)
        revision = await asyncio.to_thread(db_thread, self.store.read_revision, kind, resolved)
        if kind == "plan":
            return await self.publish_plan(revision["graph"],
                                           "Restored historical plan; human review is still required", _origin="restore")
        self.context.outputs["restored"] = self._stamp_draft({
            "sql": revision["content"], "complete": True,
            "provenance": {"origin": "restore", "editing_base_ref": f"sql_v{resolved}",
                           "source_refs": [f"sql_v{resolved}"]}})
        return await self.commit_sql_revision("restored")

    def _restore_version(self, kind, version, target):
        """Resolve a structured restore selector into an absolute version (no text parsing)."""
        if target is None:
            if isinstance(version, bool) or not re.fullmatch(r"[1-9]\d*", str(version)):
                raise CoderError("Restore version must be a positive integer", code="RESTORE_VERSION_INVALID")
            return int(version)
        if target not in {"previous", "first"}:
            raise CoderError("Invalid restore selector", code="RESTORE_TARGET_INVALID")
        current = self.context.plan_version if kind == "plan" else self.context.sql_version
        if target == "previous":
            if current <= 1:
                raise CoderError("No earlier version is available to restore", code="RESTORE_NO_PREVIOUS")
            return current - 1
        reference = (self.context.history_overview or {}).get("first_ref") if kind == "sql" else None
        if not reference:
            raise CoderError("Cannot locate the earliest version", code="RESTORE_FIRST_UNAVAILABLE")
        return sql_version(reference)
