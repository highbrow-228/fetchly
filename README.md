# Fetchly

Telegram-бот, який живе в групових чатах: бачить посилання на TikTok, Instagram,
YouTube (зокрема Shorts), X/Twitter, Reddit і Facebook, завантажує медіа
(yt-dlp, запасний варіант gallery-dl) і надсилає його відповіддю на повідомлення.

## Як це працює

```
Telegram ─▶ bot-api (локальний Bot API) ─▶ gateway ─▶ Redis Stream ─▶ worker ×N
                     ▲                                                   │
                     └──────────── sendVideo / sendMediaGroup ◀──────────┘
```

1. `gateway` отримує webhook (повідомлення інших ботів ігнорує), знаходить посилання, ставить реакцію 👀 і кладе задачу в чергу.
2. `worker` бере задачу: кеш `file_id` → замок на посилання → ланцюжок екстракторів →
   визначення типу матеріалу (сторіс, відео, альбом, фото) → парсер цього типу →
   відправка відповіддю → запис `file_id` у кеш → зняття реакції.
   Фото зі звуковою доріжкою склеюються в одне відео зі звуком, якщо це сторіс TikTok
   або в дописі одне фото. Кілька фото звичайного допису йдуть альбомом без звуку.
   Довгий допис іде кількома альбомами; після збою повторна спроба надсилає лише ті, що не дійшли.
3. Якщо не вдалося, на повідомленні лишається 🤷, а бот відповідає текстом, чому саме:
   потрібен вхід в акаунт, файл завеликий або задовгий, платформа блокує чи не віддала
   допис. До відповіді додається помилка самих інструментів (без посилань). Тимчасові
   відмови перед цим повторюються: до `JOB_MAX_ATTEMPTS` спроб із паузами 10 с, 60 с і 5 хв.

Файли до 2 ГБ передаються локальному Bot API шляхом на спільному томі, без HTTP-вивантаження.

## Запуск

Потрібні Docker і Docker Compose v2.

