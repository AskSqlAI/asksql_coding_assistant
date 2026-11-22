from enum import Enum


class AgentEventType(Enum):
    PLAN_CREATED = "plan_created"
    PLAN_UPDATED = "plan_updated"
    GROUP_STARTED = "group_started"
    GROUP_COMPLETED = "group_completed"
    NODE_STATUS = "node_status"
    ARTIFACT_READY = "artifact_ready"
    ANALYSIS_RESULT = "analysis_result"
    """智能体事件类型枚举"""
    THOUGHT = "thought"  # 智能体思考
    TOOL_CALL = "tool_call"  # 工具调用
    TOOL_RESULT = "tool_result"  # 工具执行结果
    FINAL_ANSWER = "final_answer"  # 最终答案
    ERROR = "error"  # 错误信息
    SESSION_COMPLETED = "session_completed"  # 会话完成
    TOOL_EXECUTION_START = "tool_execution_start"  # 工具执行开始
    TOOL_EXECUTION_RESULT = "tool_execution_result"  # 工具执行结果
    TOOL_EXECUTION_ERROR = "tool_execution_error"  # 工具执行错误
    SQL_GENERATION_START = "sql_generation_start"  # SQL生成开始
    FINAL_SQL_GENERATION_RESULT = "final_generate_sql_result"  # SQL生成结果
    DATA_QUERY_START = "data_query_start"  # 数据查询开始
    DATA_QUERY_RESULT = "data_query_result"  # 数据查询结果
    INTENT_ANALYSIS_START = "intent_analysis_start"  # 意图分析开始
    INTENT_ANALYSIS_RESULT = "intent_analysis_result"  # 意图分析结果
    REPORT_START = "report_start"  # 报告生成开始
    REPORT_CONTENT = "report_content"  # 报告生成内容
    REPORT_BLOCK = "report_block"  # 报告结构化数据块
    REPORT_END = "report_end"  # 报告生成结束
    REPORT_STAGE_UPDATE = "report_stage_update"  # 报告阶段状态更新
    REPORT_SCRIPT_STATUS = "report_script_status"  # 报告补算状态
    FINAL_REPORT_DATA_COMPLETION_RESULT = "final_report_data_completion_result"  # 报告阶段2补算结果
    FINAL_ATTRIBUTION_ANALYSIS_RESULT = "final_attribution_analysis_result"  # 归因分析结果
    THOUGHT_COMPLETED = "thought_completed"  # 思考完成
    EXECUTION_STOPPED = "execution_stopped"  # 执行被截断
    COMPLETION_MESSAGE = "completion_message"  # 任务结束提示
    HOOK_REQUIRED = "hook_required"  # 执行前 Hook 等待确认
    HOOK_UPDATED = "hook_updated"  # Hook 草稿已更新
    HOOK_CONFIRMED = "hook_confirmed"  # Hook 已确认并继续执行
    HOOK_CANCELLED = "hook_cancelled"  # Hook 已取消
