from enum import Enum


class AgentEventType(Enum):
    """Event types emitted by the agent."""
    PLAN_CREATED = "plan_created"
    PLAN_UPDATED = "plan_updated"
    GROUP_STARTED = "group_started"
    GROUP_COMPLETED = "group_completed"
    NODE_STATUS = "node_status"
    ARTIFACT_READY = "artifact_ready"
    ANALYSIS_RESULT = "analysis_result"
    THOUGHT = "thought"  # agent reasoning
    TOOL_CALL = "tool_call"  # tool invocation
    TOOL_RESULT = "tool_result"  # tool result
    FINAL_ANSWER = "final_answer"  # final answer
    ERROR = "error"  # error message
    SESSION_COMPLETED = "session_completed"  # session finished
    TOOL_EXECUTION_START = "tool_execution_start"  # tool execution started
    TOOL_EXECUTION_RESULT = "tool_execution_result"  # tool execution result
    TOOL_EXECUTION_ERROR = "tool_execution_error"  # tool execution error
    SQL_GENERATION_START = "sql_generation_start"  # SQL generation started
    FINAL_SQL_GENERATION_RESULT = "final_generate_sql_result"  # generated SQL
    DATA_QUERY_START = "data_query_start"  # data query started
    DATA_QUERY_RESULT = "data_query_result"  # data query result
    INTENT_ANALYSIS_START = "intent_analysis_start"  # intent analysis started
    INTENT_ANALYSIS_RESULT = "intent_analysis_result"  # intent analysis result
    REPORT_START = "report_start"  # report generation started
    REPORT_CONTENT = "report_content"  # report content
    REPORT_BLOCK = "report_block"  # structured report block
    REPORT_END = "report_end"  # report generation finished
    REPORT_STAGE_UPDATE = "report_stage_update"  # report stage status update
    REPORT_SCRIPT_STATUS = "report_script_status"  # report backfill status
    FINAL_REPORT_DATA_COMPLETION_RESULT = "final_report_data_completion_result"  # report stage-2 backfill result
    FINAL_ATTRIBUTION_ANALYSIS_RESULT = "final_attribution_analysis_result"  # attribution analysis result
    THOUGHT_COMPLETED = "thought_completed"  # reasoning finished
    EXECUTION_STOPPED = "execution_stopped"  # execution cut short
    COMPLETION_MESSAGE = "completion_message"  # task completion notice
    HOOK_REQUIRED = "hook_required"  # hook awaiting confirmation before execution
    HOOK_UPDATED = "hook_updated"  # hook draft updated
    HOOK_CONFIRMED = "hook_confirmed"  # hook confirmed, execution resumes
    HOOK_CANCELLED = "hook_cancelled"  # hook cancelled
