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

Ветка `main` пока есть только на вашем компьютере. Варианты:

- **A. GitHub (удобнее).** Запушить ветку `main` в репозиторий, подключить его в Railway и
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

### 6.1 Хранилище (пример для Cloudflare R2)
1. Cloudflare → R2 → **Create bucket** `vocab-backups` (Location: Automatic).
2. R2 → **Manage API tokens** → Create token с правом **Object Read & Write** только на этот бакет.
   Сохраните Access Key ID, Secret Access Key и S3 endpoint вида
   `https://<account-id>.r2.cloudflarestorage.com`.
3. Рекомендуется включить в бакете правило удаления объектов старше 30 дней (Object lifecycle rules).

### 6.2 Сервис
1. **+ Create** → имя `backup`, **Config file:** `/deploy/railway.backup.json`.
   Расписание `0 22 * * *` (UTC), то есть 03:00 по Ташкенту.
2. Variables:

```
BACKUP_DATABASE_URL=${{Postgres.DATABASE_URL}}
BACKUP_PASSPHRASE=<секрет 5>
BACKUP_S3_ENDPOINT=https://<account-id>.r2.cloudflarestorage.com
BACKUP_S3_BUCKET=vocab-backups
BACKUP_S3_REGION=auto
BACKUP_S3_ACCESS_KEY_ID=<из R2>
BACKUP_S3_SECRET_ACCESS_KEY=<из R2>
```

3. **Run now** → в логе не должно быть ошибок, а в бакете должен появиться файл
   `vocab-<дата>-….dump.gz.enc`. Если загрузка падает с ошибкой подписи (`SignatureDoesNotMatch` или
   похожей), пришлите мне текст: подпись S3 у нас ещё не проверялась на настоящем хранилище.

### 6.3 Учебное восстановление (обязательно один раз на staging)
Скачайте файл из бакета в текущую папку и выполните команду. openssl попросит `BACKUP_PASSPHRASE`,
вводимые символы не отображаются:

```powershell
docker run --rm -it -v "${PWD}:/w" postgres:17-alpine sh -c "openssl enc -d -aes-256-cbc -pbkdf2 -in /w/<файл>.dump.gz.enc | gunzip > /w/restore.dump && pg_restore --list /w/restore.dump | head"
```

Если появился список объектов (таблицы, функции), бэкап читается. Полное восстановление в пустую
базу сделаем вместе, когда дойдём до production.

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
      ученики входят нормально (общий лимит по адресу — 20 попыток за 15 минут)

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
