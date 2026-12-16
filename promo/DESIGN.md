# Фильм «Один урок. Видят все.»

Композиция `Film` (`src/film/`), 1920×1080, 30 к/с, 118 с. Первый ролик — композиция `Promo`, он не менялся.

**Зачем.** Показать центру, как сайт работает у каждой роли. Одна мысль: урок ученицы виден учителю, менеджеру, родителю и администратору, каждому своё.

| Решение | Выбор | Почему |
|---|---|---|
| Материал | настоящие снимки стенда с демо-данными, нарисованы только рамка телефона, подписи и сообщение Telegram | видно, как будет на деле |
| Герой | карточка урока под лучом света (`hero`) | единственная сцена с 3D |
| Вид | чёрный `#111`, жёлтый `#ffb703`, фон `#f7f7f5`, Segoe UI | цвета сайта |
| Музыка | «Cat Walk», Arulo, Mixkit: 130 ударов в минуту, 64 такта | все склейки стоят на тактах, обрыв связи — на паузе в музыке |
| Звуки | Freesound, CC0 (`public/audio/sfx/FREESOUND-CREDITS.md`) | можно публиковать без указания авторов |

**Раскадровка** — таблица `SHOTS` в `src/film/timeline.ts` (такт, длина, тексты). Приёмы video-shotcraft: brand-ink-open, spotlight-hero-card, marker-underline-title, list-stack-press, voice-waveform-live, timeline-travel, cursor-flyover, row-embed, outro-group-photo-launch.

**Честность данных.** Имена и оценки — демо. Телефоны родителей закрыты точками. Текст в Telegram создан той же функцией, что шлёт сводку на сайте, номер заменён на «телефон менеджера». Узбекские и каракалпакские переводы слов для стенда написаны без проверки носителем языка.

```
node scripts/capture-student.cjs <playwright> <reset.sql>      # снимки телефона
node scripts/capture-staff.cjs <playwright> [файл.xlsx]        # снимки кабинетов
node scripts/stills.cjs <папка> 440 1760                        # кадры для проверки
npx remotion render Film out/stanford-vocabulary-film.mp4
npx remotion render Film out/stanford-vocabulary-film-no-music.mp4 --props=props-nobgm.json
```

После рендера звук проходит ограничитель, чтобы клики не выходили за −1 дБ (картинка не перекодируется; для версии без музыки `volume=0dB`):

```
ffmpeg -i film.mp4 -c:v copy -af "volume=2dB,alimiter=limit=0.75:level=false:latency=true" -c:a aac -b:a 256k -movflags +faststart ready.mp4
```
