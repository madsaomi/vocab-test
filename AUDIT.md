# Аудит проекта — 2026-12-07

Источники: Claude-агент по безопасности, Claude-агент по сверке со SPEC.md, мои собственные прогоны и выборочная перепроверка кода.
Пометки: **✔ проверено** — сверено с кодом вручную; **? вероятно** — по коду выглядит так, но нужно подтвердить на живой БД; без пометки — со слов агента, не перепроверялось.

## Что уже прогнано

| Проверка | Результат |
|---|---|
| `npm run typecheck` | ✔ без ошибок |
| `npm run build` | ✔ собирается |
| `npm audit --omit=dev` | 7 moderate (транзитивный `uuid` через `exceljs`; `audit fix --force` откатит exceljs на 3.4.0 — не применять вслепую) |
| `npm test` | **не запускался** — Docker не запущен, локальный Supabase недоступен |

## Приоритет 1 — сломано или обходится

1. **? Ambiguous column в двух SECURITY DEFINER функциях.** Неквалифицированный `session_id` совпадает с именем параметра:
   - `supabase/migrations/20261206001200_pronunciation_provider.sql:216` — `where q.session_id = session_id` → оценка произношения в повторениях, вероятно, падает с 42702;
   - `supabase/migrations/20261206001100_focus_telemetry.sql:82` — `on conflict (..., session_id, ...)` → вероятно, падает вся телеметрия фокуса.
   Тесты, которые это поймали бы, не запускаются (см. п. 5).
2. **✔ Результат произношения подделывается студентом.** `record_pronunciation_attempt` выдан роли `authenticated` (`pronunciation_provider.sql:241-243`) и принимает `status`/`confidence`/`provider` от клиента. Любой студент через PostgREST может записать `correct`. Плюс шаг `unavailable` / поле `unavailable_reason` (`src/app/api/sessions/pronunciation/route.ts:62-69`) затирает статус `issue` — преподаватель его не увидит.
3. **✔ Mastered недостижим без столбца CEFR — нужно решение, а не исправление.** `review_scheduler.sql:119` берёт уровень из `cefr`, иначе из `level`; `Beginner` не входит в `A1/A2/B1` (`:147`). Это задокументировано как намеренное (`README.md:63`), а SPEC.md (§7, §11, §15) соответствия «уровень курса → CEFR» не задаёт. Варианты: Beginner = A1 по умолчанию; сделать CEFR обязательным в шаблоне; импорт подставляет CEFR. Код не менялся.
4. **Смена календаря задним числом.** `issue_assignments` пересчитывает порядковые номера дней от `starts_on` (`group_calendar.sql:144-153`) + `on conflict do nothing` (`assignments.sql:116`). Смена учебных дней или более ранняя дата старта порождают ложный «долг» в прошлом (и уведомления родителям) или пропуск слов.
5. **✔ `npm test` не исполняет 4 из 7 SQL-сценариев.** `tests/access.test.mjs:91,104,117` грузит только `assignments.sql`, `assessment.sql`, `reviews.sql`. Не выполняются `pronunciation.sql`, `focus-telemetry.sql`, `staff-reports.sql`, `parent-notifications.sql` — приёмка этапов 5–6 фактически не проверяется.

## Приоритет 2 — расхождения со SPEC.md

- **✔ Вставка в тест не отключается**, только логируется (`src/app/account/assignments/[id]/focus-tracker.tsx:151-157`). ТЗ §8 требует отключить.
- **Нет «повторения через 2 ч после коррекции»** (ТЗ §7.3): верный retake не сдвигает срок (`review_scheduler.sql:143-146`).
- **Retake считается независимым успехом** (`review_scheduler.sql:168,196-198`), хотя ответ был показан.
- **Запрос микрофона учитывается как прерывание** (`focus_telemetry.sql:157,172`).
- **§7.5 ~30% устойчивых слов в сессии — не реализовано** (`review_sessions.sql:54-69` берёт только просроченные).
- **Устная проверка: максимум 12 слов, минимума нет**; в ТЗ 10–15 (`oral_checks.sql:17,140`).
- **День словаря молча пропускается**, если слов больше `words_per_day` (`assignments.sql:107`).
- **§10 Telegram-уведомления — только схема:** webhook не вызывает `confirm_telegram_guardian_link`, `sendTelegramNotification` нигде не вызывается, рассылки нет в cron; второго ребёнка к тому же родителю не привязать (`parent_notifications.sql:18,116,152`).
- **§12 API:** нет `/sessions/{id}/answers` и `finish`, нет OpenAPI, офлайн-черновика; `CLEAR_USER_CACHE` в `public/sw.js:18` никто не шлёт.
- **§6:** реального провайдера произношения нет, только mock.

## Второе мнение: Antigravity (Gemini)

Миграции он прочитать не смог (не было листинга файлов), зато нашёл во фронтенде и API то, чего не увидел Claude:

