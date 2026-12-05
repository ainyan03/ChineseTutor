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
        # 起動・終了処理（シード投入、モデルの先読み、LLM の休止監視）は 1 つ目のサーバーだけで走らせる。
        # 同じ app を 2 つのサーバーで serve すると、既定ではどちらも startup を実行して二重になる
        servers.append(uvicorn.Server(uvicorn.Config(app, host=cfg["host"], port=cfg["https_port"], log_level="info",
                                                     ssl_certfile=str(crt), ssl_keyfile=str(key), lifespan="off")))
    for s in servers[1:]:
        s.install_signal_handlers = lambda: None
    first = asyncio.create_task(servers[0].serve())
    # 2 つ目以降は 1 つ目の startup が終わってから受け付ける（lifespan="off" なので自分では待たない）
    while not servers[0].started and not first.done():
        await asyncio.sleep(0.05)
    if not servers[0].started:  # 1 つ目が起動に失敗した（startup の失敗等）。2 つ目は起動しない
        await first
        return
    await asyncio.gather(first, *(s.serve() for s in servers[1:]))


if __name__ == "__main__":
    asyncio.run(main())
