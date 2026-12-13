# Еженедельное восстановление

Railway production, сервис restore-check. Расписание `0 23 * * 6` UTC соответствует воскресенью 04:00 в Ташкенте. Политика перезапуска NEVER. Без публичного домена, постоянного тома и DATABASE_URL.

Для сборки используйте отдельный каталог с monitor.py, heartbeat.py, restore.py и restore.Dockerfile под именем Dockerfile. Загружайте его командой `railway up <каталог> --path-as-root -s restore-check -e production`. Расписание задаётся в Railway. Dockerfile и railway.json ежедневного монитора к этой задаче не относятся.

Переменные B2_ID и B2_KEY ссылаются на backup-monitor, BACKUP_PASSPHRASE на backup, TELEGRAM_BOT_TOKEN на web. Ключ B2 имеет доступ только на чтение одного бакета. PostgreSQL запускается на локальном сокете. Временные данные удаляются после проверки.

При ручном запуске `railway cron run -s restore-check -e production -y` нужна свежая копия после последних 22:00 UTC. Успех подтверждают строки B2 checksum OK, Restore and pg_amcheck OK и Temporary database removed. При ошибке процесса уведомление уходит только владельцу через monitor.notify. Если Railway не запустит сам контейнер или Telegram недоступен, этот сервис не сможет доставить предупреждение.

## Контроль пропуска

С 20 декабря 2026 г. restore-check перед восстановлением в первые 30 минут после воскресных 04:00 пишет время старта в B2 под именем vocab-restore-start/<время UTC>.txt. START_ID и START_KEY ссылаются на ключ загрузки backup. Этот ключ ограничен префиксом vocab-, поэтому имеет доступ на запись и к архивам. Для более строгой изоляции можно заменить его отдельным ключом только для vocab-restore-start/. При ошибке записи восстановление продолжается.

Отдельный сервис restore-watch запускается по расписанию 30 23 * * 6 UTC (воскресенье 04:30 по Ташкенту), политика перезапуска NEVER. Загружайте только watch.Dockerfile под именем Dockerfile, heartbeat.py и monitor.py. Нужны B2_ID, B2_KEY от backup-monitor и TELEGRAM_BOT_TOKEN от web. Доступа к паролю расшифровки или к PostgreSQL нет. Отсутствие своевременной отметки и недоступность B2 вызывают разные личные уведомления. Ручной запуск в том же окне тоже считается стартом. При недоступности всего Railway либо Telegram доставка не гарантирована.