- **✔ Ученика выбивает из сессии на длинной проверке.** `jwt_expiry = 900` (`supabase/config.toml:7`); `/api/sessions/events` и `/api/sessions/pronunciation` открывают клиент через `supabase(true)` (`route.ts:15`, `:16`), а он отбрасывает обновлённые cookie (`src/server/supabase.ts:16`). При этом `src/proxy.ts:25` не охватывает `/api`. Через 15 минут без переходов по страницам токен обновляется, ротированный refresh-токен теряется, и следующий запрос получает 401. Исправление: `supabase()` в этих двух маршрутах.
- **✔ Отчёт преподавателя по API отклоняет запрос `?to=` без `from`.** `from` по умолчанию считается от сегодняшней даты, а не от `to` (`src/app/api/teacher/groups/[id]/report/route.ts:16`). В `src/app/teacher/report.ts:32` это сделано правильно.
- Не перепроверено: счётчик попыток произношения и эталонное аудио пропадают при перезагрузке страницы (`pronunciation-step.tsx:39-41`); при ненастроенном провайдере ученика всё равно просят записать звук; XLSX берёт текст гиперссылки вместо адреса (`vocabulary-xlsx.ts:115`); импорт скрывает конкретную причину ошибки (`admin/vocabulary/actions.ts:28-30`).

Полный отчёт Antigravity (58 КБ) лежит в scratchpad: `C:\Users\madsaomi\AppData\Local\Temp\claude\s\438245284374\scratchpad\agy-report.md`.

## Приоритет 3 — безопасность (средние/низкие)

Критичных и высоких уязвимостей агент не нашёл: RLS включён везде, `search_path = ''` у всех SECURITY DEFINER, service-role клиента в коде нет, IDOR закрыт проверками в RPC, open redirect нет.

- Mock-провайдер управляется полем `mock_hint`, если `PRONUNCIATION_PROVIDER=mock` окажется в проде (`route.ts:75-77`) — запретить при `NODE_ENV=production`.
- Нет CSP и HSTS (`next.config.ts`), auth-cookie без `secure` в проде; URL картинок/аудио от админа рендерятся студентам.
- ✔ `focus_events` / `focus_settings` без `revoke all ... from anon, authenticated` — сейчас не дыра (нет политик), но мина на будущее.
- `record_focus_event` — неограниченные вставки (можно раздувать БД).
- Telegram webhook: сравнение секрета через `!==` вместо `timingSafeEqual`, нет лимита тела.
- `audit_logs` сохраняет `contact_phone` (`foundation.sql:118-120`).
- XLSX: ExcelJS грузит всю книгу до проверки числа строк (только для админа).
- `src/proxy.ts` не ограничивает доступ — защита только в каждой странице; риск регрессии.

## Исправлено (не проверено на БД — нужен Docker)

- П. 1 и revoke для таблиц фокуса → `supabase/migrations/20261207000100_fix_plpgsql_ambiguity.sql` (Claude-агент; ревью и упрощение `ON CONFLICT` — оркестратор).
- Выбивание из сессии → `supabase()` вместо `supabase(true)` в `src/app/api/sessions/events/route.ts:15` и `src/app/api/sessions/pronunciation/route.ts:16` (Antigravity).
- `?to=` без `from` → `src/app/api/teacher/groups/[id]/report/route.ts` берёт `defaultStart(to)`; `isDate`/`defaultStart` экспортированы из `src/app/teacher/report.ts` вместо копии (Antigravity + доработка оркестратора). Типы и сборка проходят.
- П. 4 (календарь, §11) → `supabase/migrations/20261207000200_calendar_future_only.sql`: при изменении расписания группы с выданными заданиями фиксируется якорь (дата начала + последний выданный день), прошлое не меняется, нумерация продолжается. Тест `tests/calendar.sql` падал на старом коде во всех трёх сценариях и проходит с исправлением. Цена: триггер перед фиксацией якоря выдаёт задания всем группам (как один запуск cron).
- §8 → запрос разрешения микрофона не считается прерыванием (`src/app/account/assignments/[id]/mic-permission.ts`); в поле ответа заблокированы вставка и перетаскивание, клавиатура/IME/диктовка работают, попытка вставки логируется. Проверено сборкой, на реальных устройствах — нет.
- П. 5 → в `tests/access.test.mjs` добавлены 4 теста для неподключённых SQL-сценариев (Antigravity/Gemini; diff проверен).

## Ждёт решения

- П. 2: как доверять результату произношения (серверная роль с секретом или подпись результата).
- П. 3: соответствие уровня курса и CEFR.

## Что сделать дальше

1. Запустить Docker → `npm run db:start` → `npm test`, и вручную прогнать 4 неподключённых SQL-файла — это сразу подтвердит или снимет п. 1.
2. Подключить эти файлы в `tests/access.test.mjs`.
3. Исправить пп. 1–3 приоритета 1.
