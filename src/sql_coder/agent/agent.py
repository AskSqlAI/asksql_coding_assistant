"""Coder-only extraction of SmartAgent's plan/tool/after-hook execution path.

The source snapshot contains the full upstream loop. Reporting, Redis and
before-tool analysis hooks are intentionally outside this standalone runtime.
"""
import asyncio
from .step import Step
from ..core.sql_coder_contracts import CoderError
from .progress import AgentProgressError
from ..errors import ContractError, ModelError, DatabaseError
import sqlite3
from filelock import Timeout as LockTimeout


class SmartAgent:
    def __init__(self, tools, max_steps, max_retries, *, planner, policy,
                 hook_registry, hook_checkpoint_store):
        self.tools = {tool.name: tool for tool in tools}
        self.max_steps, self.max_retries = max_steps, max_retries
        self.planner, self.policy = planner, policy
        self.hook_registry, self.hook_checkpoint_store = hook_registry, hook_checkpoint_store
        self.history = []
        self.save_history = None

    async def run(self, *, user_question, on_event=None, resume_from_hook=None, **context):
        history = self.history
        for index in range(self.max_steps):
            try:
                step = await self.planner.plan_next_step(user_question, None, history, {},
                                                         output_lang=context.get("output_lang"))
            except (CoderError, ModelError) as error:
                if getattr(error, "code", "") == "CODER_COMPLETION_RETRY_EXHAUSTED":
                    raise
                history.append(Step(thought="", action=None, observation={
                    "status": "error", "code": getattr(error, "code", "MODEL_REQUEST_FAILED"),
                    "error": str(error), "next_action": "Correct the decision using the existing evidence."}))
                if self.save_history:
                    self.save_history(history)
                continue
            if step.action is None:
                # A no-action step is a claim that the turn is over, so the policy judges it
                # before the run can end. A rejection is another observation for the next
                # decision, exactly like a failed tool.
                rejected = await self.policy.before_finish(step, history)
                if rejected is not None:
                    step.observation = rejected
                    history.append(step)
                    if self.save_history:
                        self.save_history(history)
                    continue
                return {"completed": True, "final_answer": step.completion_message_md}
            tool_name, args = step.action["tool"], step.action["args"]
            if on_event:
                await on_event("tool.started", {"tool_name": tool_name, "arguments": args})
            guard = self.policy.progress_guard
            observation = guard.before_action(step.action, self.policy.progress_state(), step.retry_count) if guard else None
            if observation is None:
                try:
                    if step.retry_count > self.max_retries:
                        raise AgentProgressError("Tool retry budget exhausted", code="TOOL_RETRY_LIMIT")
                    self.policy.before_tool(tool_name, args)
                    if tool_name not in self.tools:
                        raise CoderError(f"Unknown tool: {tool_name}", code="UNKNOWN_TOOL")
                    tool = self.tools[tool_name]
                    observation = await tool.execute(**args)
                except (CoderError, ContractError, ModelError, DatabaseError, sqlite3.OperationalError, LockTimeout) as error:
                    if getattr(error, "code", "") == "CODER_COMPLETION_RETRY_EXHAUSTED":
                        # The completion budget running out is this run's outcome, not another
                        # observation: converting it would reset the streak and the loop would
                        # later die with a generic step-limit failure instead of the real reason.
                        raise
                    observation = {"status": "error", "code": getattr(error, "code", type(error).__name__),
                                   "error": str(error), "params": getattr(error, "params", getattr(error, "details", {})),
                                   "effect": "unknown",
                                   "next_action": "Inspect the error and existing receipts before retrying a write. "
                                                  "Correct arguments, obtain evidence, or use another available tool."}
            if guard:
                observation = guard.observe(step.action, observation, self.policy.progress_state())
            step.observation = observation
            history.append(step)
            if self.save_history:
                self.save_history(history)
            if on_event:
                await on_event("tool.finished", {"tool_name": tool_name, "observation": observation})
            hook = self.hook_registry.match_after(tool_name, args, observation, context)
            if hook:
                checkpoint = hook.build_after_checkpoint(tool_name, args, observation, context)
                saved = await asyncio.to_thread(self.hook_checkpoint_store.create_pending,
                                               checkpoint, hook.pending_artifact(observation))
                await hook.after_persisted(saved, observation)
                return {"hook_pending": True, "checkpoint": saved}
            if self.policy.is_terminal_result(tool_name, observation):
                return {"completed": True}
        raise AgentProgressError("Agent step budget exhausted", code="AGENT_STEP_LIMIT")
