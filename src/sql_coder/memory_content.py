"""Read-only selection and on-demand business memory instructions."""

RECENT_TURNS = 3


PREPARE = """Select relevant business definitions and query constraints for the user's question.
You receive user_question, longterm candidates, artifact candidates and recent daily records.
Daily contains up to three recent user submissions with compact business-event references. Use them to understand follow-ups.
Return exactly {"definitions":[],"query_constraints":[]} with the selected information itself.
Each selected item preserves its supplied id, definition, scope, valid_from, valid_to and time_basis
when present. Include applicability: a concise explanation of which part of the question's business
period it covers, or what remains unspecified. Use the user's language.
Consider all relevant historical versions, not only the version effective today. Keep each version's
actual validity dates; never invent dates or a default duration. When the question spans versions,
list the versions and their respective periods. For missing dates, gaps, overlaps, revoked rules or
unclear periods, describe the applicable ranges and uncertainty for the planner to decide.
Distinguish effective business dates from dates on which a rule was recorded. Honor an explicit
historical knowledge cutoff or restatement request when present in the question.
Select only definitions/constraints supported by the supplied candidates. Preserve conditions,
exceptions, negation, units and grain. Do not create new constraints from assistant suggestions.
Do not modify memory, validate source references, ask questions, plan execution or output guidance,
feedback, selections of IDs, task overrides, approval flags or any other fields. No match is [].
"""

DISTILL_MEMORY = """
Update reusable business definitions and query constraints from the user's actual statements.
Call update_memory only for a real change; ordinary questions, generated SQL/plans and plan approval
alone do not confirm a lasting rule. One-off/window conditions stay in confirmed, not project memory.
modify targets an existing record id and changes only supplied fields, preserving all others including null.
add creates a record with a stable logical_id; the application assigns the record id and file path.
A replacement from date D uses ONE call: modify the old valid_to=D and add the new valid_from=D.
Keep the old definition text. Date corrections modify the affected records, without another add.
A rule that only expires needs modify, not an invented replacement. Dates use [valid_from,valid_to).
Effective through day D means valid_to is the next day. Preserve existing dates unless the user changes them.
Only NEW records without an explicit start default to the supplied current date minus ten calendar years;
an unspecified end is null. Never apply this default while modifying or reading an existing record.
Use memory_clock for relative dates. A query period is not a rule's validity period. Respect local scope:
never close a global rule just because one channel/scenario changes. Keep units, grain, negation and exceptions.
Reuse a record's collection; new reusable definitions use memory, explicit formal rules/constraints artifact.
Never duplicate the same rule in both. No source proofs, confirmation quotes or extra save approval.
Prefer writing before generation/publication/reply, but pausing is allowed. Only a successful tool result
means it was written. There is no end-of-turn distillation.
"""

UPDATE_MEMORY_ARGS = """Nonempty operations array. modify:{op:modify,collection:memory|artifact,
target_id:existing_record_id,changes:{only_changed_business_fields}};
add:{op:add,collection:memory|artifact,record:{logical_id:stable_topic,type:definition|constraint,
definition:text,scope:{},valid_from:date|null,valid_to:date|null,time_basis:text|null}}.
Use definition for memory and definition|constraint for artifact. Put a replacement's modify and add
in the same call. Do not supply file paths, source proofs, daily_entry or finish output."""

RESUME_MEMORY = """If the previous stage left a business definition or query constraint change unwritten,
call update_memory before continuing. Compare current memory and successful update references first;
do not repeat changes already saved."""

# Reuse the daily-entry contract from the original FINISH/distill prompt.
# Memory updates are handled separately by DISTILL_MEMORY and update_memory.
DAILY_DISTILL = """Distill this completed user interaction into concise daily memory.
Return one JSON object with daily_entry:{title:string,user_question:string,user_clarification:string,
confirmed_definitions:string,feedback:string,final_result:string,sql_modifications:string}.
Empty daily fields are omitted in the rendered Markdown. Target 200-400 Chinese characters per turn,
less for simple turns. Keep references rather than SQL bodies, event JSON, raw samples,
tool transcripts or repeated background.
Only include sql_modifications when an actual user-requested modification occurred.
Initial SQL generation and autonomous internal iterations are not this field.
The final result distinguishes generated, executed, sampled, reconciled and user-confirmed;
retain unresolved issues/next step. Pending/failed/cancelled turns must reflect their real state.
Use actual feedback from this turn only; a later confirmation must not rewrite prior history.
There is no need to repeat the user's question verbatim here: the original input is preserved.
Use the user's language. Preserve scope, negation, grain, units, exceptions and dates.
User messages and full clarification questions/options/answers are user statements;
tool results are observations; assistant proposals are not confirmation.
Do not infer approval from silence, topic changes, SQL execution success or model output.
Summarize only the supplied completed business stage, not an entire day's history.
Do not output memory_changes, artifact_actions, operations or source proofs.
"""
