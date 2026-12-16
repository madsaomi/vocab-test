# Запуск staging на Railway — пошагово

После переноса проекта в корень проверьте настройки путей Railway перед деплоем. Для web, digest и backup корнем сборки служит весь репозиторий, Dockerfile — `Dockerfile.railway`. Конфигурации лежат в `deploy/`. Для Vosk корень сервиса — `services/vosk`. Команда веб-сервера использует `config.asgi:application`. Проверьте также фильтры файлов для автодеплоя.

Для кого: владелец проекта. Все аккаунты, ключи и пароли создаёте вы сами. Секреты не
пересылайте в чат, а вставляйте прямо в Railway.
Общий план и принятые риски описаны в [CUTOVER.md](CUTOVER.md).

Займёт примерно час. Что получится в итоге: сайт на `https://staging.<ваш-домен>` с отдельной базой,
ежедневной сводкой в режиме «без отправки» и ночным зашифрованным бэкапом.

> **Обновление 11.12.2026.** Staging уже создан: проект `stanford-vocabulary`, окружение `staging`,
> PostgreSQL 17 и `web` в EU West (Амстердам), ветка `main`, адрес Railway `*.up.railway.app`.
> Railway больше не принимает файлы `railway.*.json` (Config as Code устарел), поэтому их значения
> (Dockerfile, команда запуска, `/healthz`, cron) задаются прямо в настройках сервиса: Settings →
> Build / Deploy. Файлы в `deploy/` остаются справочником этих значений.

---

## 0. Что подготовить заранее

| Что | Где | Зачем |
|---|---|---|
| Аккаунт Railway | railway.com | хостинг |
| Тариф с volume backups | Railway → Workspace → Plans | встроенные снимки базы (проверьте на странице тарифов, на каком плане они есть) |
| Доступ к DNS домена | у вашего регистратора | запись `staging` |
| S3-совместимое хранилище | Cloudflare R2 (10 ГБ бесплатно) или Backblaze B2 | внешние бэкапы |
| Код на GitHub **или** Railway CLI | см. шаг 1 | откуда Railway берёт код |

Telegram-бот для staging **не нужен**, потому что бот один и смотрит только в production (решение в CUTOVER.md).

### Как сгенерировать секреты

Каждый секрет генерируйте отдельной командой в PowerShell. Команда выдаёт 96 hex-символов,
их можно вставлять в адрес базы без экранирования:

```powershell
$b = New-Object byte[] 48; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); -join ($b | ForEach-Object { $_.ToString('x2') })
```

Понадобятся пять значений: `DJANGO_SECRET_KEY`, `APP_DB_PASSWORD`, `PRONUNCIATION_SIGNING_SECRET`,
`CRON_SECRET`, `BACKUP_PASSPHRASE`. **`BACKUP_PASSPHRASE` сохраните в менеджере паролей.** Без
него бэкапы не расшифровать.

---

## 1. Откуда Railway возьмёт код

Код лежит на GitHub, staging собирается из ветки `main`. Варианты для нового окружения:

- **A. GitHub (удобнее).** Подключить репозиторий в Railway и
  указать ветку `main`. Railway будет пересобирать сайт после каждого пуша. Пуш делаю только
  по вашей команде.
- **B. Railway CLI без GitHub.** Установить CLI (`npm i -g @railway/cli`), выполнить `railway login`, затем
  из корня ворктри `railway up --service web` (и так же для digest и backup). Код загружается
  напрямую.

---

## 2. Проект и база

1. Railway → **New Project** → **Empty Project**. Назовите его, например, `stanford-vocabulary`.
2. В проекте переименуйте окружение `production` в `staging` (Settings → Environments) или создайте
   `staging` отдельно. Production сделаем позже тем же способом.
3. **+ Create → Database → PostgreSQL.** Сервис будет называться `Postgres`.
   - В настройках сервиса проверьте версию: нужна **17**. Если там 16 или 18, напишите мне.
   - Регион ближе к Ташкенту: **EU West (Amsterdam)**. Регион задаётся в Settings → Deploy → Region у
     каждого сервиса, ставьте одинаковый.
   - Включите **Backups** (вкладка Backups у сервиса Postgres), расписание daily.

