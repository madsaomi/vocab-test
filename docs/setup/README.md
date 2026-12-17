# Локальная разработка

Команды выполняются из корня репозитория. См. [правила дизайна](../architecture/DESIGN.md).

Схема и функции `public.*` из `database/migrations` применяются без изменений к отдельному
PostgreSQL поверх слоя совместимости `database/compat/`. Django отвечает за вход, страницы и вызов этих
функций. Next.js и сервисы Supabase для работы не нужны.

## Запуск

```sh
docker compose build web
docker compose up -d                                              # PostgreSQL, миграции, uvicorn (ASGI) на http://127.0.0.1:8010
docker compose run --rm web python manage.py load_seed --demo     # тестовые аккаунты, демо-слова, задания на сегодня
```

Образ `vocab-django-pilot-web` собирается один раз командой `docker compose build`, для этого
нужна сеть. Потом запуск работает без сети.

- Тестовые аккаунты и пароль те же, что в `database/seeds/seed.sql`.

### Доступ для учеников и сотрудников

В форме входа ученик может указать короткий логин, сотрудник входит по email. У ранее созданных
учеников сохраняется вход по старому email и паролю. Миграция `0008` выдаёт действующим
учётным записям учеников уникальные короткие логины без смены пароля.

Из контейнера `web` администратор БД создаёт нового ученика командой
`DATABASE_URL="$OWNER_DATABASE_URL" python manage.py create_student student-042 "Имя ученика"`.
Команда просит пароль дважды, без отображения. Допустимый логин начинается с латинской буквы,
содержит 4–24 символа и может включать цифры и дефис. После создания ученика добавьте его в группу.
- Реальных данных в Supabase нет, поэтому данные не переносятся.
- `--demo` загружает словарь Beginner (дни 1–6, по 10 слов) из `database/seeds/demo_vocabulary.sql`
  и выдаёт задания до сегодняшнего дня. В Supabase задания выдавал `pg_cron`; на этапе 6 его
  заменит команда по расписанию.

## Управление учениками

Администратор открывает «Ученики» (`/admin/students/`). Для одного ученика
достаточно имени. Логин можно указать вручную или оставить пустым для генерации.
Для массовой загрузки скачайте шаблон в разделе «Загрузить из Excel».
На одном листе должно быть не более 50 учеников, файл до 1 МБ.
Если логин занят или строка некорректна, исправьте файл и повторите загрузку целиком.

Сохраните пароли сразу после создания и передайте каждому ученику только его данные.
С сайта можно получить новый пароль взамен утраченного. Сброс и закрытие доступа
завершают активные сеансы. В разделе «Группы» добавьте учеников в нужную группу.
Аккаунты сотрудников и пользователей с несколькими ролями здесь не отображаются.

## Проверка

Полный прогон SQL и Django из корня репозитория в отдельном проекте Compose.
Тестовая база хранится в памяти до остановки контейнера. Telegram отключён.
Используйте этот вариант, если открыты несколько копий репозитория.

```sh
docker compose -f compose.yaml -f compose.test.yaml run --rm web
docker compose -f compose.yaml -f compose.test.yaml down
```

Отдельные команды для локального окружения

```sh
docker compose run --rm web python manage.py run_legacy_sql_tests    # все tests/sql/*.sql на отдельной базе
docker compose -f compose.yaml -f compose.test.yaml run --rm web python manage.py test tests       # Django-тесты на PostgreSQL
docker compose run --rm web python manage.py makemigrations --check  # модели совпадают с миграциями
docker compose up -d --build web                                     # код копируется в образ: после правок пересобрать
```

## Произношение

Локально (`DJANGO_DEBUG=1`) работает mock-провайдер. Для Vosk: `PRONUNCIATION_PROVIDER=vosk`,
`VOSK_SERVICE_URL`, `VOSK_SERVICE_TOKEN` (32+ символа) — сервис в `services/vosk`.
Ключ подписи `PRONUNCIATION_SIGNING_SECRET` (32+ символа, случайный) при старте копируется в
`private.app_secrets` командой `sync_app_secrets`; без DEBUG тестовые ключ и mock не запустятся.

## API v1 и Telegram

API v1 — пути из `docs/api/v1.json` (документ: `/api/v1/openapi.json`), вход — сессия сайта.
Telegram: вебхук `/api/telegram/webhook`, сводка — `python manage.py send_telegram_digest` по cron в
10:00 Asia/Tashkent (или GET `/api/internal/telegram-digest` с `Authorization: Bearer $CRON_SECRET`).
Ничего не отправляется, пока `TELEGRAM_NOTIFICATIONS_ENABLED` не равно `true`.

## Сброс локальной базы

Следующая команда удалит локальный том с данными. Используйте её только для одноразовой базы.

```sh
docker compose down -v && docker compose up -d && docker compose run --rm web python manage.py load_seed --demo
```
