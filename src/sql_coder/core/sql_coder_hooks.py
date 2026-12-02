"""Coder human decisions implemented through SmartAgent's registered after-tool hooks."""
import time
import uuid

from ..agent.hooks import ExecutionHookRegistry
from ..agent.hooks.base import BaseExecutionHook, HookResolutionResult
from ..i18n import i18n
from .sql_coder_contracts import CoderError, merge_confirmed, normalize_coder_answers


class CoderHook(BaseExecutionHook):
    trigger = "after_tool"
    source_tool = ""

    def __init__(self, session=None):
        self.session = session

    @property
    def lang(self):
        """Language captured with the checkpoint so a resumed run keeps it.

        ``session`` is None when the registry is only used to resolve a stored checkpoint.
        """
        context = getattr(self.session, "context", None)
        return i18n.normalize_lang(getattr(context, "output_lang", None) or "english")

    def should_interrupt_after(self, tool_name, args, observation, context):
        return (tool_name == self.source_tool and isinstance(observation, dict)
                and observation.get("status") == "review_ready")

    def build_after_checkpoint(self, tool_name, args, observation, context):
        ctx = self.session.context
        return {"schema_version": 2, "hook_id": str(uuid.uuid4()), "hook_type": self.hook_type,
                "status": "pending", "resume_strategy": "next_planner_step",
                "session_id": ctx.session_id, "source_run_id": ctx.run_id,
                "created_at": int(time.time()), "base_sql_version": ctx.sql_version,
                "plan_version": ctx.plan_version, "plan_hash": ctx.plan_hash,
                "resume_phase": ctx.phase, "goal": ctx.goal,
                "coding_profile": ctx.coding_profile, "request_intent": ctx.request_intent,
                "turn_deliverable": ctx.turn_deliverable,
                "output_lang": i18n.normalize_lang(getattr(ctx, "output_lang", None) or "english"),
                "target": {key: value for key, value in ctx.target.items() if key != "sql"},
                "debug_evidence": ctx.debug_evidence}

    def cancel(self, checkpoint, submission, context=None):
        if submission.get("hook_action") == "cancel":
            submitted = str((context or {}).get("instruction") or "")
            return HookResolutionResult("cancelled", {**checkpoint, "status": "cancelled"},
                {"phase": "idle", "instruction": submitted, "clear_pending": True},
                resume_strategy="stop")
        return None


class CoderClarificationHook(CoderHook):
    hook_type = "coder_clarification"
    source_tool = "request_clarification"

    def build_after_checkpoint(self, tool_name, args, observation, context):
        return {**super().build_after_checkpoint(tool_name, args, observation, context),
                "questions": observation["questions"]}

    async def after_persisted(self, checkpoint, observation):
        await self.session.emit("clarification.requested", {"checkpoint_id":checkpoint["hook_id"], "questions":checkpoint["questions"]})
        await self.session.message(i18n.t("coder_msg_clarification_pending", self.lang))

    async def resolve_submission(self, checkpoint, submission, context):
        cancelled = self.cancel(checkpoint, submission, context)
        if cancelled:
            return cancelled
        if submission.get("hook_action") not in {None, "answer"}:
            raise CoderError("Clarification submission action is invalid", code="CLARIFICATION_ACTION_INVALID")
        updated = dict(checkpoint)
        instruction = context["instruction"]
        confirmed = list(context.get("confirmed") or [])
        clarification = {"questions": checkpoint["questions"], "answer": instruction}
        if "clarification_answers" in submission:
            answers, instruction = normalize_coder_answers(submission["clarification_answers"],
                                                           checkpoint["questions"],
                                                           checkpoint.get("output_lang") or self.lang)
            updated["answers"] = answers
            clarification.update(answer=instruction, answers=answers)
            # Confirmed facts stay structured and are de-duplicated by question_id; the
            # previous behaviour matched a localized "question：" prefix in free text.
            confirmed = merge_confirmed(confirmed, [
                {"question_id": answer["question_id"], "question": answer["question"],
                 "answer": answer["answer_text"]} for answer in answers])
        return HookResolutionResult("resolved", updated,
            {"instruction": instruction, "phase": checkpoint.get("resume_phase") or context["phase"],
             "output_lang": checkpoint.get("output_lang") or self.lang,
             "clarification": clarification, "confirmed": confirmed[-30:], "clear_pending": False},
            resume_strategy="next_planner_step")


