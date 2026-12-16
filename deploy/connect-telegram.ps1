# Puts a new Telegram bot token into every production service that uses it and points the bot at the site.
# Run from the repository folder: powershell -ExecutionPolicy Bypass -File deploy\connect-telegram.ps1
# Sending to parents (TELEGRAM_NOTIFICATIONS_ENABLED) is not changed here.
$ErrorActionPreference = 'Stop'
$site = 'https://web-production-039b6115.up.railway.app'
$services = 'digest', 'backup-monitor', 'restore-watch', 'restore-check', 'restore-finish', 'web'

# As an argument, not through stdin: PowerShell 5.1 puts a BOM in front of piped text.
function Set-Secret($service, $name, $value, [switch]$Wait) {
    $options = @('variable', 'set', "$name=$value", '--service', $service, '--environment', 'production')
    if ($Wait) { $options += '--skip-deploys' }
    railway @options | Out-Null
    if ($LASTEXITCODE) { throw "Railway не сохранил $name в сервисе $service" }
    $saved = (railway variable list --service $service --environment production --json | Out-String | ConvertFrom-Json).$name
    if ($saved -cne $value) { throw "В сервисе $service значение $name сохранилось неверно" }
}

$secure = Read-Host 'Вставьте новый токен от BotFather (на экране его не будет видно)' -AsSecureString
$token = (New-Object System.Net.NetworkCredential('', $secure)).Password.Trim()
if ($token -notmatch '^\d+:[\w-]{30,}$') { throw 'Это не похоже на токен бота. Ничего не изменено.' }
$api = "https://api.telegram.org/bot$token"
try { $bot = Invoke-RestMethod "$api/getMe" } catch { throw 'Telegram не принял токен. Ничего не изменено.' }
Write-Host "Бот: @$($bot.result.username)"

$bytes = New-Object byte[] 32
[System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$secret = -join ($bytes | ForEach-Object { $_.ToString('x2') })

# The secret goes first without a restart, so web restarts once with both values.
Set-Secret 'web' 'TELEGRAM_WEBHOOK_SECRET' $secret -Wait
foreach ($service in $services) { Write-Host "Токен -> $service"; Set-Secret $service 'TELEGRAM_BOT_TOKEN' $token }

Write-Host 'Жду, пока сайт перезапустится (до 10 минут)...'
$headers = @{ 'X-Telegram-Bot-Api-Secret-Token' = $secret }
$ready = $false
foreach ($try in 1..60) {
    try { Invoke-RestMethod -Method Post "$site/api/telegram/webhook" -Headers $headers -ContentType 'application/json' -Body '{}' | Out-Null; $ready = $true; break }
    catch { Start-Sleep -Seconds 10 }
}
if (-not $ready) { throw 'Сайт не принял новый секрет. Посмотрите запуск web на Railway, затем повторите скрипт.' }

$body = @{ url = "$site/api/telegram/webhook"; secret_token = $secret; allowed_updates = '["message"]' }
Invoke-RestMethod -Method Post "$api/setWebhook" -Body $body | Out-Null
$info = (Invoke-RestMethod "$api/getWebhookInfo").result
if ($info.url -ne $body.url) { throw 'Telegram не сохранил адрес сайта.' }
Write-Host "Готово. Отправьте /start боту @$($bot.result.username): он должен ответить."
