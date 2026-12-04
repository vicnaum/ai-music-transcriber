# ai-music-transcriber

A Claude Code plugin that turns a recording with your instrument's part in it (a "plus") into sheet
music and play-along videos:

1. **separates** the part from the backing (MVSep's server model, two passes; or your own minus),
2. finds the **beat grid** and the meter (tempo-map with the Beat This model), the key and the **chords** (tsumugi),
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

Windows, in PowerShell (Start → type "PowerShell" → Enter):

    winget install --id Git.Git -e
    winget install --id astral-sh.uv -e
    irm https://claude.ai/install.ps1 | iex

(If `winget` is not found, install "App Installer" from the Microsoft Store first:
https://learn.microsoft.com/windows/package-manager/winget/.) The last line installs Claude Code
(official installer; see https://code.claude.com/docs/en/overview for other ways).

Then close and reopen PowerShell and check that it works: `claude --version`. Start `claude`, sign in
with your Claude account when it asks (once), and type:

    /plugin marketplace add https://github.com/vicnaum/ai-music-transcriber.git
    /plugin install ai-music-transcriber@ai-music-transcriber
    /reload-plugins

(or just tell Claude: "install the ai-music-transcriber plugin from vicnaum's GitHub").

Then say, for example: "Make notes and play-along videos from C:\Music\song.mp3". On first use Claude
runs the setup (about 2 GB of downloads: Python packages, ffmpeg, LilyPond, FluidSynth, MuseScore 4,
the tsumugi and Beat This models).

For the separation step you need a free account at [mvsep.com](https://mvsep.com) and its API token
(Claude shows you where to find it; you paste it into a small window, never into the chat). It is stored
only on your computer. The free plan takes recordings up to 10 minutes / 100 MB. If you already have the
part and the backing as separate files, or the minus, nothing is sent to MVSep.

What goes where: the recording goes to mvsep.com for the separation (unless you give your own stems or
minus). The detected notes, chords, reference scores and the score text are read by Claude (Anthropic) as
part of the conversation. Nothing else is uploaded.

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
weights (MIT), tempo-map (by this plugin's author), Beat This code and weights (MIT), torchcrepe (MIT) and the CREPE model, basic-pitch (Apache-2.0), Verovio (LGPL), PyTorch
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
       irm https://claude.ai/install.ps1 | iex

   Последняя строка устанавливает Claude Code (официальный установщик). Если команда `winget` не
   найдена, сначала установите «Установщик приложений» (App Installer) из Microsoft Store:
   https://learn.microsoft.com/windows/package-manager/winget/.

2. Закройте PowerShell, откройте снова и проверьте: `claude --version`. Запустите `claude`, войдите в
   свой аккаунт Claude (он попросит один раз) и напишите ему:
   «Установи плагин ai-music-transcriber с GitHub vicnaum» — или наберите сами:

       /plugin marketplace add https://github.com/vicnaum/ai-music-transcriber.git
       /plugin install ai-music-transcriber@ai-music-transcriber
       /reload-plugins

3. Для разделения партии нужен бесплатный аккаунт на [mvsep.com](https://mvsep.com). Claude подскажет,
   где взять ключ (API-токен); вы вставляете его в маленькое окно, а не в чат. Он хранится только на
   вашем компьютере. Бесплатный тариф принимает записи до 10 минут / 100 МБ. Если у вас уже есть партия и
   аккомпанемент отдельными файлами или минусовка, на MVSep ничего не отправляется.

   Что куда уходит: запись — на mvsep.com для разделения (если вы не дали свои дорожки или минус).
   Распознанные ноты, аккорды, ноты-образцы и текст партитуры читает Claude (Anthropic) как часть
   разговора. Больше ничего никуда не загружается.

### Как пользоваться

Напишите Claude, например: «Сделай ноты и видео-минусовку из файла C:\Музыка\песня.mp3».
В первый раз он всё установит сам (скачается около 2 ГБ). Дальше он ведёт вас по шагам и спрашивает
только то, что нужно услышать или увидеть музыканту:

- послушать щелчки метронома поверх записи — совпадает ли сетка;
- посмотреть плюсовое видео и сказать словами, что не так (номер такта виден на экране);
- после исправлений — готовые видео минус и плюс и PDF лежат в папке песни, в подпапке `video`.

Песни лежат в папке «Музыка\AI-transcriber». Пока MuseScore открыт, Claude не может делать файлы
MuseScore — если он попросит, сохраните и закройте MuseScore.
