#!/bin/bash
# LLM → API の順に起動（バックグラウンド、ログは logs/）
cd "$(dirname "$0")/.."
mkdir -p logs
[ -f config.yaml ] || cp config.example.yaml config.yaml
if ! curl -s -m 2 http://127.0.0.1:8081/health | grep -q ok; then
  nohup scripts/start_llm.sh > logs/llm.log 2>&1 & echo $! > logs/llm.pid
  for i in $(seq 1 60); do curl -s -m 2 http://127.0.0.1:8081/health | grep -q ok && break; sleep 2; done
fi
if ! curl -s -m 2 http://127.0.0.1:8000/api/health > /dev/null; then
  nohup scripts/start_server.sh > logs/server.log 2>&1 & echo $! > logs/server.pid
fi
sleep 3
IP=$(ipconfig getifaddr en0)
echo "iPhone: https://${IP}:8843/  (録音可・要CA信頼)  /  http://${IP}:8000/ (閲覧・ドリルのみ)"
