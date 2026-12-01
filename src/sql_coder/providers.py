"""Providers the model service can be pointed at.

One table serves three callers: the settings page (so choosing a provider fills in what the user
would otherwise have to copy from documentation), the CLI/env bootstrap, and the client itself,
which falls back to the preset base URL when a config names only a provider and a model.

Only providers the runtime already knows how to talk to are listed: every entry is an
OpenAI-compatible Chat Completions endpoint, and `generic` exists for everything else — a private
gateway, vLLM, Ollama, one-api — where the base URL is the only thing that identifies it.
"""

PROVIDER_PRESETS = {
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "models": ["deepseek-chat", "deepseek-reasoner"],
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-4o", "gpt-4o-mini", "o3-mini"],
    },
    "qwen": {
        "label": "通义千问",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": ["qwen-max", "qwen-plus", "qwen-turbo"],
    },
    "kimi": {
        "label": "Kimi",
        "base_url": "https://api.moonshot.cn/v1",
        "models": ["kimi-k2-0905-preview", "moonshot-v1-8k"],
    },
    "glm": {
        "label": "智谱 GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "models": ["glm-4-plus", "glm-4-air"],
    },
    "doubao": {
        "label": "豆包",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "models": ["doubao-pro-32k"],
    },
    "minimax": {
        "label": "MiniMax",
        "base_url": "https://api.minimax.chat/v1",
        "models": ["abab6.5s-chat"],
    },
    "hunyuan": {
        "label": "腾讯混元",
        "base_url": "https://api.hunyuan.cloud.tencent.com/v1",
        "models": ["hunyuan-turbo"],
    },
    "xiaomi": {
        "label": "小米 MiMo",
        "base_url": "https://api.xiaomi.com/v1",
        "models": ["mimo"],
    },
    "generic": {
        "label": "自定义（OpenAI 兼容）",
        "base_url": "",
        "models": [],
    },
}

# Aliases people type in YAML or env, mapped onto the canonical ids above.
ALIASES = {
    "moonshot": "kimi", "ark": "doubao", "dashscope": "qwen", "zhipu": "glm",
    "tencent": "hunyuan", "mimo": "xiaomi",
    "openai_compatible": "generic", "custom": "generic", "compatible": "generic",
    "ollama": "generic", "vllm": "generic", "oneapi": "generic", "one-api": "generic",
}


def canonical_provider(value):
    """Canonical provider id, or None when the name is unknown."""
    name = str(value or "").strip().lower()
    if not name:
        return None
    name = ALIASES.get(name, name)
    return name if name in PROVIDER_PRESETS else None


def preset_for(provider):
    return PROVIDER_PRESETS.get(canonical_provider(provider) or "generic", PROVIDER_PRESETS["generic"])


def resolve_base_url(provider, base_url):
    """Explicit URL wins; otherwise the preset supplies it. `generic` has no fallback."""
    explicit = str(base_url or "").strip().rstrip("/")
    if explicit:
        return explicit
    return str(preset_for(provider).get("base_url") or "").rstrip("/")


def infer_provider(base_url, model=""):
    """Name the provider behind an existing config that predates the `provider` field."""
    url = str(base_url or "").strip().rstrip("/").lower()
    for name, preset in PROVIDER_PRESETS.items():
        preset_url = str(preset.get("base_url") or "").rstrip("/").lower()
        if preset_url and url.startswith(preset_url):
            return name
    identity = f"{url} {str(model or '').lower()}"
    for name in ("deepseek", "openai", "qwen", "kimi", "glm", "doubao", "minimax", "hunyuan", "xiaomi"):
        if name in identity:
            return name
    return "generic"


def provider_options():
    """The list the settings page renders; keeps the preset table as the single source."""
    return [{"id": name, "label": preset["label"], "base_url": preset["base_url"],
             "models": list(preset["models"])}
            for name, preset in PROVIDER_PRESETS.items()]
