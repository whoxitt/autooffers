# Обновление от 14.12.2024 v2

## Изменения

### 1. ✅ Исправлено дублирование сообщений

**Проблема:** Админу приходили уведомления по 4 раза

**Решение:**
- Удалён дублирующий обработчик `@dp.message(F.text & F.business_connection_id)` 
- Теперь используется только `@dp.business_message()`
- Атомарная блокировка в `get_next_in_queue()` через `FOR UPDATE SKIP LOCKED`

```python
# database.py
def get_next_in_queue(self):
    cur.execute("""
        UPDATE message_queue
        SET status = 'processing'
        WHERE id = (
            SELECT id FROM message_queue
            WHERE status = 'pending'
            ORDER BY created_at ASC
            LIMIT 1
            FOR UPDATE SKIP LOCKED
        )
        RETURNING *
    """)
```

### 2. 🌐 Цены из Telegram маркета

**Добавлена функция `get_nft_price_from_market()`:**
- Получает название подарка, номер, availability
- В будущем: интеграция с Fragment API
- Сейчас: умный фолбэк на основе availability

```python
async def get_nft_price_from_market(gift_name: str, gift_number: int, availability: int) -> float:
    # TODO: Парсинг Fragment маркета
    # Пока используем availability как индикатор редкости
    if availability <= 100: return 500  # Очень редкий
    elif availability <= 500: return 300
    # ...
```

**Формула цены:**
- availability ≤ 100 → 500⭐ (очень редкий)
- availability ≤ 500 → 300⭐ (редкий)
- availability ≤ 1000 → 200⭐ (средний)
- availability ≤ 5000 → 100⭐ (обычный)
- availability ≤ 100k → 75⭐ (частый)
- availability > 100k → 50⭐ (очень частый)

### 3. 👥 Управление несколькими Telethon аккаунтами

**База данных:**
```sql
CREATE TABLE telethon_settings (
    id BIGSERIAL PRIMARY KEY,  -- Теперь BIGSERIAL вместо id=1
    api_id INTEGER NOT NULL,
    api_hash TEXT NOT NULL,
    phone TEXT NOT NULL,
    session_string TEXT,
    is_active BOOLEAN DEFAULT TRUE,
    name TEXT,  -- Новое поле для названия
    created_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ
)
```

**Новые методы базы данных:**
- `save_telethon_settings()` - создаёт новый аккаунт (возвращает ID)
- `get_telethon_settings(account_id)` - получить конкретный или первый активный
- `get_all_telethon_accounts()` - список всех аккаунтов
- `toggle_telethon_account(account_id, is_active)` - включить/выключить
- `delete_telethon_account(account_id)` - удалить

**Новые команды:**

**`/admin` - обновлена:**
```
⚙️ Админ-панель

📱 Telethon аккаунты:
✅ 1: +79123456789
❌ 2: +79876543210

✅ Business подключён
User: John (@john)

Профиль «Передать»: @seller_profile

[➕ Добавить Telethon]
[📋 Управление аккаунтами]
[👤 Профиль «Передать»]
```

**Кнопка "📋 Управление аккаунтами":**
```
📋 Управление Telethon аккаунтами

Нажмите на аккаунт чтобы включить/выключить
🗑️ - удалить аккаунт

[✅ +79123456789] [🗑️]
[❌ +79876543210] [🗑️]

[« Назад]
```

**Функции:**
- `init_telethon_client(account_id)` - инициализация клиента
- Автоматическое переключение при toggle

## Миграция базы данных

**Запустить ПЕРЕД запуском бота:**
```bash
python migrate_telethon_multi.py
```

Миграция:
1. Создаёт новую таблицу `telethon_settings_new`
2. Копирует данные из старой таблицы (если есть)
3. Удаляет старую таблицу
4. Переименовывает новую
5. Создаёт индексы

## Как использовать

### Добавить Telethon аккаунт

1. `/admin` → "➕ Добавить Telethon"
2. Отправить `API_ID API_HASH PHONE`
3. Отправить код подтверждения
4. ✅ Аккаунт добавлен и активен

### Управлять аккаунтами

1. `/admin` → "📋 Управление аккаунтами"
2. Нажать на аккаунт → включить/выключить
3. Нажать 🗑️ → удалить аккаунт

### Работа с несколькими аккаунтами

- Активен только первый включённый аккаунт
- Можно включать/выключать в любой момент
- При переключении бот автоматически переподключается

## Файлы

**Изменены:**
- `bot.py` - убрано дублирование, добавлена `get_nft_price_from_market()`, управление аккаунтами
- `database.py` - новая структура `telethon_settings`, новые методы
- `BUGFIX_2024-12-14.md` - старая версия фиксов

**Созданы:**
- `migrate_telethon_multi.py` - скрипт миграции
- `CHANGELOG_2024-12-14_v2.md` - этот файл

## TODO

- [ ] Интеграция с Fragment API для получения реальных цен
- [ ] Поддержка распределения нагрузки между несколькими активными Telethon аккаунтами
- [ ] Автоматическая ротация аккаунтов при rate limit

## Проверка

```bash
# 1. Запустить миграцию
python migrate_telethon_multi.py

# 2. Перезапустить бот
# 3. /admin - проверить список аккаунтов
# 4. Добавить второй аккаунт
# 5. Переключить между аккаунтами
# 6. Отправить сообщение от пользователя - проверить что приходит 1 раз
# 7. Проверить что цены корректные
```
