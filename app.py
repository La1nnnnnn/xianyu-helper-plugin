"""启动入口：python app.py

环境变量：
  XIANYU_HELPER_CONFIG   配置文件路径（默认项目根目录 config.json）
  DEEPSEEK_API_KEY       模型密钥（默认读取，可在 config.json 的 llm.api_key_env 改名）
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from loguru import logger  # noqa: E402

from xianyu_helper.config import load_config  # noqa: E402
from xianyu_helper.server import create_app  # noqa: E402


def main() -> None:
    cfg = load_config()
    app = create_app(cfg)
    llm_ready = bool(app.state.pipeline.llm.available())
    host = (cfg.server.host or "").strip().lower()
    if host not in ("127.0.0.1", "localhost", "::1") and not (cfg.server.auth_token or "").strip():
        logger.warning(
            "server.host={} 不是本机回环地址且未设置 server.auth_token：局域网内其他主机可无鉴权调用本服务，"
            "建议保持 127.0.0.1，或设置 server.auth_token 并同步给上游 Authorization",
            cfg.server.host,
        )
    logger.info(
        "xianyu助手插件 启动: http://{}:{}  model={}  key={}",
        cfg.server.host, cfg.server.port, cfg.llm.model,
        "已配置" if llm_ready else "未配置（全部走兜底话术）",
    )
    import uvicorn

    uvicorn.run(app, host=cfg.server.host, port=cfg.server.port, log_level="info")


if __name__ == "__main__":
    main()
