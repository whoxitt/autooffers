# Быстрый старт на BotHost.ru

## Шаг 1: Создание базы данных PostgreSQL

### Вариант A: Railway (рекомендуется)

1. Перейди на https://railway.app
2. Создай новый проект → Add PostgreSQL
3. Скопируй `DATABASE_URL` из вкладки Variables
4. Формат будет: `postgresql://user:password@host:port/database`

### Вариант B: Supabase (бесплатно)

1. Перейди на https://supabase.com
2. Создай новый проект
3. Project Settings → Database → Connection string (URI mode)
4. Скопируй строку подключения

### Вариант C: Локальная база (для теста)

```bash
# Установи PostgreSQL
# Windows: скачай с https://www.postgresql.org/download/windows/

# Создай базу
psql -U postgres
CREATE DATABASE autoofferbot;

# DATABASE_URL будет:
postgresql://postgres:твой_пароль@localhost:5432/autoofferbot
```

## Шаг 2: Настройка переменных окружения на BotHost

Зайди в настройки бота на BotHost.ru → Переменные окружения:

```env
BOT_TOKEN=твой_токен_от_BotFather
BOT_USERNAME=имя_бота_без_@
ADMIN_ID=твой_telegram_id
DATABASE_URL=postgresql://...строка_из_шага_1
OFFER_EXPIRE_HOURS=6
```

## Шаг 3: Загрузка кода

1. Залей все файлы проекта на BotHost
2. Выбери "Использовать свой Dockerfile"
3. Нажми "Запустить"

## Шаг 4: Настройка Telethon

После запуска бота напиши ему `/setup`:

1. Получи API ID и API Hash на https://my.telegram.org/apps
2. Отправь боту: `API_ID API_HASH +79123456789`
3. Введи код из Telegram (можно с пробелами: `1 2 3 4 5`)

## Шаг 5: Подключение бизнес-аккаунта

1. Включи Telegram Business (Premium подписка)
2. Настройки → Telegram Business → Quick Replies
3. Добавь бота в бизнес-аккаунт
4. Бот автоматически получит доступ к входящим

## Проверка работы

Отправь `/status` боту - должно показать:
- ✅ Telethon: Подключён
- ✅ Business Account: Подключён

## Как использовать

1. Кто-то пишет в твой бизнес-аккаунт
2. Бот автоматически:
   - Проверяет профиль на NFT
   - Создаёт оффер
   - Отправляет ключ человеку
3. Человек отправляет ключ боту → получает оффер
4. Нажимает "Принять" → появляется кнопка "Передать"

## Troubleshooting

### Ошибка: "DATABASE_URL is not set"
Проверь переменные окружения на BotHost

### Ошибка: "Telethon client not connected"
1. Запусти `/setup` заново
2. Проверь что API ID/Hash правильные
3. Проверь что номер телефона активен

### Ошибка: "No module named 'psycopg2'"
Убедись что используешь Dockerfile из проекта (там установлен psycopg2)

### NFT не парсятся
Это нормально - Telethon API для collectible gifts ещё в разработке.
Пока можно тестировать с фиксированной ценой 100 Stars.

## База данных - что нужно знать

### Автоматическое создание таблиц
Бот **автоматически создаёт все таблицы** при первом запуске.
Ничего делать вручную не нужно!

Таблицы:
- `business_connections` - подключённые аккаунты
- `telethon_settings` - настройки Telethon
- `offer_keys` - ключи офферов
- `gift_offers` - созданные офферы
- `message_queue` - очередь обработки

### Если нужно сбросить базу

```sql
-- Подключись к базе и выполни:
DROP TABLE IF EXISTS message_queue CASCADE;
DROP TABLE IF EXISTS gift_offers CASCADE;
DROP TABLE IF EXISTS offer_keys CASCADE;
DROP TABLE IF EXISTS telethon_settings CASCADE;
DROP TABLE IF EXISTS business_connections CASCADE;

-- Перезапусти бота - таблицы создадутся заново
```

## Мониторинг

Логи на BotHost покажут:
```
[DB] Creating connection pool: min=1, max=10
[DB] Connection pool created, initializing schema...
[DB] Database initialized successfully
Bot started
```

Если видишь это - всё работает! 🎉