1. Створіть бота в [@BotFather](https://t.me/BotFather) і **вимкніть privacy mode**
   (`/setprivacy` → Disable), інакше бот не бачить звичайних повідомлень у групах.
   Якщо бот уже був у групі, видаліть його і додайте знову.
2. Отримайте `api_id` та `api_hash` на <https://my.telegram.org>.
3. Підготуйте налаштування:

   ```sh
   cp .env.example .env
   ```

   Обов'язково заповніть `BOT_TOKEN`, `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`,
   `WEBHOOK_SECRET`, `OWNER_ID`, `POSTGRES_PASSWORD`, `REDIS_PASSWORD`.
   У `.env` лежать лише секрети; решта значень має типові в `src/fetchly/config.py`.
4. Запустіть:

   ```sh
   make up
   ```

Під час першого старту `gateway` сам виконує `logOut` у хмарному Bot API і реєструє
webhook на локальному сервері. Після `logOut` Telegram близько 10 хвилин не пускає
бота назад у хмарний API; локальному серверу це не заважає.

Міграції застосовує одноразовий сервіс `migrate`; `gateway` і `worker` чекають його
успішного завершення.

### Команди Makefile

| Команда        | Дія                                            |
|----------------|------------------------------------------------|
| `make up`      | зібрати образи і запустити все                 |
| `make down`    | зупинити (томи лишаються)                      |
| `make logs`    | логи всіх сервісів                             |
| `make lint`    | `isort --check-only`, `black --check`, `ruff check`, `mypy` (потрібен [uv](https://docs.astral.sh/uv/)) |
| `make format`  | `isort` і `black` для `src` і `tests`          |
| `make test`    | юніт-тести                                     |
| `make deploy TAG=sha-…`   | запустити опубліковані образи, див. [Деплой і відкат](#деплой-і-відкат) |
| `make rollback TAG=sha-…` | повернути попередні образи без відкату міграцій |

### Деплой і відкат

`make up` збирає образи на місці. Інший шлях – запускати ті, що зібрав GitHub:
після успішних перевірок кожного коміту в `main` workflow `release.yml` публікує
`fetchly-app` і `fetchly-bot-api` у GHCR з тегом `sha-<перші 7 символів коміту>`,
для amd64 і arm64. З pull request нічого не публікується.

```sh
docker login ghcr.io          # один раз, якщо пакети приватні
make deploy TAG=sha-1a2b3c4
```

`make deploy` іде кроками і зупиняється на першому невдалому:

1. Завантажує обидва образи.
2. Звіряє `SHARED_DIR`: шлях спільної теки вшито в образ під час збірки
   (`/var/lib/fetchly/shared`). Якщо в `.env` інший, образ із GHCR не підійде:
   приберіть `SHARED_DIR` з `.env` або збирайте на місці через `make up`.
3. Робить `pg_dump` у `backups/` і перевіряє, що дамп не порожній і містить дані
   таблиць.
4. Застосовує міграції.
5. Перезапускає сервіси, зберігаючи число реплік воркера (зупинені теж рахуються).
6. Чекає, поки `/readyz` gateway і кожного воркера відповість 200, до
   `DEPLOY_READY_WAIT_SECONDS` (300).

До кроку 4 нічого не змінюється. Якщо впав крок 4, 5 чи 6, скрипт друкує готову
команду відкату з попереднім тегом:

```sh
make rollback TAG=sha-0f9e8d7
```

Відкат повертає попередні образи і чекає `/readyz`. Міграцій він не відкочує,
тому кожна міграція має працювати з кодом попередньої версії: нову колонку
спершу додають, а старою перестають користуватись лише в наступному релізі.
Якщо базу все ж треба повернути, дамп із кроку 3 відновлюється через
`pg_restore`.

Образи беруться з `ghcr.io/highbrow-228/`. Інший реєстр:
`make deploy TAG=… IMAGE_PREFIX=registry.example.com/team/`. Повернутись до
образів, зібраних на місці: `make rollback TAG=latest IMAGE_PREFIX=`.

Автоматичного деплою немає: GitHub лише публікує образи, а `make deploy`
запускає людина на сервері.

### Команди бота

- `/start`, `/help`: коротка довідка.
- `/stats`: статистика за 24 години, розмір черги, мертві задачі. Лише для `OWNER_ID`.

## Змінні `.env`

У `.env` лежать лише секрети і те, що називає саме цю інсталяцію: токени, паролі,
`OWNER_ID`, `ALLOWED_CHATS`, проксі. Порти, ліміти й таймаути мають типові значення з
описами в `src/fetchly/config.py`. Щоб змінити одне з них, додайте в `.env` змінну з тією
самою назвою великими літерами: вона перекриває типове. `docker-compose.yml` повторює
типові значення портів і шляхів, бо не читає `Settings`.

| Група | Змінні | Призначення |
|-------|--------|-------------|
| Telegram | `BOT_TOKEN`, `TELEGRAM_API_ID`, `TELEGRAM_API_HASH` | токен бота і дані застосунку для локального Bot API |
| | `WEBHOOK_SECRET` | секрет, яким підписані webhook-запити |
| | `ADMIN_TOKEN` | секрет для ендпоінтів, які щось змінюють (вхід запасного акаунта); порожній – вони закриті |
| | `OWNER_ID` | id користувача, якому доступна `/stats` |
| | `TRUSTED_USER_IDS` | id інших акаунтів власника через кому |
| | `ALLOWED_CHATS` | id чатів через кому; `*` = всі чати; порожньо = лише чати, де є `OWNER_ID` або хтось із `TRUSTED_USER_IDS` |
| | `TELEGRAM_REQUEST_TIMEOUT_SECONDS`, `TELEGRAM_RETRY_ATTEMPTS` | таймаут запиту і кількість спроб після 429 |
| Мережа | `GATEWAY_HOST`, `BOT_API_HOST`, `POSTGRES_HOST`, `REDIS_HOST` | імена сервісів у мережі compose |
| | `GATEWAY_PORT`, `BOT_API_PORT`, `POSTGRES_PORT`, `REDIS_PORT` | внутрішні порти (нестандартні) |
| | `GATEWAY_METRICS_PORT`, `WORKER_METRICS_PORT`, `WORKER_METRICS_HOST_PORTS` | порти метрик і діапазон на хості для воркерів |
| Сховища | `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `REDIS_PASSWORD` | доступи до Postgres і Redis |
| Прийом | `USER_RATE_PER_MINUTE`, `CHAT_RATE_PER_MINUTE`, `MAX_LINKS_PER_MESSAGE` | ліміти на користувача, чат і повідомлення |
| Відправка | `SEND_RATE_PER_CHAT_PER_MINUTE`, `SEND_RATE_GLOBAL_PER_SECOND` | ліміти Telegram на відправку |
| Медіа | `MAX_FILE_SIZE_MB`, `MAX_DURATION_SECONDS`, `MAX_VIDEO_HEIGHT`, `MAX_ALBUM_ITEMS` | обмеження на файл |
| Воркер | `WORKER_CONCURRENCY` | паралельні задачі в одному контейнері |
| | `JOB_MAX_ATTEMPTS` | спроб до переміщення в мертвий stream |
| | `JOB_CLAIM_IDLE_SECONDS`, `JOB_HEARTBEAT_SECONDS` | коли задачу завислого воркера забирає інший |
| | `JOB_STATE_TTL_SECONDS`, `QUEUE_BLOCK_SECONDS` | службові таймаути черги |
| | `DOWNLOAD_TIMEOUT_SECONDS` | жорсткий таймаут yt-dlp / gallery-dl |
| | `URL_LOCK_TTL_SECONDS`, `URL_LOCK_WAIT_SECONDS` | замок від паралельного завантаження одного посилання |
| | `CACHE_TTL_SECONDS` | час життя `file_id` у Redis (у Postgres без терміну) |
| | `PAUSE_BASE_SECONDS`, `PAUSE_MAX_SECONDS` | пауза платформи після блокування: старт і стеля |
| | `MAINTENANCE_INTERVAL_SECONDS`, `WORKER_STOP_GRACE_SECONDS` | обслуговування і час на завершення при зупинці |
| | `WORKDIR_STALE_SECONDS` | вік, після якого покинуту теку завантаження видаляють; має бути довшим за найдовшу задачу |
| | `JOB_EVENTS_RETENTION_MONTHS`, `DOWNLOADS_RETENTION_MONTHS` | скільки повних місяців, крім поточного, зберігаються хід задач (типово 1: подія живе від 28 до 62 днів, бо видаляється цілий календарний місяць першого числа) і журнал завантажень (12); старші партиції видаляються безповоротно, 0 = не видаляти |
| | `QUEUE_DEAD_MAX_LENGTH` | приблизна довжина мертвого stream (1000); найстаріші записи витісняються |
| | `GATEWAY_SHUTDOWN_WAIT_SECONDS`, `GATEWAY_STOP_GRACE_SECONDS` | скільки gateway при зупинці доробляє прийняті оновлення; друге значення має бути більшим |
| Запасний бот | `HELPER_BOT`, `HELPER_BOT_INSTAGRAM`, `HELPER_BOT_TIKTOK`, `HELPER_SESSION`, `HELPER_TIMEOUT_SECONDS` | кому пересилати невдалі посилання, сесія акаунта, час очікування |
| Шляхи | `SHARED_DIR`, `COOKIES_DIR` | спільний том worker ↔ bot-api і тека cookies у контейнері |
| Проксі | `PROXY_TIKTOK`, `PROXY_INSTAGRAM`, `PROXY_YOUTUBE`, `PROXY_TWITTER`, `PROXY_REDDIT`, `PROXY_FACEBOOK` | проксі на платформу; порожньо = напряму |
| Логи | `LOG_LEVEL` | рівень логування |

## Масштабування воркерів

Воркери не мають стану: черга, замки, ліміти і кеш лежать у Redis і Postgres.

```sh
docker compose up -d --scale worker=5
```

- Кожен воркер публікує метрики на окремому порту хоста з діапазону
  `WORKER_METRICS_HOST_PORTS` (типово `19091-19110`, тобто до 20 реплік). Для більшої
  кількості розширте діапазон.
- Якщо воркер упав посеред задачі, через `JOB_CLAIM_IDLE_SECONDS` її забирає інший.
- На `SIGTERM` воркер перестає брати нові задачі і закінчує поточні
  (до `WORKER_STOP_GRACE_SECONDS`).
- Задача, що не вдалася `JOB_MAX_ATTEMPTS` разів, потрапляє в stream `fetchly:jobs:dead`.
- yt-dlp і gallery-dl оновлюються під час старту контейнера воркера: щоб оновити їх,
  достатньо `docker compose restart worker`.

## Cookies

Потрібні для вмісту, що вимагає входу (частина Instagram, вікові обмеження YouTube тощо).

1. Експортуйте cookies у форматі Netscape (`cookies.txt`).
2. Покладіть файл як `./cookies/<platform>.txt`, де `<platform>` одне з:
   `tiktok`, `instagram`, `youtube`, `twitter`, `reddit`, `facebook`.
3. Файл має бути читабельним для користувача контейнера (uid 10001):
   `chmod 644 cookies/instagram.txt`.

Тека змонтована лише на читання, перезапуск не потрібен: файл копіюється для кожної
задачі. Вміст теки не потрапляє в git. Використовуйте окремий обліковий запис, а не
особистий: платформа може його заблокувати.

Коли платформа 3 рази поспіль відповідає «потрібен вхід», бот пише власнику (`OWNER_ID`)
в особисті, що cookies, схоже, протухли. Щоб повідомлення дійшло, власник має хоч раз
натиснути Start в особистому чаті з ботом. Наступне успішне завантаження з цієї
платформи обнуляє лічильник.

## Запасний бот

Посилання, яке не вдалося завантажити самостійно, воркер може переслати іншому боту
(типово [@uasaverbot](https://t.me/uasaverbot)), дочекатися медіа і надіслати його
відповіддю в той чат, звідки прийшло посилання. Якщо не впорався і він, посилання на
Instagram отримує ще один бот, [@instagramersbot](https://t.me/instagramersbot). Боти не можуть писати ботам, які цього
не дозволили, тому потрібен звичайний акаунт Telegram, краще окремий: за автоматизацію
Telegram може його обмежити.

1. З цього акаунта відкрийте кожного запасного бота, натисніть Start і перевірте, що він
   відповідає на посилання (без вимоги підписки чи вибору мови).
2. Задайте в `.env` змінну `ADMIN_TOKEN` (наприклад, `openssl rand -hex 32`) і перестворіть
   воркер. Без неї запити входу отримують 403.
3. Попросіть Telegram надіслати код входу (порт воркера відкритий лише на `127.0.0.1`):

   ```sh
   curl -X POST http://127.0.0.1:19091/helper/login \
     -H "Authorization: Bearer $ADMIN_TOKEN" -d '{"phone": "+380..."}'
   ```

4. Надішліть отриманий код, а якщо в акаунта є пароль двоетапної перевірки, то і його:

   ```sh
   curl -X POST http://127.0.0.1:19091/helper/login/code \
     -H "Authorization: Bearer $ADMIN_TOKEN" -d '{"code": "12345", "password": "..."}'
   ```

   Відповідь називає акаунт, що увійшов. Сесія зберігається в Redis і ніде не друкується:
   вона дає повний доступ до акаунта. Перезапуск не потрібен.
5. Стан видно через `curl http://127.0.0.1:19091/helper`.

Рекламу та повідомлення на кшталт «зачекайте» від запасних ботів воркер пропускає.
Якщо останній запасний бот відповів текстом помилки (наприклад, про вікове обмеження), користувач
побачить цей текст у відповіді на своє посилання. Відмова запасних ботів не скасовує повторні
спроби: на кожній із них воркер знову пробує сам і знову питає ботів.

Поки ніхто не увійшов, функція вимкнена. Змінна `HELPER_SESSION` у `.env` з попередніх
версій і далі працює, якщо в Redis сесії немає. Посилання обробляються по одному, бо відповіді
не вказують, якого посилання вони стосуються. Завеликі та задовгі відео не пересилаються:
це ваші власні ліміти. Запасний бот бачить лише посилання, без чату та автора.
Скільки чекати на відповідь, задає `HELPER_TIMEOUT_SECONDS`, а імена ботів `HELPER_BOT`, `HELPER_BOT_INSTAGRAM` і `HELPER_BOT_TIKTOK`.

## Проксі

Для кожної платформи окрема змінна `PROXY_<PLATFORM>`:

```env
PROXY_INSTAGRAM=socks5://user:pass@proxy.example:1080
PROXY_TIKTOK=http://proxy.example:3128
```

Порожнє значення означає пряме з'єднання. Після зміни: `docker compose up -d worker`.

Коли платформа блокує запити (HTTP 429, вимога входу), воркери ставлять її на паузу:
`PAUSE_BASE_SECONDS`, далі вдвічі довше за кожне повторне блокування, але не більше
`PAUSE_MAX_SECONDS`. Посилання на цю платформу під час паузи одразу отримують 🤷.

## Метрики і логи

Метрики Prometheus доступні лише з хоста:

- gateway: `http://127.0.0.1:19090/metrics`
- worker: `http://127.0.0.1:19091/metrics` (наступні репліки на наступних портах;
  точний порт показує `docker compose ps`)

Основні: `fetchly_downloads_total{platform,result,cached}`, `fetchly_download_seconds`,
`fetchly_platform_blocks_total`, `fetchly_jobs_enqueued_total`, `fetchly_rate_limited_total`,
`fetchly_queue_length`, `fetchly_dead_jobs`.

`GET /healthz` каже, що процес живий; ним користується healthcheck у compose.
`GET /readyz` перевіряє Redis і Postgres одним дешевим запитом до кожного і відповідає
200 або 503 з назвою частини, що не відповіла: `{"detail": "not ready: postgres"}`.
Ним користується `make deploy`.

Логи у форматі JSON. Текст повідомлень та імена користувачів не зберігаються і не
логуються: у логах лише id чату, платформа і результат. Посилань у логах немає.

### Хід задачі

Кожна подія, яку воркер логує під час спроби задачі, зберігається ще й у таблиці
`job_events`, щоб можна було побачити, що сталося з конкретним посиланням:

```sh
curl -s -H "Authorization: Bearer $ADMIN_TOKEN" \
  "http://127.0.0.1:19091/events?url=7412345678901234567&limit=50"
```

Фільтри: `job_id`, `url` (частина посилання), `platform`, `event`, `level`, `limit`
(типово 200, найбільше 2000). Відповідь – найновіші події, від старішої до новішої.
Без `ADMIN_TOKEN` ендпоінт відповідає 403.

На відміну від логів, `job_events` **зберігає посилання, id чату й id повідомлення**
поруч із назвою події та її полями. Тому:

- таблиця чиститься сама: лишаються поточний місяць і `JOB_EVENTS_RETENTION_MONTHS`
  календарних місяців (типово 1). Старші партиції видаляються цілими першого числа,
  безповоротно, тож подія живе від 28 до 62 днів;
- журнал завантажень `downloads` (без посилань) зберігається
  `DOWNLOADS_RETENTION_MONTHS` місяців (12);
- мертвий stream із задачами, які не вдалися остаточно, теж містить посилання і
  обмежений `QUEUE_DEAD_MAX_LENGTH` записами (1000);
- дампи з `make deploy` у `backups/` – це копія Postgres, тобто `job_events` і
  `downloads` разом; Redis із чергою і мертвим stream у дамп не входить. Файли може
  читати лише власник. Старі дампи видаляйте самі.

## Розробка

```sh
uv sync
make format   # isort і black для src і tests
make lint     # isort, black, ruff, mypy
make test     # юніт-тести, без Docker
```

Інтеграційні тести ходять у справжні Redis і Postgres. Вони очищають обидва
сховища, тому приймають лише тимчасові: з паролем `integration-only`, базою
`fetchly_test`, порожні й не на портах бойового стека. `.env` вони не читають.

```sh
docker run --rm -d --name fetchly-it-redis -p 127.0.0.1:16379:6379 \
  redis:8-alpine redis-server --requirepass integration-only --save ""
docker run --rm -d --name fetchly-it-postgres -p 127.0.0.1:15432:5432 \
  -e POSTGRES_USER=fetchly_test -e POSTGRES_PASSWORD=integration-only \
  -e POSTGRES_DB=fetchly_test postgres:17-alpine
# Postgres приймає з'єднання не одразу
until docker exec fetchly-it-postgres pg_isready -q -U fetchly_test; do sleep 1; done
FETCHLY_TEST_REDIS_PORT=16379 FETCHLY_TEST_POSTGRES_PORT=15432 \
  uv run pytest -m integration
docker stop fetchly-it-redis fetchly-it-postgres
```

GitHub Actions на кожен pull request і на кожен push у `main` запускає окремі
перевірки: лінт з юніт-тестами, інтеграційні тести, збірку обох Docker-образів
без публікації і пошук відомих вразливостей у залежностях з `uv.lock`
(`.github/workflows/checks.yml`). Остання поки лише попереджає і merge не
блокує. Dependabot раз на тиждень пропонує оновлення пакетів Python, GitHub
Actions і базових образів, по одному pull request на кожну групу.

## Будова коду

Пакети в `src/fetchly/` імпортують лише ті, що стоять у таблиці вище за них. Це
перевіряє `tests/test_import_direction.py`.

| Пакет | Що в ньому |
|---|---|
| `domain` | `Platform`, `MediaKind`, `Result`, `LogEvent`, хеш посилання; нічого з проєкту не імпортує |
| `platforms` | по класу на платформу: хости, вигляд посилання на допис, модулі yt-dlp і gallery-dl, поля метаданих |
| `config.py` | `Settings`: усе, що читається з `.env` |
| `telemetry` | логи, метрики, `/healthz`, `/readyz`, збирач ходу задачі |
| `queue` | Redis Streams: черга, повтори, мертвий stream, лічильник посилань повідомлення |
| `ratelimit` | ліміти прийому й надсилання, пауза платформи |
| `links` | посилання з тексту → канонічне посилання |
| `db` | репозиторії Postgres, місячні партиції, міграції Alembic |
| `cache` | `file_id` уже надісланих медіа: Redis, за ним Postgres |
| `extractors` | yt-dlp і gallery-dl, робоча тека, підпис, слайдшоу |
| `materials` | тип матеріалу (сторіс, відео, альбом, фото) і його парсер |
| `fallback` | запасні боти через акаунт Telegram, вхід в акаунт |
| `resources.py` | відкриває Redis, БД, бота, чергу й метрики для обох сервісів і закриває їх |
| `gateway` | webhook, доступ до чату, прийом посилань, команди |
| `worker` | споживач черги, обробка задачі, надсилання, звіт, обслуговування |

### Як додати платформу

1. Додайте значення в `Platform` (`domain/enums.py`).
2. Створіть `platforms/<назва>.py` з класом-нащадком `PlatformProfile`: `hosts`,
   `post_path` (регулярний вираз шляху одного допису), `ytdlp_extractors` і, якщо
   платформу вміє gallery-dl, `gallery_dl_module` та `gallery_dl_fields`. Посилання, яке
   не зводиться до шляху, описує власний `canonical_url` (приклади: `youtube.py`,
   `facebook.py`).
3. Додайте клас у `platforms/registry.py`.
4. Якщо потрібен проксі, додайте поле `proxy_<назва>` у `Settings` і рядок у
   `Settings.proxies`. Без нього платформа працює напряму.
5. Додайте посилання платформи в таблиці `tests/test_normalize.py`.

Розбір посилань, екстрактори, підпис і класифікатор самі візьмуть решту з класу.

### Як додати екстрактор

Інструмент командного рядка – нащадок `ToolExtractor` (`extractors/tool.py`): `name`,
`_arguments` (команда без проксі, cookies і посилання) та `_read` (що лишилось у
робочій теці після запуску, або помилка з `extractors/errors.py`). Робочу теку,
проксі, cookies, таймаут і прибирання після збою дає базовий клас. Усе інше – будь-який
клас із `name`, `supports(url)` і `extract(url)` (`extractors/base.py`).

Новий екстрактор додається в ланцюжок у `build_registry` (`extractors/registry.py`):
порядок у ланцюжку і є порядком спроб.

### Як додати тип матеріалу

1. Додайте значення в `MaterialKind` (`materials/enums.py`).
2. Навчіть `classify` (`materials/classify.py`) його розпізнавати.
3. Напишіть парсер із методом `parse(media) -> MediaResult` або візьміть наявний
   (`AsIsParser`, `PhotosWithSoundParser`) і додайте запис у `build_parsers`
   (`materials/registry.py`).
