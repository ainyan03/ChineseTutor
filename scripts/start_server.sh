#!/bin/bash
# ChineseTutor API + PWA を起動（自宅 LAN 内のみ。外部公開設定はしない）
# smoke-test: curl -s http://127.0.0.1:8000/api/health
cd "$(dirname "$0")/.."
exec .venv/bin/python -m app.run
