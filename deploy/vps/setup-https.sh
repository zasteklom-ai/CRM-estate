#!/usr/bin/env bash
# HTTPS для Усадьба·CRM через Caddy (автоматический Let's Encrypt).
# Перед запуском: направьте домен (или бесплатный поддомен duckdns.org)
# на публичный IP сервера — A-запись на ваш IP.
# Запуск:  bash deploy/vps/setup-https.sh usadba-crm.duckdns.org
set -euo pipefail

DOMAIN="${1:?Укажите домен, например: bash deploy/vps/setup-https.sh usadba-crm.duckdns.org}"
PORT="${CRM_PORT:-8080}"

if [ "$(id -u)" -eq 0 ]; then SUDO=""; else SUDO="sudo"; fi

# 1. Caddy из официального репозитория
if ! command -v caddy >/dev/null; then
  $SUDO apt-get update
  $SUDO apt-get install -y debian-keyring debian-archive-keyring apt-transport-https curl
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \
    | $SUDO gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' \
    | $SUDO tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
  $SUDO apt-get update && $SUDO apt-get install -y caddy
fi

# 2. Конфиг: прокси на локальный порт приложения
$SUDO tee /etc/caddy/Caddyfile >/dev/null <<EOF
$DOMAIN {
    reverse_proxy 127.0.0.1:$PORT
}
EOF
$SUDO systemctl enable caddy
$SUDO systemctl restart caddy

# 3. Открыть 80/443 в локальном файрволе (80 нужен для выпуска сертификата)
for p in 80 443; do
  $SUDO iptables -C INPUT -p tcp --dport "$p" -j ACCEPT 2>/dev/null \
    || $SUDO iptables -I INPUT 1 -m state --state NEW -p tcp --dport "$p" -j ACCEPT
done
if command -v netfilter-persistent >/dev/null; then
  $SUDO netfilter-persistent save
elif [ -d /etc/iptables ]; then
  $SUDO iptables-save | $SUDO tee /etc/iptables/rules.v4 >/dev/null
fi

echo
echo "==> Готово: https://$DOMAIN"
echo "==> У провайдера в панели файрвола откройте TCP 80 и 443 (если файрвол включён),"
echo "==> а правило для $PORT после проверки HTTPS можно убрать — наружу будет смотреть только Caddy."
