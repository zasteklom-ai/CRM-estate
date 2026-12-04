# Деплой Усадьба·CRM на VPS (reg.ru, Timeweb, Aeza и т.п.)

`server.py` работает без изменений, SQLite лежит на постоянном диске.
Минимальная конфигурация: 1 vCPU / 1 ГБ RAM / 10 ГБ диска, Ubuntu 22.04/24.04
или Debian 12. Нужен SSH-доступ с правами root (или sudo).

## 1. Залить проект на сервер (из Git Bash на ПК)

```bash
cd /c/CRM-estate-main
tar czf crm-deploy.tgz server.py integrations web deploy
scp crm-deploy.tgz root@<IP-сервера>:~/
```

Если вход не под root — замените `root@` на своего пользователя.

## 2. Установка на сервере

```bash
ssh root@<IP-сервера>
mkdir -p crm && tar xzf crm-deploy.tgz -C crm && cd crm
bash deploy/vps/setup.sh
```

Скрипт ставит systemd-юнит `crm.service` (автозапуск, авторестарт при падении),
при необходимости открывает порт в локальном iptables и проверяет `/healthz`.

CRM: `http://<IP-сервера>:8080`, вход `admin / admin123` —
**сразу смените пароли демо-пользователей в админке**.

При первом старте база засеется демо-данными автоматически. Чтобы перенести
свою локальную базу, залейте `crm.sqlite3` в `~/crm/` **до** запуска setup.sh.

### Если порт снаружи не открывается

У большинства VPS-провайдеров файрвол выключен по умолчанию. Если включён
(панель reg.ru: «Файрвол» в управлении сервером) — разрешите входящий TCP 8080.

## 3. HTTPS (рекомендуется, бесплатно)

Без HTTPS пароли и сессии передаются открытым текстом. Нужен домен:
свой (A-запись на IP сервера) или бесплатный поддомен https://www.duckdns.org
(вход через Google/GitHub → создать поддомен → вписать IP).

```bash
bash deploy/vps/setup-https.sh ваш-поддомен.duckdns.org
# после проверки https://... порт 8080 снаружи можно закрыть
```

## 4. Обновление приложения

```bash
# на ПК:
tar czf crm-deploy.tgz server.py integrations web deploy
scp crm-deploy.tgz root@<IP>:~/
# на сервере:
cd ~/crm && tar xzf ~/crm-deploy.tgz && systemctl restart crm
```

## 5. Бэкапы базы (cron на сервере)

```bash
mkdir -p ~/backups
(crontab -l 2>/dev/null; echo '17 3 * * * cp ~/crm/crm.sqlite3 ~/backups/crm-$(date +\%F).sqlite3') | crontab -
```

## Эксплуатация

- Логи: `journalctl -u crm -f`
- Рестарт: `systemctl restart crm`
- Статус: `systemctl status crm`
