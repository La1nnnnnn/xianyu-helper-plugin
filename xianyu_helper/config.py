"""配置模型与加载。

配置文件为 JSON（默认项目根目录 config.json，可用环境变量 XIANYU_HELPER_CONFIG 指定）。
密钥优先取环境变量（llm.api_key_env，默认 DEEPSEEK_API_KEY），其次取 llm.api_key。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = BASE_DIR / "config.json"

# 与 super-butler app/ai_reply_engine.py 的 _REASONING_MARKERS 对齐：
# 回复里出现这些词会被它整条丢弃并回落，插件输出必须避开。
DEFAULT_AVOID_MARKERS = [
    "议价设置",
    "最大议价轮数",
    "最大优惠",
    "最低可接受价格",
    "安全边界",
    "系统提示",
    "我们需要理解",
    "我们需要根据",
    "让我们梳理",
    "以卖家身份",
    "我们是客服助手",
    "对话历史",
]


class ServerConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    host: str = "127.0.0.1"
    port: int = 8081
    # 非空时要求请求头 Authorization: Bearer <auth_token>；super-butler 的 ai api_key 填同一个值即可
    auth_token: str = ""


class LLMConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-chat"
    api_key: str = ""
    api_key_env: str = "DEEPSEEK_API_KEY"
    temperature: float = 0.9
    timeout_seconds: float = 10.0
    # 单次买家请求的总时限（秒）：包含 SDK 重试、非法 JSON 重试、自检失败改写与审核 Agent，
    # 必须小于 super-butler 的 30 秒客户端超时，保证超时前一定返回兜底话术
    request_budget_seconds: float = 22.0
    max_tokens: int = 600

    def resolve_api_key(self) -> str:
        return (self.api_key or os.environ.get(self.api_key_env, "")).strip()


class ConcessionConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # on = 开启让价；off = 关闭（默认，正常设置）；unknown = 状态不明（按缺依据处理）
    option: Literal["on", "off", "unknown"] = "off"
    # 让价幅度上限（元）；开启但未填 = 不让价
    amount: Optional[float] = None


class PriceItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = ""
    spec: str = ""
    price: Optional[float] = None
    includes: str = ""
    # 可选：该单项的议价底线；不填则用 shop.bargain_floor
    floor: Optional[float] = None


class DiscountTier(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = ""
    condition: str = ""
    benefit: str = ""


class ValueAssets(BaseModel):
    """价值说明素材 7 字段（与议价方案 v1.3 一致）。"""

    model_config = ConfigDict(extra="ignore")

    craft: str = ""
    time: str = ""
    process: str = ""
    material: str = ""
    revisions: str = ""
    cases: str = ""
    after_sale: str = ""


class RevisionRules(BaseModel):
    """需求更改（近似版）规则；默认关闭。"""

    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    included_revisions: int = 0
    extra_revision_fee: Optional[float] = None
    approximate_state: bool = True


class ShopConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = ""
    reply_style: Literal["温和", "简洁", "专业"] = "温和"
    max_chars: int = 120
    forbidden_words: list[str] = Field(default_factory=list)
    # 当前报价（元）；多商品店铺请用 price_list 的 name 匹配商品标题
    current_quote: Optional[float] = None
    bargain_floor: Optional[float] = None
    concession: ConcessionConfig = Field(default_factory=ConcessionConfig)
    price_list: list[PriceItem] = Field(default_factory=list)
    discount_tiers: list[DiscountTier] = Field(default_factory=list)
    value_assets: ValueAssets = Field(default_factory=ValueAssets)
    revision_rules: RevisionRules = Field(default_factory=RevisionRules)


class CapabilitiesConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    negotiation: bool = True
    requirement_analysis: bool = True
    requirement_change: bool = False
    general: bool = True


class ReviewAgentConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    timeout_seconds: float = 5.0


class FallbackConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    negotiation: str = "您好，价格这边我确认一下再回复您～"
    requirement_analysis: str = "您好，您的需求我先记下了，确认一下细节后回复您～"
    requirement_change: str = "您好，修改的事我确认一下再回复您～"
    general: str = "您好，稍等我确认一下再回复您～"


class CompatConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    max_chars: int = 300
    avoid_markers: list[str] = Field(default_factory=lambda: list(DEFAULT_AVOID_MARKERS))


class LoggingConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    db_path: str = "data/guard.db"
    # 默认只记决策元数据；开启后额外保存脱敏后的买家消息与回复文本
    store_text: bool = False


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    server: ServerConfig = Field(default_factory=ServerConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    shop: ShopConfig = Field(default_factory=ShopConfig)
    capabilities: CapabilitiesConfig = Field(default_factory=CapabilitiesConfig)
    review_agent: ReviewAgentConfig = Field(default_factory=ReviewAgentConfig)
    fallback: FallbackConfig = Field(default_factory=FallbackConfig)
    super_butler_compat: CompatConfig = Field(default_factory=CompatConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)


def config_path(path: str | os.PathLike | None = None) -> Path:
    if path:
        return Path(path)
    env = os.environ.get("XIANYU_HELPER_CONFIG", "").strip()
    return Path(env) if env else DEFAULT_CONFIG_PATH


def load_config(path: str | os.PathLike | None = None) -> AppConfig:
    p = config_path(path)
    if not p.exists():
        return AppConfig()
    data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"配置文件必须是 JSON 对象: {p}")
    return AppConfig.model_validate(data)


def resolve_db_path(cfg: AppConfig) -> Path:
    p = Path(cfg.logging.db_path)
    return p if p.is_absolute() else (BASE_DIR / p)
