import os
from dataclasses import dataclass


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_id: int
    database_url: str
    offer_expire_hours: float = 24.0  # 24 часа как в основном боте
    bot_username: str = ""
    
    # Telethon settings (будут добавлены через админку)
    telethon_api_id: int = 0
    telethon_api_hash: str = ""
    telethon_phone: str = ""


def load_config() -> Config:
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass

    token = os.getenv("BOT_TOKEN", "").strip()
    admin = os.getenv("ADMIN_ID", "").strip()
    database_url = os.getenv("DATABASE_URL", "").strip()
    
    if not token:
        raise RuntimeError("BOT_TOKEN is not set")
    if not admin.isdigit():
        raise RuntimeError("ADMIN_ID must be an integer")
    if not database_url:
        raise RuntimeError("DATABASE_URL is not set")

    return Config(
        bot_token=token,
        admin_id=int(admin),
        database_url=database_url,
        offer_expire_hours=float(os.getenv("OFFER_EXPIRE_HOURS", "24")),  # 24 часа как в основном боте
        bot_username=os.getenv("BOT_USERNAME", "").strip().lstrip("@"),
        telethon_api_id=int(os.getenv("TELETHON_API_ID", "0")),
        telethon_api_hash=os.getenv("TELETHON_API_HASH", "").strip(),
        telethon_phone=os.getenv("TELETHON_PHONE", "").strip(),
    )
