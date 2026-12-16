# Промо-ролик

Ролик на Remotion из настоящих экранов демо-стенда. Сценарий, титры и время сцен — в `src/script.ts`.

1. Запустите демо: команда в `compose.demo.yaml`, сайт откроется на http://127.0.0.1:8020.
2. `npm ci`
3. Экраны сотрудников: `node scripts/capture.cjs <путь к пакету playwright>`. Телефоны родителей скрываются при съёмке.
   Экраны ученика в `public/phone` сняты вручную по ходу урока.
4. `npx remotion render src/index.ts Promo out/stanford-vocabulary-promo.mp4`

Музыка: House Vibez — Lily J, Mixkit Stock Music Free License. Звуки созданы `scripts/sfx.cjs`.
Подход к монтажу: [video-shotcraft](https://github.com/Vincentwei1021/video-shotcraft), Apache-2.0.

## Второй ролик: «Один урок. Видят все.»

Композиция `Film`, код в `src/film/`. Замысел, приёмы и команды — в [DESIGN.md](DESIGN.md).
Музыка: Cat Walk — Arulo, Mixkit Stock Music Free License. Звуки: Freesound, CC0, список в `public/audio/sfx/FREESOUND-CREDITS.md`.

Музыки в репозитории нет: лицензия Mixkit не разрешает раздавать сами файлы. Перед рендером скачайте дорожки с mixkit.co:
House Vibez → `public/audio/bgm.mp3`, [Cat Walk](https://assets.mixkit.co/music/371/371.mp3) → `public/audio/film-bgm.mp3`.
Без них рендерьте версию без музыки: `--props=props-nobgm.json`.
