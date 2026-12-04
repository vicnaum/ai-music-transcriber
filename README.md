# ai-music-transcriber

A Claude Code plugin that turns a recording with your instrument's part in it (a "plus") into sheet
music and play-along videos:

1. **separates** the part from the backing (MVSep's server model, two passes; or your own minus),
2. finds the **beat grid**, the meter, the key and the **chords**,
3. makes an automatic **draft** score (CREPE + tsumugi + basic-pitch → stem2score),
4. has an **AI transcriber** (one Claude Opus agent at maximum effort, writing LilyPond) produce the real
   score, checked against the recording with ready-made tools,
5. gives you the score as **MusicXML / MuseScore** files (also a version that plays with the recording's
   timing) and a PDF,
6. renders **minus and plus videos** (1920×1080, scrolling score, chords, for a tablet) and fixes the
   score from your comments.

Works for solo instrument parts (accordion, piano, guitar, violin, sax, ...). The skill talks to you in your own language.
Runs on Windows 10/11 (CPU or NVIDIA GPU), macOS and Linux.

[Инструкция на русском — ниже.](#по-русски)

## Install (English)

You need **Claude Code** (a Max plan is recommended: the transcription step runs Claude Opus for up to an
hour) and **Git** (Claude Code reads plugins from GitHub with it).

Windows, in PowerShell:

    winget install --id Git.Git -e
    winget install --id astral-sh.uv -e

Then close and reopen the terminal, start `claude`, and type:

    /plugin marketplace add vicnaum/ai-music-transcriber
    /plugin install ai-music-transcriber@ai-music-transcriber
    /reload-plugins

(or just tell Claude: "install the ai-music-transcriber plugin from vicnaum's GitHub").
If adding the marketplace fails with an SSH/permission error, run once in PowerShell
`setx CLAUDE_CODE_PLUGIN_PREFER_HTTPS 1`, reopen the terminal, and try again.

Then say, for example: "Make notes and play-along videos from C:\Music\song.mp3". On first use Claude
runs the setup (about 2 GB of downloads: Python packages, ffmpeg, LilyPond, FluidSynth, MuseScore 4,
the tsumugi models).

For the separation step you need a free account at [mvsep.com](https://mvsep.com) and its API token
(Claude shows you where to find it). It is stored only on your computer.

## What is in the repo
- `.claude-plugin/marketplace.json` — the marketplace (this repo).
- `plugins/ai-music-transcriber/` — the plugin:
  - `skills/music-transcriber/SKILL.md` — the workflow Claude follows; `references/` — details, the
    transcriber's brief template, how to find reference scores.
  - `agents/transcriber.md` — the AI transcriber (Opus, max effort).
  - `tool/` — the `amt` command line tool (Python, managed by uv with a lockfile): `amt.py` launcher,
    `src/amt/` (workflow, MVSep client, stem2score, transcriber kit, play-along video generator).

`uv run --no-project --python 3.12 plugins/ai-music-transcriber/tool/amt.py -h` lists the commands.

## Licences
This project: MIT (see LICENSE). Downloaded at setup, not included: ffmpeg (GPL build from gyan.dev),
LilyPond (GPL), FluidSynth (LGPL), MuseScore 4 (GPL; its MS Basic soundfont is MIT), tsumugi code and
weights (MIT), torchcrepe (MIT) and the CREPE model, basic-pitch (Apache-2.0), Verovio (LGPL), PyTorch
(BSD). See NOTICE.md. No recordings or scores are included.

---

## По-русски

Плагин для Claude Code. Вы даёте ему запись, где звучит ваша партия («плюс»), а он делает всё остальное:

1. **отделяет** партию от аккомпанемента (сервис MVSep, в два прохода; или вычитает ваш минус),
2. находит **сетку долей**, размер, тональность и **аккорды**,
3. делает черновые ноты автоматически,
4. **ИИ-транскрайбер** (Claude Opus) пишет настоящие ноты и проверяет их по записи,
5. отдаёт ноты для **MuseScore** (и вариант, который играет в темпе записи) и PDF для печати,
6. делает **видео минус и плюс** для планшета (1920×1080, ноты бегут по экрану, аккорды сверху)
   и исправляет ноты по вашим замечаниям.

### Установка (один раз)

Нужны **Claude Code** (лучше тариф Max: шаг транскрипции работает до часа) и **Git**.

1. Откройте PowerShell (Пуск → наберите «PowerShell» → Enter) и выполните по очереди:

       winget install --id Git.Git -e
       winget install --id astral-sh.uv -e

2. Закройте PowerShell, откройте снова, запустите `claude` и напишите ему:
   «Установи плагин ai-music-transcriber с GitHub vicnaum» — или наберите сами:

       /plugin marketplace add vicnaum/ai-music-transcriber
       /plugin install ai-music-transcriber@ai-music-transcriber
       /reload-plugins

   Если при добавлении появляется ошибка про SSH или доступ, выполните один раз в PowerShell
   `setx CLAUDE_CODE_PLUGIN_PREFER_HTTPS 1`, откройте PowerShell заново и повторите.

3. Для разделения партии нужен бесплатный аккаунт на [mvsep.com](https://mvsep.com). Claude подскажет,
   где взять ключ (API-токен); он хранится только на вашем компьютере.

### Как пользоваться

Напишите Claude, например: «Сделай ноты и видео-минусовку из файла C:\Музыка\песня.mp3».
В первый раз он всё установит сам (скачается около 2 ГБ). Дальше он ведёт вас по шагам и спрашивает
только то, что нужно услышать или увидеть музыканту:

- послушать щелчки метронома поверх записи — совпадает ли сетка;
- посмотреть плюсовое видео и сказать словами, что не так (номер такта виден на экране);
- после исправлений — готовые видео минус и плюс и PDF лежат в папке песни, в подпапке `video`.

Песни лежат в папке «Музыка\AI-transcriber». Пока MuseScore открыт, Claude не может делать файлы
MuseScore — если он попросит, сохраните и закройте MuseScore.
