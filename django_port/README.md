# Django-пилот: кабинет ученика (этап 1)

Отдельная копия на собственном PostgreSQL: вход, задание дня, письменный ответ.
Next.js и сервисы Supabase для работы не нужны; локальный Supabase нужен только
как источник при импорте (читается в транзакции read only).

## Запуск

```sh
cd django_port
docker compose up -d            # PostgreSQL + миграции + uvicorn (ASGI) на http://127.0.0.1:8010
```

Образ `vocab-django-pilot-web` собирается один раз (`docker compose build`, нужна сеть);
после этого запуск работает без сети.

## Данные

```sh
docker compose run --rm web python manage.py import_legacy_snapshot --dry-run   # что будет добавлено
docker compose run --rm web python manage.py import_legacy_snapshot             # добавить недостающее
docker compose run --rm web python manage.py seed_pilot_today --username <логин> [--words 10]
```

- Источник задаётся `LEGACY_READ_DSN` (по умолчанию локальный Supabase на порту 54322).
- Повторный импорт только добавляет отсутствующие записи; ответы, `completed_at` и пароли
  в пилоте не перезаписываются. Вывод — только количества.
- `seed_pilot_today` создаёт в пилотной базе тестовое задание «Тестовый набор (pilot)» на
  сегодня (Asia/Tashkent), если в копии нет настоящего.

## Проверка

```sh
docker compose run --rm web python manage.py test student_port      # приёмочные тесты на PostgreSQL
docker compose run --rm web python manage.py makemigrations --check  # модели совпадают с миграциями
```
