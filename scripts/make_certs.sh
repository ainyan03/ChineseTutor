#!/bin/bash
# LAN 用の自己署名ローカル CA とサーバー証明書を作る（iPhone Safari のマイク許可に HTTPS が必要なため）
# usage: scripts/make_certs.sh [IP]
set -e
mkdir -p "$(dirname "$0")/../certs"  # certs/ は .gitignore 対象で、clone 直後には無い
cd "$(dirname "$0")/../certs"
IP=${1:-$(ipconfig getifaddr en0)}
# Tailscale IP があれば SAN に追加（テイルネット経由の iPhone アクセス用）
TS_IP=$(tailscale ip -4 2>/dev/null | head -1)
EXTRA=""; [ -n "$TS_IP" ] && [ "$TS_IP" != "$IP" ] && EXTRA=",IP:${TS_IP}"
if [ ! -f ca.key ]; then
  openssl req -x509 -new -nodes -newkey rsa:2048 -keyout ca.key -out ca.crt -days 825 \
    -subj "/CN=ChineseTutor Local CA" -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign"
fi
cat > server.ext <<EOT
basicConstraints=CA:FALSE
keyUsage=digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=IP:${IP}${EXTRA},IP:127.0.0.1,DNS:localhost,DNS:$(scutil --get LocalHostName).local
EOT
openssl req -new -nodes -newkey rsa:2048 -keyout server.key -out server.csr -subj "/CN=${IP}"
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial -out server.crt -days 397 -sha256 -extfile server.ext
chmod 600 ca.key server.key
echo "cert for ${IP}${TS_IP:+ + ${TS_IP}}"
