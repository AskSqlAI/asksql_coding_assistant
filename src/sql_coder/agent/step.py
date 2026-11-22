from dataclasses import dataclass
from typing import Optional, Dict, Any
@dataclass
class Step:
    """
    智能体执行步骤类，用于记录智能体在执行过程中的每一步信息
    
    属性:
        thought: 智能体的思考过程描述
        action: 要执行的操作，包含工具名称和参数，None表示无操作
        observation: 执行结果观察
        retry_count: 当前 action 已重试次数
        error_reason: 从 observation 中提取的失败原因
    """
    thought: str
    action: Optional[Dict[str, Any]]
    observation: Optional[str] = None
    retry_count: int = 0  # 当前 action 已重试次数
    error_reason: Optional[str] = None  # 从 observation 中提取的失败原因
    completion_message_md: str = ""  # 面向用户的任务结束说明（Markdown）

    @staticmethod
    def _observation_text(observation) -> str:
        if observation is None:
            return ""
        if isinstance(observation, str):
            return observation
        if isinstance(observation, list):
            return "\n".join(str(item) for item in observation)
        return str(observation)

    def extract_error_reason(self) -> str:
        """从 observation 中提取失败原因，供 Planner 使用
        
        Returns:
            提取出的错误原因字符串，若不存在则返回空字符串
        """
        if isinstance(self.observation, dict) and self.observation.get("status") == "error":
            return str(self.observation.get("error") or "tool failed")
        observation_text = self._observation_text(self.observation)
        if not observation_text:
            return ""
        if "[LLM反思失败] 原因:" in observation_text:
            start = observation_text.find("原因:") + 3
            end = observation_text.find(" | 输出:")
            return observation_text[start:end]
        elif "[规则验证失败]" in observation_text:
            return "输出不符合基础规则"
        elif "[执行异常]" in observation_text:
            return observation_text.split("[执行异常]", 1)[-1].strip() or "工具执行时发生异常"
        elif "[错误]" in observation_text:
            return observation_text.split("[错误]", 1)[-1].strip() or "调用错误"
        elif "工具调用失败:" in observation_text:
            return observation_text.split("工具调用失败:", 1)[-1].strip() or "调用错误"
        return ""
