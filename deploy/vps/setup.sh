#!/usr/bin/env bash
# Установка Усадьба·CRM на любой VPS с Ubuntu/Debian (reg.ru, Timeweb, Aeza, ...).
# Запуск на сервере из корня проекта:  bash deploy/vps/setup.sh
# Идемпотентно: повторный запуск просто переприменяет настройки.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PORT="${CRM_PORT:-8080}"
USER_NAME="$(whoami)"

# Если зашли под root — sudo не нужен (на минимальных образах его может не быть)
if [ "$(id -u)" -eq 0 ]; then SUDO=""; else SUDO="sudo"; fi

echo "==> Проект: $ROOT, порт: $PORT, пользователь: $USER_NAME"

# 1. Python (в образах Ubuntu/Debian обычно предустановлен)
if ! command -v python3 >/dev/null; then
  $SUDO apt-get update && $SUDO apt-get install -y python3
fi
python3 --version

# 2. systemd-юнит
$SUDO tee /etc/systemd/system/crm.service >/dev/null <<EOF
[Unit]
Description=Usadba CRM (server.py)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$USER_NAME
WorkingDirectory=$ROOT
Environment=CRM_PORT=$PORT
Environment=CRM_DB=$ROOT/crm.sqlite3
ExecStart=$(command -v python3) $ROOT/server.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

$SUDO systemctl daemon-reload
$SUDO systemctl enable --now crm
sleep 2
systemctl --no-pager status crm | head -5 || true

# 3. Локальный файрвол. На Ubuntu/Debian по умолчанию всё разрешено — правило
#    не повредит; на образах с REJECT в конце INPUT (напр., Oracle) — необходимо.
if $SUDO iptables -C INPUT -p tcp --dport "$PORT" -j ACCEPT 2>/dev/null; then
  echo "==> iptables: порт $PORT уже открыт"
else
  $SUDO iptables -I INPUT 1 -m state --state NEW -p tcp --dport "$PORT" -j ACCEPT
  echo "==> iptables: порт $PORT открыт"
fi
if command -v netfilter-persistent >/dev/null; then
  $SUDO netfilter-persistent save
elif [ -d /etc/iptables ]; then
  $SUDO iptables-save | $SUDO tee /etc/iptables/rules.v4 >/dev/null
fi

# 4. Проверка
if curl -fsS "http://127.0.0.1:$PORT/healthz"; then
  echo
  echo "==> CRM работает."
else
  echo "!! Сервер не ответил на /healthz — смотрите: journalctl -u crm -n 50"
  exit 1
fi

echo
echo "==> CRM доступна снаружи: http://<IP-сервера>:$PORT"
echo "==> Если у провайдера есть панель файрвола (у reg.ru по умолчанию выключен) — откройте там TCP $PORT."
echo "==> Демо-вход: admin / admin123 — смените пароли в админке сразу после первого входа."
