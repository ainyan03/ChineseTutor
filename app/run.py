"""HTTP(8000) と HTTPS(8843) を同一プロセスで提供（モデルを二重ロードしない）。"""
import asyncio
from pathlib import Path

import uvicorn
import yaml

ROOT = Path(__file__).resolve().parent.parent


async def main():
    cfg = yaml.safe_load(open(ROOT / "config.yaml"))["server"]
    from app.main import app
    servers = [uvicorn.Server(uvicorn.Config(app, host=cfg["host"], port=cfg["http_port"], log_level="info"))]
    crt, key = ROOT / "certs/server.crt", ROOT / "certs/server.key"
    if crt.exists() and key.exists():
        servers.append(uvicorn.Server(uvicorn.Config(app, host=cfg["host"], port=cfg["https_port"], log_level="info",
                                                     ssl_certfile=str(crt), ssl_keyfile=str(key))))
    for s in servers[1:]:
        s.install_signal_handlers = lambda: None
        # 起動・終了処理（DB の初期化、モデルの先読み、LLM の休止監視）は 1 つ目のサーバーだけで走らせる。
        # 同じ app を 2 つのサーバーで serve すると、既定ではどちらも startup を実行して二重になる
        s.config.lifespan = "off"
    await asyncio.gather(*(s.serve() for s in servers))


if __name__ == "__main__":
    asyncio.run(main())
