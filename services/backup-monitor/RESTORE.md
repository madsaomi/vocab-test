# Еженедельное восстановление

Railway production, сервис restore-check. Расписание `0 23 * * 6` UTC соответствует воскресенью 04:00 в Ташкенте. Политика перезапуска NEVER. Без публичного домена, постоянного тома и DATABASE_URL.

Для сборки используйте отдельный каталог с monitor.py, restore.py и restore.Dockerfile под именем Dockerfile. Загружайте его командой `railway up <каталог> --path-as-root -s restore-check -e production`. Расписание задаётся в Railway. Dockerfile и railway.json ежедневного монитора к этой задаче не относятся.

Переменные B2_ID и B2_KEY ссылаются на backup-monitor, BACKUP_PASSPHRASE на backup, TELEGRAM_BOT_TOKEN на web. Ключ B2 имеет доступ только на чтение одного бакета. PostgreSQL запускается на локальном сокете. Временные данные удаляются после проверки.

При ручном запуске `railway cron run -s restore-check -e production -y` нужна свежая копия после последних 22:00 UTC. Успех подтверждают строки B2 checksum OK, Restore and pg_amcheck OK и Temporary database removed. При ошибке процесса уведомление уходит только владельцу через monitor.notify. Если Railway не запустит сам контейнер или Telegram недоступен, этот сервис не сможет доставить предупреждение.
