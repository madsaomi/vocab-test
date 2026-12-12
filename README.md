# Stanford Vocabulary

Приложение школы для изучения английской лексики. Веб-сервис работает на Django и PostgreSQL. Vosk запускается отдельно для распознавания речи.

## Локальный запуск

Выполните из корня репозитория с запущенным Docker Desktop.

```sh
docker compose build web
docker compose up -d
```

Откройте [локальный сайт](http://127.0.0.1:8010). На новой локальной базе можно создать демонстрационные аккаунты и задания командой `docker compose run --rm web python manage.py load_seed --demo`. Подробности — в [руководстве по запуску](docs/setup/README.md).

## Где искать код

| Путь | Содержание |
|---|---|
| `config/` | Настройки, маршруты и точка входа ASGI |
| `apps/accounts/` | Вход, роли, сессии, модель аккаунта и история миграций Django |
| `apps/students/`, `apps/groups/` | Управление учениками, группами и календарём |
| `apps/teachers/`, `apps/managers/` | Кабинеты преподавателя и менеджера |
| `apps/dictionary/` | Словарь, проверка XLSX, импорт и экспорт |
| `apps/learning/`, `apps/reviews/` | Задания и повторения учеников, настройки повторения |
| `apps/pronunciation/`, `services/vosk/` | Проверка произношения и отдельный сервис Vosk |
| `apps/notifications/` | Обработка Telegram и сводки |
| `apps/api/`, `apps/core/` | API, общие функции, вызовы PostgreSQL и команды управления |
| `database/` | Миграции SQL, слой совместимости, права и тестовые данные |
| `static/`, `templates/` | Стили, скрипты, PWA и HTML |
| `tests/`, `tests/sql/` | Тесты Django и SQL |
| `deploy/` | Скрипты запуска и конфигурации Railway |

Имя `student_port` сохранено как внутренний идентификатор Django для существующих таблиц, прав и записей миграций. Python-код импортируется из `apps` и `config`. Старые миграции уже применены на существующих базах. Изменения схемы добавляйте новой миграцией.

## Проверка

Следующие команды запускают SQL и Django на отдельной временной базе. Отправка уведомлений Telegram отключена.

```sh
docker compose -f compose.yaml -f compose.test.yaml run --rm web
docker compose -f compose.yaml -f compose.test.yaml down
```

## Документация

- [Требования](docs/specifications/SPEC.md) и [спецификация v1.2](docs/specifications/Stanford_Vocabulary_Spec_v1.2.md)
- [Словарь v2 и план разработки](docs/specifications/Stanford_Dictionary_Spec_v2.0.md) и [шаблон Excel](apps/dictionary/Stanford_Dictionary_v2.0.xlsx)
- [Дизайн](docs/architecture/DESIGN.md) и [OpenAPI](docs/api/v1.json)
- [Настройка Railway и пути сборки](docs/deployment/STAGING.md)

В админке работают проверка, импорт и экспорт переводов RU, UZ и KAA. Учебные задания пока используют русские подсказки. Следующий этап — управление отдельными словами и историей версий.
