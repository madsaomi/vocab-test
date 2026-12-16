# Stanford Vocabulary

Приложение школы для изучения английской лексики. Веб-сервис работает на Django и PostgreSQL. Vosk запускается отдельно для распознавания речи.

## Локальный запуск

Выполните из корня репозитория с запущенным Docker Desktop.

```sh
docker compose build web
docker compose up -d
```

Откройте [локальный сайт](http://127.0.0.1:8010). На новой локальной базе можно создать демонстрационные аккаунты и задания командой `docker compose run --rm web python manage.py load_seed --demo`. Подробности — в [руководстве по запуску](docs/setup/README.md).

Для показа есть отдельный демо-стенд: 130 вымышленных учеников с узбекскими и каракалпакскими именами, своя база и порт [8020](http://127.0.0.1:8020). Запуск: `docker compose -p vocab-demo -f compose.yaml -f compose.demo.yaml up -d`.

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

В админке работают проверка, импорт и экспорт переводов RU, UZ и KAA. Язык подсказок в новых заданиях выбирается для каждой группы. Если в наборе не хватает перевода, всё задание выдаётся с русскими подсказками. Интервальное повторение пока только на русском. Следующий этап — управление отдельными словами и историей версий.

## Автоматические проверки

[GitHub Actions](.github/workflows/checks.yml) запускает три задания при push, pull request и ручном запуске. Доступ к репозиторию только на чтение. Ключи production для тестов не нужны. Django и SQL используют временный PostgreSQL, мониторинг проверяется в контейнере без сети, браузерные тесты работают в Chromium на тестовых формах.

Для локального запуска Django и SQL используйте команды выше. Из корня репозитория для остальных тестов выполните

```sh
docker build -t restore-tests -f services/backup-monitor/restore.Dockerfile services/backup-monitor
docker run --rm --network none -v "${PWD}/services/backup-monitor:/check:ro" restore-tests python -B -m unittest discover
npm install --ignore-scripts --no-save --no-package-lock playwright@1.66.0
npx playwright install chromium
node --test tests/browser/*.cjs
```

[Регламент резервного копирования и восстановления](services/backup-monitor/RESTORE.md)
