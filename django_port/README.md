# Stanford Vocabulary на Django

Перенос с Next.js и Supabase. План и решения — в [PLAN.md](PLAN.md), правила дизайна — в
[DESIGN.md](DESIGN.md).

Схема и функции `public.*` из `../supabase/migrations` применяются без изменений к отдельному
PostgreSQL поверх слоя совместимости `compat/`. Django отвечает за вход, страницы и вызов этих
функций. Next.js и сервисы Supabase для работы не нужны.

## Запуск

```sh
cd django_port
docker compose up -d                                              # PostgreSQL, миграции, uvicorn (ASGI) на http://127.0.0.1:8010
docker compose run --rm web python manage.py load_seed --demo     # тестовые аккаунты, демо-слова, задания на сегодня
```

Образ `vocab-django-pilot-web` собирается один раз командой `docker compose build`, для этого
нужна сеть. Потом запуск работает без сети.

- Тестовые аккаунты и пароль те же, что в `supabase/seed.sql` для локального Next.js.
- Реальных данных в Supabase нет, поэтому данные не переносятся.
- `--demo` загружает словарь Beginner (дни 1–6, по 10 слов) из `fixtures/demo_vocabulary.sql`
  и выдаёт задания до сегодняшнего дня. В Supabase задания выдавал `pg_cron`; на этапе 6 его
  заменит команда по расписанию.

## Проверка

```sh
docker compose run --rm web python manage.py run_legacy_sql_tests    # все tests/*.sql на отдельной базе
docker compose run --rm web python manage.py test student_port       # Django-тесты на PostgreSQL
docker compose run --rm web python manage.py makemigrations --check  # модели совпадают с миграциями
docker compose up -d --build web                                     # код копируется в образ: после правок пересобрать
```

## Произношение

Локально (`DJANGO_DEBUG=1`) работает mock-провайдер. Для Vosk: `PRONUNCIATION_PROVIDER=vosk`,
`VOSK_SERVICE_URL`, `VOSK_SERVICE_TOKEN` (32+ символа) — сервис в `../services/pronunciation-vosk`.
Ключ подписи `PRONUNCIATION_SIGNING_SECRET` (32+ символа, случайный) при старте копируется в
`private.app_secrets` командой `sync_app_secrets`; без DEBUG тестовые ключ и mock не запустятся.

## API v1 и Telegram

API v1 — пути из `../openapi/v1.json` (документ: `/api/v1/openapi.json`), вход — сессия сайта.
Telegram: вебхук `/api/telegram/webhook`, сводка — `python manage.py send_telegram_digest` по cron в
10:00 Asia/Tashkent (или GET `/api/internal/telegram-digest` с `Authorization: Bearer $CRON_SECRET`).
Ничего не отправляется, пока `TELEGRAM_NOTIFICATIONS_ENABLED` не равно `true`.

## Чистая база

```sh
docker compose down -v && docker compose up -d && docker compose run --rm web python manage.py load_seed --demo
```
