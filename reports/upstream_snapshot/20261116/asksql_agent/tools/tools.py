import asyncio
import inspect
import json
import base64
import uuid
from abc import ABC, abstractmethod
from typing import Any, Dict, Optional
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum
from collections import namedtuple
from asksql_business.tools.cache_ts import get_db_for_name
from asksql_business.tools.i18n import i18n
from asksql_business.tools.redis_ts import RedisHelper
from ..validator import get_validator_for_tool
# 从统一的logger模块导入
from asksql_tasks.packages import Log
logger = Log.logger

# 全局变量，用于记录每个工具的成功调用次数
tool_usage_count = {}

# 会话级别的工具使用次数记录（按 session_uuid 区分）
session_tool_usage = {}


class JSONEncoder(json.JSONEncoder):
    """
    健壮的JSON编码器，处理各种不可序列化的Python对象
    支持类型：date, datetime, time, timedelta, Decimal, bytes, set, frozenset, Enum, namedtuple。
    并包含循环引用检测和详细的日志记录。
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 用于检测循环引用
        self._visited = set()
        # 递归深度限制
        self._max_depth = 10
    
    def default(self, obj):
        # 检查循环引用
        obj_id = id(obj)
        if obj_id in self._visited:
            logger.warning(f"检测到循环引用: {type(obj).__name__}")
            return {"__circular_reference__": f"<{type(obj).__name__} object>"}
        
        try:
            # 基本类型处理
            if isinstance(obj, (date, datetime, time)):
                return obj.isoformat()
            elif isinstance(obj, timedelta):
                return {"__timedelta__": {
                    "days": obj.days,
                    "seconds": obj.seconds,
                    "microseconds": obj.microseconds
                }}
            elif isinstance(obj, Decimal):
                # 尝试保持精度，转换为字符串
                return str(obj)
            elif isinstance(obj, bytes):
                # 二进制数据转换为base64
                try:
                    # 尝试解码为字符串
                    return obj.decode('utf-8')
                except UnicodeDecodeError:
                    # 解码失败则转为base64
                    return {"__bytes_base64__": base64.b64encode(obj).decode('ascii')}
            elif isinstance(obj, (set, frozenset)):
                # 集合转换为列表
                return list(obj)
            elif isinstance(obj, Enum):
                # 枚举类型
                return {"__enum__": {
                    "name": obj.name,
                    "value": obj.value
                }}
            elif isinstance(obj, namedtuple):
                # namedtuple 转换为字典
                return {"__namedtuple__": obj._asdict(), "__type__": type(obj).__name__}
            elif hasattr(obj, '__dict__'):
                # 自定义对象，尝试序列化其属性字典
                self._visited.add(obj_id)
                try:
                    # 限制递归深度，防止栈溢出
                    if self._max_depth <= 0:
                        return {"__deep_object__": f"<{type(obj).__name__} object>"}
                    
                    # 创建临时字典用于递归序列化
                    result = {}
                    for key, value in obj.__dict__.items():
                        # 跳过私有属性和方法
                        if not key.startswith('_'):
                            try:
                                # 对每个属性单独进行 JSON 序列化
                                result[key] = json.loads(json.dumps(value, cls=JSONEncoder))
                            except Exception as e:
                                # 单个属性序列化失败时记录警告并转为字符串
                                logger.warning(f"属性序列化失败 {key}: {str(e)}")
                                result[key] = str(value)
                    return result
                finally:
                    self._visited.remove(obj_id)
            elif hasattr(obj, '__slots__'):
                # 对于使用 __slots__ 的对象
                self._visited.add(obj_id)
                try:
                    result = {}
                    for slot in obj.__slots__:
                        if hasattr(obj, slot):
                            try:
                                result[slot] = json.loads(json.dumps(getattr(obj, slot), cls=JSONEncoder))
                            except Exception as e:
                                logger.warning(f"槽属性序列化失败 {slot}: {str(e)}")
                                result[slot] = str(getattr(obj, slot))
                    return result
                finally:
                    self._visited.remove(obj_id)
            
            # 作为最后的手段，转换为字符串
            logger.debug(f"转换未知类型 {type(obj).__name__} 为字符串")
            return str(obj)
            
        except Exception as e:
            # 捕获所有序列化错误，确保程序不会崩溃
            logger.error(f"序列化对象 {type(obj).__name__} 时出错: {str(e)}")
            return {"__error__": f"无法序列化 {type(obj).__name__}: {str(e)}"}
    
    def encode(self, o):
        # 在编码前重置访问集合
        self._visited.clear()
        return super().encode(o)


cache_dict = {}


def _build_tool_cache_key(session_uuid: str, tool_name: str) -> str:
    unique_id = str(uuid.uuid4()).replace('-', '')[:10]
    return f"tool_call:{session_uuid}:{tool_name}:{unique_id}"


def _normalize_tool_result_for_cache(tool_result: Any) -> Dict[str, Any]:
    if isinstance(tool_result, dict):
        return tool_result
    if isinstance(tool_result, str):
        try:
            return json.loads(tool_result)
        except Exception:
            return {"result": tool_result}
    return {"result": tool_result}


def _cache_generate_data_result_sync(redis_client, session_uuid: str, tool_name: str, tool_result: list) -> None:
    for item in tool_result:
        cache_key = _build_tool_cache_key(session_uuid, tool_name)
        reused_source_key = ""
        cache_item = item

        if isinstance(item, dict):
            item_copy = dict(item)
            reused_source_key = str(item_copy.pop("reused_from_redis_key", "") or "").strip()
            cache_item = item_copy

        result_str = {"result": [cache_item]}
        cache_value = json.dumps(result_str, cls=JSONEncoder)

        if reused_source_key:
            source_payload = redis_client.get(reused_source_key)
            if source_payload:
                if isinstance(source_payload, bytes):
                    source_payload = source_payload.decode("utf-8", errors="ignore")
                if redis_client.set(cache_key, source_payload, ex=3600):
                    if reused_source_key != cache_key:
                        redis_client.delete(reused_source_key)
                    logger.info(
                        "[%s] 单条复用结果，已更新redis key: %s -> %s",
                        tool_name,
                        reused_source_key,
                        cache_key,
                    )
                else:
                    redis_client.set(cache_key, cache_value, ex=3600)
                    logger.info(
                        "[%s] 单条复用结果，写入新key失败后回退重写: %s -> %s",
                        tool_name,
                        reused_source_key,
                        cache_key,
                    )
            else:
                redis_client.set(cache_key, cache_value, ex=3600)
                logger.info(
                    "[%s] 单条复用结果，但旧key不存在，回退为写入新key: %s -> %s",
                    tool_name,
                    reused_source_key,
                    cache_key,
                )
        else:
            redis_client.set(cache_key, cache_value, ex=3600)
            row_count = 0
            question = ""
            if isinstance(cache_item, dict):
                question = str(cache_item.get("question", "")).strip()
                result_payload = cache_item.get("result")
                if isinstance(result_payload, list):
                    row_count = len(result_payload)
            logger.info(
                "[%s] SQL结果已写入Redis: session_uuid=%s redis_key=%s question=%s row_count=%s",
                tool_name,
                session_uuid,
                cache_key,
                question,
                row_count,
            )


def _cache_tool_result_sync(tool_name: str, session_uuid: str, tool_result: Any) -> None:
    redis_client = RedisHelper(db=get_db_for_name("history")).client()
    if not redis_client:
        return

    if tool_name == "generate_data_result" and isinstance(tool_result, list):
        _cache_generate_data_result_sync(redis_client, session_uuid, tool_name, tool_result)
        return

    cache_key = _build_tool_cache_key(session_uuid, tool_name)
    redis_client.set(
        cache_key,
        json.dumps(_normalize_tool_result_for_cache(tool_result), cls=JSONEncoder),
        ex=3600,
    )

# ======================
# 2. 升级 Tool（支持重试 + 反思）
# ======================
class Tool(ABC):
    """
    工具基类，所有具体工具都需要继承此类。
    
    属性:
        name: 工具名称
        description: 工具描述
        use_reflection: 是否使用反思功能
        reflection_prompt: 反思提示文本
        background: 工具使用背景说明
        invoke_condition: 工具调用条件说明
        args: 工具参数定义，键为参数名，值为参数描述
        max_usage_count: 工具最大使用次数限制，None 表示不限制
    """
    name: str
    description: str
    use_reflection: bool = False
    reflection_prompt: str = ""
    background: str = ""
    invoke_condition: str = ""
    args: Dict[str, str] = {}
    # 最大使用次数，默认为 None（不限制）
    max_usage_count: Optional[int] = None
    result_adapter = None
    track_usage = True

    @abstractmethod
    async def __call__(self, **kwargs) -> Any:
        """
        工具调用的抽象方法，子类必须实现
        
        Args:
            **kwargs: 工具执行所需的参数
            
        Returns:
            工具执行结果
        """
        return await self.execute(**kwargs)

    def validate_output(self, result: Any) -> bool:
        return True

    def to_dict(self):
        """
        返回工具的字典表示，便于序列化或供 LLM 理解。
        """
        return {
            "name": self.name,
            "description": self.description,
            "background": self.background
        }

    def execute(self, **kwargs) -> Any:
        raise NotImplementedError


    @property
    def full_description(self):
        """
        获取工具的完整描述信息，包含名称、描述、背景、调用条件、使用次数限制和参数详情
        
        Returns:
            str: 格式化的完整工具描述文本
        """
        full_description = f"action_name: {self.name}\ndescription: {self.description}\nbackground: {self.background}"
        full_description += f"\ninvoke_condition: {self.invoke_condition}" if self.invoke_condition else ""
        
        # 添加使用次数限制信息
        if self.max_usage_count is not None:
            full_description += f"\nmax_usage_count: {self.max_usage_count}"
        
        if self.args:
            args_desc = "\n".join(f"  - {k}: {v}" for k, v in self.args.items())
            full_description += f"\narguments:\n{args_desc}"
        return full_description
    
    @staticmethod
    def get_tool_usage_info(session_uuid: Optional[str] = None) -> Dict[str, int]:
        """
        获取工具使用次数信息
        
        Args:
            session_uuid: 会话ID，如果提供则返回该会话的工具使用次数，否则返回全局使用次数
            
        Returns:
            Dict[str, int]: 工具名称到使用次数的映射
        """
        if session_uuid and session_uuid in session_tool_usage:
            return session_tool_usage[session_uuid].copy()
        return tool_usage_count.copy()
    
    def get_current_usage_count(self, session_uuid: Optional[str] = None) -> int:
        """
        获取当前工具的使用次数
        
        Args:
            session_uuid: 会话ID，如果提供则返回该会话中工具的使用次数，否则返回全局使用次数
            
        Returns:
            int: 当前工具的使用次数
        """
        if session_uuid and session_uuid in session_tool_usage:
            return session_tool_usage[session_uuid].get(self.name, 0)
        return tool_usage_count.get(self.name, 0)

    def __str__(self):
        return f"<Tool '{self.name}': {self.description}>"

    def __repr__(self):
        return self.__str__()

    async def safe_call(self, task_description: str, **kwargs) -> str:
        """
        安全调用工具的方法，包含参数验证、异常处理、缓存管理和使用次数统计
        
        Args:
            task_description: 任务描述，用于日志记录
            **kwargs: 工具执行所需的参数，可包含 session_uuid、on_event 等
            
        Returns:
            工具执行结果或错误信息字符串
        """
        # 包装工具调用，加入参数验证
        logger.info("tool.safe_call tool=%s task_id=%s", self.name, kwargs.get("task_id"))
        from .result_adapter import AnalysisResultAdapter
        adapter = self.result_adapter or AnalysisResultAdapter()
        try:
            on_event = kwargs.get("on_event")
            session_uuid = kwargs.get("session_uuid")
            
            # 初始化会话级别的工具使用计数
            if self.track_usage and session_uuid and session_uuid not in session_tool_usage:
                session_tool_usage[session_uuid] = {}
            
            # 检查是否超过最大使用次数
            current_count = 0
            if self.track_usage and session_uuid:
                current_count = session_tool_usage[session_uuid].get(self.name, 0)
            elif self.track_usage:
                current_count = tool_usage_count.get(self.name, 0)
            
            if self.max_usage_count is not None and current_count >= self.max_usage_count:
                logger.warning(f"工具 {self.name} 已达到最大使用次数限制: {current_count}/{self.max_usage_count}")
                return f"工具调用重复: {self.name} 在之前的步骤中已成功调用并保存结果，请继续下一步的思考。"
            
            validator = get_validator_for_tool(self)
            if validator:
                validation_result = validator.validate_input(self, kwargs)
                if not validation_result["valid"]:
                    return f"参数验证失败: {validation_result['reason']}"
            
            # 仅向工具传递其 execute 签名中声明过的参数，避免公共上下文参数导致旧工具报错
            execute_signature = inspect.signature(self.execute)
            accepts_var_kwargs = any(
                parameter.kind == inspect.Parameter.VAR_KEYWORD
                for parameter in execute_signature.parameters.values()
            )
            if accepts_var_kwargs:
                call_kwargs = kwargs
            else:
                allowed_keys = {
                    name
                    for name, parameter in execute_signature.parameters.items()
                    if parameter.kind
                    in (
                        inspect.Parameter.POSITIONAL_OR_KEYWORD,
                        inspect.Parameter.KEYWORD_ONLY,
                    )
                }
                call_kwargs = {
                    key: value for key, value in kwargs.items() if key in allowed_keys
                }

            # 执行工具
            tool_result = await self(**call_kwargs)
            
            # 增加成功调用次数
            if self.track_usage and session_uuid:
                session_tool_usage[session_uuid][self.name] = current_count + 1
            elif self.track_usage:
                tool_usage_count[self.name] = tool_usage_count.get(self.name, 0) + 1
            
            if self.use_reflection:
                tool_result = await self.reflect(tool_result, kwargs.get("question"))
            
            return await adapter.process(self, tool_result, kwargs)
        except Exception as e:
            logger.error(f"工具调用失败: {self.name}, error: {str(e)}")
            return adapter.error(self, e)

