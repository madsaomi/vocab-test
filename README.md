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
