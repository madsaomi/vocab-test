# Смешанная проверка на одноразовой базе

Запуск из корня в PowerShell 7 на Windows с Microsoft Zira Desktop. Нужен свободный Docker-проект mixed1312 без предыдущих данных. Стек не публикует порты. База PostgreSQL в tmpfs. Подготовка создаёт только синтетические аккаунты. Запускайте один раз на чистой базе.

```powershell
docker build -t vocab-pool:qa .
docker build -t stanford-pronunciation-vosk:latest services/vosk
$stack = @('-p','mixed1312','-f','compose.yaml','-f','compose.test.yaml','-f','tests/load/compose.mixed.yaml')
docker compose @stack run -d --name mixed-web web sleep infinity
docker run --rm -d --network mixed1312_default --name mixed-voice -e VOSK_MAX_PARALLEL=6 -e VOSK_SERVICE_TOKEN=disposable-test-only-local-voice-1312 stanford-pronunciation-vosk:latest
docker exec mixed-web python manage.py migrate --noinput
docker exec mixed-web python manage.py sync_app_secrets
docker exec mixed-web python manage.py load_seed --demo
docker exec mixed-web python manage.py shell -c "from apps.core.management.commands import seed_scale as s; from django.core.management import call_command; s.STUDENT_COUNT=1000; s.GROUPS=[('Bench '+str(i),25) for i in range(40)]; s._unique_names=lambda count:['Test Student'+str(i) for i in range(count)]; s.GUARDIAN_SHARE=0;call_command('seed_scale')"
./tests/load/mixed_audio.ps1
docker exec -d mixed-web uvicorn config.asgi:application --host 127.0.0.1 --port 8000 --workers 2 --no-access-log
docker exec mixed-web python -u tests/load/mixed.py
```

Проверьте вывод каждого шага перед следующим. Скрипт добавляет по одной проверке с перемешанными вопросами каждому ученику, создаёт сессии и выполняет HTTP-запросы к локальному Django. Каждый десятый ученик отправляет WAV с правильным словом. Одновременно клиент отправляет до четырёх аудиозаписей. Проверяется совпадение каждого ответа с данными PostgreSQL и наличие результата Vosk для каждого голосового задания. Оценка issue считается завершённой попыткой. Не учитываются время авторизации, загрузка статики и запись микрофоном.

Удаление только этого стенда после проверки

```powershell
docker rm -f mixed-web mixed-voice
docker compose @stack down
```

# Полные уроки с обрывами связи на рабочем образе

`compose.real.yaml` запускает образ Railway и `start-web.sh` (DEBUG выключен, роль vocab_app) на отдельной базе, порт 8040. `lesson.py` входит по паролю, проходит весь урок в темпе человека, обрывает 8 % отправок и сверяет каждый ответ с базой. Одновременно открыты отчёты 10 учителей, менеджера и администратора. Нужен образ `vocab-django-pilot-web:latest`.

```powershell
$env:REAL_SECRET = -join ((1..64) | ForEach-Object { '{0:x}' -f (Get-Random -Maximum 16) })
$env:REAL_WORKERS = '2'   # процессы и ядра веба
$real = @('-f','tests/load/compose.real.yaml')
docker compose @real up -d --build
docker compose @real run --rm tools python tests/load/lesson.py seed
docker compose @real run --rm tools python tests/load/lesson.py lesson 0 300 60
docker compose @real run --rm tools python tests/load/lesson.py class 25
docker compose @real down -v
```

Каждый ученик проходит сегодняшний урок один раз. Для повтора берите других учеников (первое число) или пересоздайте базу.
