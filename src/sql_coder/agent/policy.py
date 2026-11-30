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

    async def before_finish(self, step, history):
        """Optionally reject a no-action finish with an observation for the next decision."""
        return None

    def suppress_result(self, tool_name):
        return False

    def is_terminal_result(self, tool_name, observation):
        return False

    def on_action(self, agent, tool_name):
        return None

    async def complete(self, agent, on_event, session_uuid, chat_id):
        return None