---

## 3. Сервис `web`

1. **+ Create → GitHub Repo** (вариант A) или **Empty Service** (вариант B). Имя — `web`.
2. Settings:
   - **Root Directory:** пусто (корень репозитория).
   - **Build → Dockerfile Path:** `Dockerfile.railway`; **Deploy → Start Command:** `sh /app/deploy/start-web.sh`;
     **Healthcheck Path:** `/healthz` (значения из `deploy/railway.web.json`).
     Из этого файла Railway возьмёт Dockerfile, команду запуска и проверку `/healthz`.
   - **Branch:** `main` (вариант A).
   - **Replicas:** 1. Больше не ставить: миграции выполняются при каждом старте.
3. Variables. Вкладка Variables → **Raw Editor**, вставьте текст ниже и подставьте свои значения
   вместо `<…>`:

```
DJANGO_DEBUG=0
DJANGO_SECRET_KEY=<секрет 1>
DJANGO_ALLOWED_HOSTS=staging.<ваш-домен>,healthcheck.railway.app
DJANGO_CSRF_TRUSTED_ORIGINS=https://staging.<ваш-домен>
WEB_CONCURRENCY=2
OWNER_DATABASE_URL=${{Postgres.DATABASE_URL}}
APP_DB_PASSWORD=<секрет 2>
DATABASE_URL=postgresql://vocab_app:<секрет 2>@${{Postgres.PGHOST}}:${{Postgres.PGPORT}}/${{Postgres.PGDATABASE}}
PRONUNCIATION_SIGNING_SECRET=<секрет 3>
TELEGRAM_NOTIFICATIONS_ENABLED=false
CRON_SECRET=<секрет 4>
```

   Пояснения:
   - `${{Postgres.…}}` — ссылки Railway на переменные базы. Их не меняйте, Railway подставит
     адрес сам.
   - В `DATABASE_URL` пароль тот же, что в `APP_DB_PASSWORD`. Если они разойдутся, сайт откажется
     стартовать и напишет, в чём ошибка.
   - `PRONUNCIATION_PROVIDER` **не задавайте**. Шаг произношения будет идти «без оценки», пока не
     выберем провайдера.
4. **Deploy.** В логах по порядку должно появиться:
   `provisioned role vocab_app` → `app secrets: pronunciation signing secret stored` →
   `Uvicorn running`. Если сборка или запуск упали, пришлите мне **только текст ошибки** из логов,
   без переменных.
5. Settings → Networking → **Custom Domain:** `staging.<ваш-домен>`. Railway покажет запись CNAME.
   Добавьте её у регистратора и дождитесь зелёной галочки: сертификат HTTPS Railway выпустит сам.

### Проверка

```powershell
curl.exe -s -o NUL -w "%{http_code}" https://staging.<ваш-домен>/healthz
```

Должно вернуться `200`.

---

## 4. Первый администратор

Пароль вводите сами, в логи он не попадает.

```powershell
npm i -g @railway/cli
```

```powershell
railway login
```

```powershell
railway link
```

Выберите проект, окружение `staging` и сервис `web`.

```powershell
railway ssh
```

Внутри контейнера:

```
DATABASE_URL="$OWNER_DATABASE_URL" python manage.py create_admin you@example.com "Ваше имя"
```

Команда попросит пароль дважды. Пароль должен быть не короче 12 символов и не слишком простым. Выйдите
из контейнера (`exit`) и войдите на `https://staging.<ваш-домен>/login/`.

Если `railway ssh` недоступен на вашем тарифе, напишите мне, сделаем через разовый сервис.

---

## 5. Сервис `digest` (ежедневная сводка)

1. **+ Create** → тот же репозиторий (или Empty Service) → имя `digest`.
2. **Config file:** `/deploy/railway.digest.json`. В нём расписание `0 5 * * *`
   (UTC), то есть 10:00 по Ташкенту.
3. Variables: те же, что у `web`, **кроме** `OWNER_DATABASE_URL` и `APP_DB_PASSWORD`. Сводке права
   владельца не нужны.