class CoderPlanReviewHook(CoderHook):
    hook_type = "coder_plan_review"
    source_tool = "publish_plan"

    def should_interrupt_after(self, tool_name, args, observation, context):
        return ((tool_name == "publish_plan" or (tool_name == "restore_revision" and args.get("kind") == "plan"))
                and isinstance(observation, dict) and observation.get("status") == "review_ready")

    def pending_artifact(self, observation):
        return observation["candidate"]

    async def after_persisted(self, checkpoint, observation):
        ctx = self.session.context
        ctx.plan = observation["candidate"]["graph"]
        ctx.plan_version, ctx.plan_hash = checkpoint["plan_version"], checkpoint["plan_hash"]
        ctx.phase = "awaiting_plan_review"
        await self.session.emit("plan.published", {"plan_ref": f"plan_v{ctx.plan_version}",
            "version":ctx.plan_version, "checkpoint_id":checkpoint["hook_id"],
            "origin":checkpoint["origin"], "status":"pending_review"})
        await self.session.emit("message.end", {"message_id": observation["message_id"],
                                "work_record": {"kind": "plan", "version": ctx.plan_version}})

    async def resolve_submission(self, checkpoint, submission, context):
        cancelled = self.cancel(checkpoint, submission, context)
        if cancelled:
            return cancelled
        explicit = submission.get("hook_action")
        if explicit not in {None, "approve", "revise"}:
            raise CoderError("Plan review action is invalid", code="PLAN_REVIEW_ACTION_INVALID")
        # Approval is a structured decision: an explicit approve action with no free-text
        # modification attached. It is never inferred from the wording of the message.
        instruction = str(context.get("instruction") or "").strip()
        approve = explicit == "approve" and not instruction
        if explicit == "approve" and instruction:
            raise CoderError("An approval message may not contain modifications; update and review the plan first",
                             code="PLAN_APPROVAL_CONTAINS_EDITS")
        if approve:
            if checkpoint.get("revision_requested"):
                raise CoderError("The plan revision is still pending; update it before approving, or describe the "
                                 "plan version to restore", code="PLAN_REVISION_PENDING")
            plan = context.get("plan")
            if (not plan or submission.get("plan_hash") != plan.content_hash or
                    checkpoint["plan_version"] != plan.version or checkpoint["plan_hash"] != plan.content_hash):
                raise CoderError("The reviewed plan version has changed", code="PLAN_REVIEW_VERSION_CHANGED")
        updated = dict(checkpoint)
        if not approve:
            updated["revision_requested"] = context["instruction"]
        return HookResolutionResult("approved" if approve else "revising", updated,
            {"phase": "implementing" if approve else "planning", "approve": approve,
             "output_lang": checkpoint.get("output_lang") or self.lang,
             "clear_pending": approve, "instruction": context["instruction"]},
            resume_strategy="next_planner_step")


def build_coder_hook_registry(session=None):
    return ExecutionHookRegistry([CoderClarificationHook(session), CoderPlanReviewHook(session)])


class CoderWorkspaceHookStore:
    def __init__(self, repository, context):
        self.repository, self.context = repository, context

    def create_pending(self, checkpoint, artifact=None):
        if checkpoint["hook_type"] == "coder_plan_review":
            checkpoint["origin"] = artifact["origin"]
            self.context.commit_provenance = {"origin": artifact["origin"]}
            saved = self.repository.publish_plan(artifact["markdown"], artifact["graph"],
                                                 self.context, checkpoint=checkpoint)
            return saved["checkpoint"]
        return self.repository.wait_clarification(checkpoint["questions"], self.context, checkpoint=checkpoint)
