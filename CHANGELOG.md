# Changelog

## v1.1 - Исправления (15.12.2026)

### Исправлено
- ✅ **Фильтрация сообщений**: бот больше НЕ читает все личные сообщения
  - Business-сообщения: обрабатываются только с `business_connection_id`
  - Личные сообщения боту: только команды и коды офферов
  - Добавлен фильтр `F.business_connection_id` для business-хэндлера

- ✅ **Порядок инициализации**: исправлена ошибка `NameError: name 'dp' is not defined`
  - `dp = Dispatcher()` перемещён в начало файла

- ✅ **Global declaration**: исправлена ошибка `SyntaxError: name 'telethon_client' is used prior to global declaration`
  - `global telethon_client` перемещён в начало функции

- ✅ **Зависимости**: исправлен конфликт `aiogram` и `aiohttp`
  - Изменено с `aiohttp==3.11.11` на `aiohttp>=3.9.0,<3.11`

- ✅ **Timeout**: увеличен timeout до 60 секунд для медленных соединений
  - Исправляет ошибку `Request timeout error`

### Логика работы

**Business-сообщения** (кто-то пишет в бизнес-аккаунт):
```
Сообщение → @dp.message(F.text & F.business_connection_id)
         → handle_business_text()
         → handle_business_message()
         → Добавление в очередь
         → Парсинг NFT
         → Создание оффера
```

**Личные сообщения боту**:
```
Команда (/start, /status) → @dp.message(Command(...))
                          → cmd_start() / cmd_status()

Код оффера (abc123)       → @dp.message(F.text)
                          → handle_text_message()
                          → Создание оффера из ключа

API ID/Hash (12345 abc +7) → @dp.message(F.text)
                          → handle_text_message()
                          → Настройка Telethon
```

## v1.0 - Первая версия (15.12.2026)

### Функционал
- Автоматическая обработка входящих business-сообщений
- Парсинг NFT через Telethon
- Определение цены через availability/ценность
- Создание офферов с ключами
- Кнопка Transfer с профилем продавца
- Админка для настройки Telethon
- Очередь обработки сообщений
- База данных PostgreSQL

### Файлы
- `bot.py` - основной бот
- `config.py` - конфигурация
- `database.py` - база данных
- `offer.py` - механика офферов
- `requirements.txt` - зависимости
- `Dockerfile` - для деплоя
- `README.md` - документация
- `QUICK_START.md` - быстрый старт
