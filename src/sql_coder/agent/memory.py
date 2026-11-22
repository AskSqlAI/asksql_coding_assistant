from dataclasses import dataclass
from typing import List, Dict, Any, Optional
from datetime import datetime
from contextvars import ContextVar
# 从统一的logger模块导入
import logging
class Log:
    logger = logging.getLogger(__name__)
logger = Log.logger



@dataclass
class ToolCallRecord:
    """工具调用记录"""
    tool_name: str
    parameters: Dict[str, Any]
    success: bool
    result: Optional[str] = None
    error_reason: Optional[str] = None
    timestamp: datetime = None
    
    def __post_init__(self):
        if self.timestamp is None:
            self.timestamp = datetime.now()


@dataclass
class RoundMemory:
    """一轮对话的记忆"""
    round_id: str
    chat_id: str  # 新增chat_id字段，用于区分不同对话框
    user_question: str
    tool_calls: List[ToolCallRecord]
    has_final_answer: bool = False
    final_answer: Optional[str] = None
    start_time: datetime = None
    end_time: Optional[datetime] = None
    
    def __post_init__(self):
        if self.start_time is None:
            self.start_time = datetime.now()
    
    def add_tool_call(self, tool_name: str, parameters: Dict[str, Any], result: str, success: bool, error_reason: Optional[str] = None):
        """添加工具调用记录"""
        record = ToolCallRecord(
            tool_name=tool_name,
            parameters=parameters,
            result=result,
            success=success,
            error_reason=error_reason
        )
        self.tool_calls.append(record)
    
    def set_final_answer(self, answer: str):
        """设置最终答案"""
        self.has_final_answer = True
        self.final_answer = answer
        self.end_time = datetime.now()
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典格式"""
        return {
            "round_id": self.round_id,
            "chat_id": self.chat_id,  # 增加chat_id字段
            "user_question": self.user_question,
            "tool_calls": [
                {
                    "tool_name": call.tool_name,
                    "parameters": call.parameters,
                    "success": call.success,
                    "result": call.result,
                    "error_reason": call.error_reason,
                    "timestamp": call.timestamp.isoformat()
                }
                for call in self.tool_calls
            ],
            "has_final_answer": self.has_final_answer,
            "final_answer": self.final_answer,
            "start_time": self.start_time.isoformat(),
            "end_time": self.end_time.isoformat() if self.end_time else None
        }


class MemoryManager:
    """记忆管理器"""
    
    def __init__(self, max_rounds: int = 5):
        # Each concurrent task has its own current round; shared chat history is explicit.
        self._memory_context = ContextVar("analysis_current_memory", default=None)
        self._chat_context = ContextVar("analysis_current_chat", default=None)
        # 改为按 chat_id 存储记忆，格式: {chat_id: [RoundMemory, ...]}
        self.memories_by_chat: Dict[str, List[RoundMemory]] = {}
        # 按 chat_id 维护成功 SQL 结果的轻量引用，供下一轮 planner 复用
        self.sql_result_refs_by_chat: Dict[str, List[Dict[str, Any]]] = {}
        # 当前正在处理的chat_id
        self.current_chat_id: Optional[str] = None
        self.current_memory: Optional[RoundMemory] = None
        self.max_rounds = max_rounds  # 最大轮数限制

    @property
    def current_memory(self):
        return self._memory_context.get()

    @current_memory.setter
    def current_memory(self, value):
        self._memory_context.set(value)

    @property
    def current_chat_id(self):
        return self._chat_context.get()

    @current_chat_id.setter
    def current_chat_id(self, value):
        self._chat_context.set(value)
    
    def start_new_round(self, round_id: str, chat_id: str, user_question: str) -> List[RoundMemory]:
        """开始新的对话轮次"""
        # 更新当前正在处理的chat_id
        self.current_chat_id = chat_id
        
        # 如果这个 chat_id 还没有对应的记忆列表，创建一个新的
        if chat_id not in self.memories_by_chat:
            self.memories_by_chat[chat_id] = []
        
        # 获取当前 chat_id 的记忆列表
        chat_memories = self.memories_by_chat[chat_id]
        # logger.info(f"start_new_round: {chat_memories}")
        
        # 检查是否超过最大轮数限制，按标准滑动窗口保留最近 max_rounds-1 轮，
        # 再加上当前即将 append 的这一轮，总数稳定在 max_rounds
        if len(chat_memories) >= self.max_rounds:
            chat_memories = chat_memories[-(self.max_rounds - 1):]
            self.memories_by_chat[chat_id] = chat_memories
        
        self.current_memory = RoundMemory(
            round_id=round_id,
            chat_id=chat_id,
            user_question=user_question,
            tool_calls=[]
        )
        chat_memories.append(self.current_memory)
        return chat_memories

    def resume_round(self, chat_id: str, round_id: Optional[str] = None) -> Optional[RoundMemory]:
        """恢复既有轮次，避免 hook 恢复时重复创建新轮次"""
        self.current_chat_id = chat_id
        chat_memories = self.memories_by_chat.get(chat_id) or []
        if not chat_memories:
            self.current_memory = None
            return None

        target_memory = None
        if round_id:
            for memory in reversed(chat_memories):
                if str(memory.round_id) == str(round_id):
                    target_memory = memory
                    break
        if target_memory is None and not round_id:
            target_memory = chat_memories[-1]

        self.current_memory = target_memory
        return target_memory
    
    def record_tool_call(self, tool_name: str, parameters: Dict[str, Any], result: str, success: bool, error_reason: Optional[str] = None):
        """记录工具调用"""
        if self.current_memory:
            self.current_memory.add_tool_call(
                tool_name=tool_name,
                parameters=parameters,
                result=result,
                success=success,
                error_reason=error_reason
            )
    
    def record_final_answer(self, answer: str):
        """记录最终答案"""
        if self.current_memory:
            self.current_memory.set_final_answer(answer)

    def record_sql_result_ref(
        self,
        chat_id: str,
        question: str,
        redis_key: str,
        source_session_uuid: Optional[str] = None,
        result_row_count: int = 0,
    ):
        """记录当前 chat 下可复用的 SQL 结果引用"""
        if not chat_id or not question or not redis_key:
            return

        refs = self.sql_result_refs_by_chat.setdefault(chat_id, [])
        # 同一问题保留最新的一条，避免 planner 提示词中出现过多重复候选
        refs = [ref for ref in refs if ref.get("question") != question]
        refs.append(
            {
                "question": question,
                "redis_key": redis_key,
                "source_session_uuid": source_session_uuid or "",
                "result_row_count": result_row_count,
                "created_at": datetime.now().isoformat(),
            }
        )
        self.sql_result_refs_by_chat[chat_id] = refs[-20:]

    def get_sql_result_refs(self, chat_id: Optional[str], limit: int = 10) -> List[Dict[str, Any]]:
        """获取指定 chat 下最近的 SQL 结果轻量引用"""
        if not chat_id:
            return []
        refs = self.sql_result_refs_by_chat.get(chat_id, [])
        return refs[-limit:]
    
    def get_current_memory(self) -> Optional[RoundMemory]:
        """获取当前记忆"""
        return self.current_memory
    
    def get_memory_summary(self) -> str:
        """获取记忆摘要，用于传递给planner"""
        if not self.current_memory:
            return ""
        
        summary_parts = []
        summary_parts.append(f"用户问题: {self.current_memory.user_question}")
        
        if self.current_memory.tool_calls:
            summary_parts.append("\n已执行的工具调用:")
            for i, tool_call in enumerate(self.current_memory.tool_calls, 1):
                status = "成功" if tool_call.success else "失败"
                summary_parts.append(f"  {i}. {tool_call.tool_name} - {status}")
                if not tool_call.success and tool_call.error_reason:
                    summary_parts.append(f"    错误原因: {tool_call.error_reason}")
        
        return "\n".join(summary_parts)
    
    def get_simplified_memory_json(self, chat_id: Optional[str] = None) -> Dict[str, str]:
        """获取简化的记忆 JSON，包含所有历史记忆的用户问题和工具调用过程"""
        # 如果没有指定chat_id，使用当前的chat_id
        target_chat_id = chat_id if chat_id else self.current_chat_id
        
        if not target_chat_id or target_chat_id not in self.memories_by_chat:
            return {"question": "", "工具调用过程": ""}
        
        # 获取目标 chat_id 的记忆列表
        chat_memories = self.memories_by_chat[target_chat_id]
        
        # 构建所有历史记忆的问题和工具调用过程
        all_questions = []
        all_tool_calls = []
        
        for memory_idx, memory in enumerate(chat_memories, 1):
            # 添加问题信息
            all_questions.append(f"轮次 {memory_idx}: {memory.user_question}")
            
            # 添加工具调用信息
            if memory.tool_calls:
                memory_tool_calls = []
                for i, tool_call in enumerate(memory.tool_calls, 1):
                    status = "成功" if tool_call.success else "失败"
                    call_info = f"{memory_idx}.{i}. {tool_call.tool_name} - {status}"
                    if not tool_call.success and tool_call.error_reason:
                        call_info += f" (错误原因: {tool_call.error_reason})"
                    memory_tool_calls.append(call_info)
                all_tool_calls.extend(memory_tool_calls)
        
        questions_str = "\n".join(all_questions)
        # tool_calls_str = "\n".join(all_tool_calls) if all_tool_calls else "无"
        
        return {
            "question": questions_str,
            # "工具调用过程": tool_calls_str
        }
    
    def merge_with_history(self, history: List[Dict[str, Any]]) -> str:
        """将记忆与历史步骤合并，生成完整的上下文信息"""
        memory_summary = self.get_memory_summary()
        
        # 如果有历史步骤，添加到记忆摘要中
        if history:
            history_str = "\n\n历史步骤详情:"
            for step in history:
                # 假设step是具有thought、action、observation和error_reason属性的对象
                history_str += f"\n\n- 思考: {step.thought if hasattr(step, 'thought') else step.get('thought', '')}"
                if hasattr(step, 'action') and step.action or step.get('action'):
                    action_val = step.action if hasattr(step, 'action') else step.get('action', None)
                    history_str += f"\n  操作: {action_val}"
                if hasattr(step, 'observation') and step.observation or step.get('observation'):
                    obs_val = step.observation if hasattr(step, 'observation') else step.get('observation', '')
                    history_str += f"\n  观察: {obs_val}"
                if hasattr(step, 'error_reason') and step.error_reason or step.get('error_reason'):
                    err_val = step.error_reason if hasattr(step, 'error_reason') else step.get('error_reason', '')
                    history_str += f"\n  错误原因: {err_val}"
            
            memory_summary += history_str
        
        return memory_summary
    
    def clear_current_memory(self):
        """清除当前记忆"""
        self.current_memory = None
    
    def clear_chat_memory(self, chat_id: str):
        """清除指定 chat_id 的所有记忆"""
        if chat_id in self.memories_by_chat:
            del self.memories_by_chat[chat_id]
        if chat_id in self.sql_result_refs_by_chat:
            del self.sql_result_refs_by_chat[chat_id]
        if self.current_chat_id == chat_id:
            self.current_chat_id = None
            self.current_memory = None
    
    def get_all_memories(self, chat_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """获取所有记忆的字典形式"""
        if chat_id:
            # 获取指定 chat_id 的记忆
            if chat_id in self.memories_by_chat:
                return [memory.to_dict() for memory in self.memories_by_chat[chat_id]]
            return []
        else:
            # 获取所有 chat_id 的记忆
            all_memories = []
            for chat_memories in self.memories_by_chat.values():
                all_memories.extend([memory.to_dict() for memory in chat_memories])
            return all_memories
    
    def get_all_simplified_memories(self, chat_id: Optional[str] = None) -> List[Dict[str, str]]:
        """获取所有记忆的简化JSON形式"""
        result = []
        
        if chat_id:
            # 获取指定 chat_id 的记忆
            if chat_id in self.memories_by_chat:
                target_memories = self.memories_by_chat[chat_id]
            else:
                return []
        else:
            # 获取所有 chat_id 的记忆
            target_memories = []
            for chat_memories in self.memories_by_chat.values():
                target_memories.extend(chat_memories)
        
        for memory in target_memories:
            # 构建工具调用过程字符串
            tool_calls_process = []
            for i, tool_call in enumerate(memory.tool_calls, 1):
                status = "成功" if tool_call.success else "失败"
                call_info = f"{i}. {tool_call.tool_name} - {status}"
                if not tool_call.success and tool_call.error_reason:
                    call_info += f" (错误原因: {tool_call.error_reason})"
                tool_calls_process.append(call_info)
            
            tool_calls_str = "\n".join(tool_calls_process) if tool_calls_process else "无"
            
            result.append({
                "question": memory.user_question,
                "工具调用过程": tool_calls_str,
                "chat_id": memory.chat_id  # 增加chat_id字段
            })
        return result

