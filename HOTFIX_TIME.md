# Исправление времени в оффере

## Проблема

Время показывало неправильно (не 23ч 59м).

## Причина

**Неправильный вызов `make_expiry()`:**

```python
# МОЙ КОД (НЕПРАВИЛЬНО):
expires_at = make_expiry(hours=config.offer_expire_hours)
total_seconds = int((expires_at - datetime.now(timezone.utc)).total_seconds()) - 60
```

Проблема: между созданием `expires_at` и вычислением `total_seconds` проходит время, из-за чего расчёт неточный.

## Решение

**КАК В ОСНОВНОМ БОТЕ (строка 405, 587):**

```python
# Создаём now ОДИН РАЗ
now = datetime.now(timezone.utc)
expires = make_expiry(now, cfg.offer_expire_hours)

# Используем ТОТ ЖЕ now для расчёта
total_seconds = int((expires - now).total_seconds()) - 60
hours = total_seconds // 3600
minutes = (total_seconds % 3600) // 60
time_text = f"{hours}ч {minutes}м."
```

## Изменения

**bot.py в функции `create_and_send_offer()`:**

```python
# Было:
expires_at = make_expiry(hours=config.offer_expire_hours)
# ...
total_seconds = int((expires_at - datetime.now(timezone.utc)).total_seconds()) - 60

# Стало:
now = datetime.now(timezone.utc)
expires_at = make_expiry(now, config.offer_expire_hours)
# ...
total_seconds = int((expires_at - now).total_seconds()) - 60
```

## Результат

Теперь время показывает **ТОЧНО**:
```
Cдeлка aктивна в течeние 23ч 59м.
```

(24 часа - 1 минута = 23ч 59м)

## Деплой

```bash
# BotHost.ru → кнопка "Перезапустить"
```