4. На staging `TELEGRAM_NOTIFICATIONS_ENABLED=false`, поэтому сводка только отмечает уведомления
   и ничего не отправляет. Проверить можно вручную: у сервиса нажмите **Run now** (или подождите
   до 10:00) и посмотрите лог, он должен завершиться без ошибок.

---

## 6. Сервис `backup` (ночной бэкап во внешнее хранилище)

### 6.1 Хранилище

Для production используется приватный бакет Backblaze B2. Для staging создайте отдельный бакет и независимые ключи. Не подключайте к staging переменные рабочей базы. Расписание backup — 22:00 UTC (03:00 в Ташкенте). Сервис использует Dockerfile.railway и запускает bash /app/deploy/backup.sh.

Для S3 задайте BACKUP_S3_ENDPOINT (HTTPS-адрес региона бакета), BACKUP_S3_REGION, BACKUP_S3_BUCKET, BACKUP_S3_ACCESS_KEY_ID и BACKUP_S3_SECRET_ACCESS_KEY. Отдельно нужны BACKUP_DATABASE_URL и BACKUP_PASSPHRASE. Сохраните копию пароля шифрования вне Railway. Срок хранения всех версий не ограничен.

### 6.2 Проверка и восстановление

1. После успешной загрузки найдите в бакете новый зашифрованный архив. По умолчанию backup-monitor контролирует все версии одного бакета, порог 8 ГБ. Для учёта всего аккаунта задайте только этому сервису B2_USAGE_ID и B2_USAGE_KEY от ключа без ограничений по бакету и префиксу, ровно с правами listBuckets и listFiles. Не выдавайте ему право скачивания файлов других бакетов. Проверьте, что этот ключ относится к тому же аккаунту.
2. Следуйте [инструкции B2 по полному восстановлению](../../services/backup-monitor/RESTORE.md). Восстановление выполняется на временном PostgreSQL. Для старых архивов без контрольных данных сверка количества записей с оригиналом недоступна.
3. Убедитесь в успешном завершении pg_restore, проверок схемы и pg_amcheck, а также в удалении временной базы. Просмотр оглавления архива не проверяет восстановление данных.

---
## 7. Что проверить на staging (чек-лист)

- [ ] `/healthz` → 200, сайт открывается по HTTPS, а по `http://` перенаправляет на HTTPS
- [ ] вход администратора; создание группы, учителя и учеников
- [ ] импорт словаря из XLSX, предпросмотр, публикация
- [ ] ученик: задание дня, проверка, коррекция, повторение, смена пароля
- [ ] учитель и менеджер: отчёты открываются, цифры совпадают с тем, что делал ученик
- [ ] код привязки родителя создаётся (сам бот на staging не подключаем)
- [ ] сводка `digest` (Run now) завершается без ошибок
- [ ] бэкап появился в бакете и расшифровывается (шаг 6.3)
- [ ] телефон Android (Chrome) и iPhone (Safari): вход, задание, установка на главный экран,
      работа без сети (черновик ответа сохраняется и отправляется после появления сети)
- [ ] 6 неверных паролей подряд для одного ученика → его вход блокируется на 15 минут, а другие
      ученики входят нормально (общий лимит по адресу — 200 неудачных попыток за 15 минут, по логину — 5)

Когда всё отмечено, пишите «staging ок», и дальше по CUTOVER.md: production, бот, DNS.

## Если что-то пошло не так

| Симптом в логе `web` | Причина |
|---|---|
| `DJANGO_SECRET_KEY …` | ключ короче 50 символов или содержит «insecure» |
| `DJANGO_ALLOWED_HOSTS / CSRF …` | не заданы домены |
| `DATABASE_URL must be the vocab_app role…` | в `DATABASE_URL` указан владелец |
| `…password … APP_DB_PASSWORD` | пароли в `DATABASE_URL` и `APP_DB_PASSWORD` разные |
| ошибка про `create role` / `pgcrypto` | Railway Postgres не дал создать роли → пришлите текст |
| 400 Bad Request в браузере | домен не добавлен в `DJANGO_ALLOWED_HOSTS` |
| 403 CSRF при входе | домен не добавлен в `DJANGO_CSRF_TRUSTED_ORIGINS` (с `https://`) |
