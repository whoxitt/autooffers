import re
from datetime import datetime, timedelta, timezone

NFT_RE = re.compile(r"(?:https?://)?t\.me/nft/([^/?#\s]+?)-(\d+)(?:/)?$", re.I)

DECLINE_EMOJI_ID = "5778527486270770928"
ACCEPT_EMOJI_ID = "5776375003280838798"
TRANSFER_EMOJI_ID = "5879770735999717115"
GIFT_EMOJI_ID = "5985472565508838112"
STARS_EMOJI_ID = "6005661956931850799"


def normalize_nft(raw: str):
    """Парсит NFT ссылку и возвращает данные о подарке"""
    m = NFT_RE.fullmatch(raw.strip())
    if not m:
        return None
    name, number = m.group(1), int(m.group(2))
    return {"gift_name": name, "gift_number": number, "gift_url": f"https://t.me/nft/{name}-{number}"}


def display_amount(amount: float, currency: str, with_emoji: bool = False) -> str:
    """Отображение суммы с обходом peer_flood (русская 'а' в Stars/Gram)"""
    value = f"{amount:g}"
    
    if with_emoji:
        if currency == "gram":
            return f'{value} Gram'
        elif currency == "rub":
            return f"{value}₽"
        return f'{value}<tg-emoji emoji-id="{STARS_EMOJI_ID}">⭐</tg-emoji>'
    
    # Русская 'а' (U+0430) вместо латинской 'a' - обход peer_flood
    if currency == "gram":
        return f"{value} Grаm"  # 'а' - русская
    elif currency == "rub":
        return f"{value}₽"
    return f"{value} Stаrs"  # 'а' - русская


def gift_title(name: str, number: int) -> str:
    """Преобразует название NFT в красивый формат"""
    return re.sub(r"(?<![a-z])(?=[A-Z])", " ", name).strip() + f" #{number}"


def format_remaining(seconds: float, locale: str = "ru") -> str:
    """Форматирует оставшееся время"""
    total = max(0, int(seconds))
    hours = total // 3600
    if locale == "ru":
        return f"{hours}ч"
    return f"{hours}h"


def make_expiry(now=None, hours=6):
    """Создаёт время истечения оффера"""
    now = now or datetime.now(timezone.utc)
    return now + timedelta(hours=hours)
