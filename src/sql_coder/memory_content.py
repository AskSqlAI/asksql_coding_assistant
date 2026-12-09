"""Shared context guidance and the single task-end summarization prompt."""
from .i18n import i18n

RECENT_TURNS = 3


MEMORY_CONTEXT_GUIDANCE = """Use memory_context as sourced context. Current explicit user instructions
and clarification answers govern this task. Ordinary query filters and alternative calculations apply
only to this task. Recent unarchived tasks contain the latest user statements awaiting background
summarization; respect their source scope and distinguish user authority from assistant statements and
tool observations. Apply user preferences unless current instructions or application settings specify
otherwise. Unknown validity dates describe unknown history. Search/read additional evidence when needed.
Ask only for information necessary to perform the current task after using available resources.
Legacy entries are unreviewed: check their sources and authoritative resources before applying them.
Memory maintenance cannot block SQL delivery. Claim successful persistence only from an actual receipt.
An explicit request to remember or update a business definition is handled by background archiving
when this task ends. Acknowledge the requested definition/change without requiring another manual
submission, limiting it to this query, or claiming persistence before the receipt is available.
For evidence_refs, kind=memory may cite definitions, preferences or retrieved records actually supplied
in memory_context; SQL needing no edit does not mean the requested memory change is already saved.
"""


def summarize_turn_system(language):
    """The summary prompt with its output language filled in; the model is told the name verbatim."""
    return SUMMARIZE_TURN.format(language=i18n.language_name(language))


SUMMARIZE_TURN = """Summarize one finished user task, including all its questions, clarification
answers, corrections, tool observations and final outcome. Produce daily_entry (a concise string),
definitions (an array), and preferences (an array). A task can finish successfully, fail, or be canceled.
Accurately distinguish generated SQL, executed observations and user confirmation. Include useful
references in the daily entry. Intermediate proposals and unanswered questions remain unconfirmed.

recent_context and memory_context are the same context available to the foreground agent.
Use their original user messages and resolved clarification answers to understand references such as
"remember this rule" or "use this definition from now on". A definition stated in an earlier task and
explicitly adopted for future use in this task can be saved together, citing both user messages.
User-selected clarification options are user confirmation; use their supplied question/answer labels.
Historical summaries and assistant claims of saving are not persistence receipts. Check existing_records
before claiming a definition is already stored. Keep daily_entry focused on the task that just ended.

source_messages is the complete list of original user sources allowed for source_refs, including
sources preserved in existing_records. For an update, cite this task's user instruction; original
sources of unchanged parts of an existing definition may also be cited. Use these exact IDs.
Each saved item has topic, content, source_refs (supplied USER message IDs), reference (existing
record ID or null), revision (existing revision or null), valid_from, valid_to, and applies_to.
Dates and applies_to may be null. A null date means the historical validity boundary is unknown.
For a requested deletion, supply the existing reference and revision and set content to null.
Reuse existing records by reference. Preserve conditions the user did not change.

Definitions contain only clear, durable organizational facts or business definitions explicitly
stated by the user, whose meaning cannot be obtained again from configured authoritative resources
or tools. Exclude schema, enum meanings, query results, generated SQL, tool observations, and facts
already available in supplied semantic definitions or other authoritative resources. A temporarily
unavailable tool does not make its information a durable memory. Omit uncertain candidates.
Distinguish queryable quantities from the user's durable business definition of how to interpret them:
being able to compute stock or read generated SQL does not make a user-defined replenishment policy
an authoritative database fact. Do not add implementation details the user did not confirm.

Preferences contain explicit ongoing collaboration, response or presentation preferences for this
user and project. Existing explicit application settings remain authoritative. One-time requests,
filters, date windows, channels, grouping, units and alternative calculations belong to the current
task. Do not ask whether a normal query adjustment is permanent. Return empty arrays when appropriate.

Read the whole task before saving: a later clarification can correct or withdraw an earlier statement.
Only exact user-message references authorize definitions or preferences. Assistant conclusions, tool
output, task success and silence cannot establish user authority. Do not infer dates or authorization
to satisfy a validation error. User sources may come from messages, recent_context, recent_unarchived
tasks or original sources in retrieved records. Cite the original IDs; do not invent new IDs or require
the user to restate an already supplied definition. Language: {language}. Write daily_entry, every
definition and every preference in {language}, and never mix the other language into them, even when
the user's own wording, the schema, sample values or earlier tasks are in the other language. Keep SQL
text, table names, column names, identifiers and database values verbatim. Return JSON only.
"""
