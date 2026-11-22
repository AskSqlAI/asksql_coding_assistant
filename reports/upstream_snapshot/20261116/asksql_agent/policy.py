"""Business policies for the existing SmartAgent loop."""


class AgentPolicy:
    structured_results = True
    progress_guard = None

    def progress_state(self):
        return {}

    async def prefetch(self, agent, **context):
        return None

    def tool_context(self, agent, session_uuid):
        return {}

    def before_tool(self, tool_name, args):
        return None

    def suppress_result(self, tool_name):
        return False

    def is_terminal_result(self, tool_name, observation):
        return False

    def on_action(self, agent, tool_name):
        return None

    async def complete(self, agent, on_event, session_uuid, chat_id):
        return None


class AnalysisPolicy(AgentPolicy):
    """Compatibility policy: analysis owns prefetch and report publication."""
    structured_results = False

    async def prefetch(self, agent, **context):
        await agent._prefetch_domain_context(**context)

    def tool_context(self, agent, session_uuid):
        return {"prefetched_domain_context":
                agent.planner.prefetched_domain_context_by_session.get(session_uuid)}

    def suppress_result(self, tool_name):
        return tool_name == "report_summarize"

    def on_action(self, agent, tool_name):
        if tool_name == "report_summarize":
            agent.report_sql_result_appendix = True

    async def complete(self, agent, on_event, session_uuid, chat_id):
        await agent._push_all_cached_results(on_event, session_uuid, chat_id=chat_id,
                                            is_report_appendix=agent.report_sql_result_appendix)
        agent.report_sql_result_appendix = False
