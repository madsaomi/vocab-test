# Stanford Vocabulary

Приложение написано на Django и находится в [django_port/](django_port/README.md): там описаны локальный запуск, тесты и деплой ([STAGING.md](django_port/STAGING.md)).

Остальные папки корня использует сборка Django:

| Папка | Зачем |
|---|---|
| `supabase/migrations/` | SQL-схема базы и бизнес-логика (функции, RLS) |
| `supabase/seed.sql` | синтетические тестовые данные (`load_seed`) |
| `tests/*.sql` | SQL-тесты (`run_legacy_sql_tests`) |
| `openapi/` | описание API v1 |
| `services/pronunciation-vosk/` | сервис распознавания речи на случай выбора Vosk |

Требования: [SPEC.md](SPEC.md).

## Продолжение работы над словарём

В [спецификации словаря v2](Stanford_Dictionary_Spec_v2.0.md) отмечены реализованные этапы и критерии приёмки. Миграции Django 0010 и 0011 добавляют хранение переводов RU, UZ и KAA и их публикацию. В админке доступны [шаблон Excel](django_port/student_port/Stanford_Dictionary_v2.0.xlsx), предпросмотр, импорт и экспорт. Учебные задания пока используют русский язык. Следующий этап — управление отдельными словами и историей версий.

Для проверки на новом компьютере запустите Docker и выполните из корня репозитория эти команды. Тестовая конфигурация создаёт отдельную временную PostgreSQL и отключает уведомления Telegram.

```sh
cd django_port
docker compose build web
docker compose -f compose.yaml -f compose.test.yaml run --rm web
docker compose -f compose.yaml -f compose.test.yaml down
```
