"""PostgreSQL база данных для auto-offer-bot"""
from contextlib import contextmanager
from typing import Optional, Dict, Any
import os
import psycopg2
from psycopg2.pool import ThreadedConnectionPool
from psycopg2.extras import RealDictCursor
from datetime import datetime, timezone


class Database:
    def __init__(self, database_url: str):
        if not database_url:
            raise RuntimeError("DATABASE_URL is required")
        self.database_url = database_url
        
        minconn = max(1, int(os.getenv("DB_POOL_MIN", "1")))
        maxconn = max(minconn, int(os.getenv("DB_POOL_MAX", "10")))
        
        print(f"[DB] Creating connection pool: min={minconn}, max={maxconn}")
        self.pool = ThreadedConnectionPool(
            minconn=minconn,
            maxconn=maxconn,
            dsn=self.database_url,
            cursor_factory=RealDictCursor,
            connect_timeout=10,
        )
        print("[DB] Connection pool created, initializing schema...")
        self.init_schema()
        print("[DB] Database initialized successfully")

    @contextmanager
    def connect(self):
        con = self.pool.getconn()
        discard = False
        try:
            yield con
            con.commit()
        except Exception:
            try:
                con.rollback()
            except Exception:
                discard = True
            raise
        finally:
            self.pool.putconn(con, close=discard)

    def close(self):
        if getattr(self, "pool", None) is not None:
            self.pool.closeall()
            self.pool = None

    def init_schema(self):
        statements = [
            # Таблица бизнес-соединений
            """CREATE TABLE IF NOT EXISTS business_connections (
                connection_id TEXT PRIMARY KEY,
                user_id BIGINT NOT NULL,
                username TEXT,
                first_name TEXT,
                last_name TEXT,
                is_active BOOLEAN NOT NULL DEFAULT TRUE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )""",
            
            # Таблица ключей для офферов
            """CREATE TABLE IF NOT EXISTS offer_keys (
                key_code TEXT PRIMARY KEY,
                seller_id BIGINT NOT NULL,
                gift_name TEXT NOT NULL,
                gift_number BIGINT NOT NULL,
                gift_url TEXT NOT NULL,
                amount DOUBLE PRECISION NOT NULL,
                currency TEXT NOT NULL,
                locale TEXT NOT NULL DEFAULT 'ru',
                used BOOLEAN DEFAULT FALSE,
                used_by_user_id BIGINT,
                used_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )""",
            
            # Таблица офферов
            """CREATE TABLE IF NOT EXISTS gift_offers (
                id BIGSERIAL PRIMARY KEY,
                seller_id BIGINT NOT NULL,
                seller_username TEXT,
                buyer_id BIGINT NOT NULL,
                buyer_username TEXT,
                gift_name TEXT NOT NULL,
                gift_number BIGINT NOT NULL,
                gift_url TEXT NOT NULL,
                amount DOUBLE PRECISION NOT NULL,
                currency TEXT NOT NULL,
                locale TEXT NOT NULL DEFAULT 'ru',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                expires_at TIMESTAMPTZ,
                accepted_at TIMESTAMPTZ,
                message_chat_id BIGINT,
                message_id BIGINT,
                business_connection_id TEXT,
                transfer_url TEXT
            )""",
            
            # Индексы для производительности
            "CREATE INDEX IF NOT EXISTS idx_offers_status ON gift_offers(status)",
            "CREATE INDEX IF NOT EXISTS idx_offers_buyer ON gift_offers(buyer_id)",
            "CREATE INDEX IF NOT EXISTS idx_keys_used ON offer_keys(used)",
            
            # Таблица настроек Telethon - ИЗМЕНЕНА: поддержка нескольких аккаунтов
            """CREATE TABLE IF NOT EXISTS telethon_settings (
                id BIGSERIAL PRIMARY KEY,
                api_id INTEGER NOT NULL,
                api_hash TEXT NOT NULL,
                phone TEXT NOT NULL,
                session_string TEXT,
                is_active BOOLEAN DEFAULT TRUE,
                name TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )""",
            
            "CREATE INDEX IF NOT EXISTS idx_telethon_active ON telethon_settings(is_active)",
            
            # Таблица очереди обработки входящих сообщений
            """CREATE TABLE IF NOT EXISTS message_queue (
                id BIGSERIAL PRIMARY KEY,
                user_id BIGINT NOT NULL,
                username TEXT,
                first_name TEXT,
                message_text TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                nft_count INTEGER,
                selected_nft_url TEXT,
                offer_key TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                processed_at TIMESTAMPTZ
            )""",
            
            "CREATE INDEX IF NOT EXISTS idx_queue_status ON message_queue(status, created_at)",
            
            # Таблица настроек (для глобального профиля Transfer)
            """CREATE TABLE IF NOT EXISTS offer_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )""",
        ]
        
        with self.connect() as con:
            with con.cursor() as cur:
                for stmt in statements:
                    cur.execute(stmt)

    # === Telethon Settings ===
    def save_telethon_settings(self, api_id: int, api_hash: str, phone: str, 
                              session_string: Optional[str] = None, name: Optional[str] = None) -> int:
        """Сохранить настройки Telethon (создаёт новый аккаунт)"""
        with self.connect() as con:
            with con.cursor() as cur:
                # Проверяем есть ли колонка name
                cur.execute("""
                    SELECT column_name 
                    FROM information_schema.columns 
                    WHERE table_name='telethon_settings' AND column_name='name'
                """)
                has_name_column = cur.fetchone() is not None
                
                if has_name_column:
                    cur.execute("""
                        INSERT INTO telethon_settings (api_id, api_hash, phone, session_string, is_active, name, updated_at)
                        VALUES (%s, %s, %s, %s, TRUE, %s, NOW())
                        RETURNING id
                    """, (api_id, api_hash, phone, session_string, name or phone))
                else:
                    # Старая структура - используем id=1 (single row)
                    cur.execute("""
                        INSERT INTO telethon_settings (id, api_id, api_hash, phone, session_string, is_active, updated_at)
                        VALUES (1, %s, %s, %s, %s, TRUE, NOW())
                        ON CONFLICT (id) DO UPDATE SET
                            api_id = EXCLUDED.api_id,
                            api_hash = EXCLUDED.api_hash,
                            phone = EXCLUDED.phone,
                            session_string = COALESCE(EXCLUDED.session_string, telethon_settings.session_string),
                            is_active = TRUE,
                            updated_at = NOW()
                        RETURNING id
                    """, (api_id, api_hash, phone, session_string))
                
                return cur.fetchone()["id"]

    def get_telethon_settings(self, account_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Получить настройки Telethon (первый активный или конкретный по ID)"""
        with self.connect() as con:
            with con.cursor() as cur:
                if account_id:
                    cur.execute("SELECT * FROM telethon_settings WHERE id = %s", (account_id,))
                else:
                    cur.execute("""
                        SELECT * FROM telethon_settings 
                        WHERE is_active = TRUE 
                        ORDER BY created_at ASC 
                        LIMIT 1
                    """)
                return cur.fetchone()

    def get_all_telethon_accounts(self) -> list:
        """Получить все Telethon аккаунты"""
        with self.connect() as con:
            with con.cursor() as cur:
                # Проверяем есть ли колонка name (для совместимости со старой структурой)
                cur.execute("""
                    SELECT column_name 
                    FROM information_schema.columns 
                    WHERE table_name='telethon_settings' AND column_name='name'
                """)
                has_name_column = cur.fetchone() is not None
                
                if has_name_column:
                    cur.execute("""
                        SELECT id, phone, name, is_active, created_at, updated_at
                        FROM telethon_settings 
                        ORDER BY created_at ASC
                    """)
                else:
                    # Старая структура без колонки name
                    cur.execute("""
                        SELECT id, phone, phone as name, is_active, created_at, updated_at
                        FROM telethon_settings 
                        ORDER BY created_at ASC
                    """)
                return cur.fetchall()

    def toggle_telethon_account(self, account_id: int, is_active: bool):
        """Включить/выключить Telethon аккаунт"""
        with self.connect() as con:
            with con.cursor() as cur:
                cur.execute("""
                    UPDATE telethon_settings 
                    SET is_active = %s, updated_at = NOW()
                    WHERE id = %s
                """, (is_active, account_id))

    def delete_telethon_account(self, account_id: int):
        """Удалить Telethon аккаунт"""
        with self.connect() as con:
            with con.cursor() as cur:
                cur.execute("DELETE FROM telethon_settings WHERE id = %s", (account_id,))

    def update_telethon_session(self, session_string: str, account_id: Optional[int] = None):
        """Обновить session string после авторизации"""
        with self.connect() as con:
            with con.cursor() as cur:
                if account_id:
                    cur.execute("""
                        UPDATE telethon_settings 
                        SET session_string = %s, is_active = TRUE, updated_at = NOW()
                        WHERE id = %s
                    """, (session_string, account_id))
                else:
                    cur.execute("""
                        UPDATE telethon_settings 
                        SET session_string = %s, is_active = TRUE, updated_at = NOW()
                        WHERE is_active = TRUE
                        ORDER BY created_at ASC
                        LIMIT 1
                    """, (session_string,))

    # === Business Connections ===
    def save_business_connection(self, connection_id: str, user_id: int, username: str = None, 
                                 first_name: str = None, last_name: str = None):
        """Сохранить бизнес-соединение"""
        with self.connect() as con:
            with con.cursor() as cur:
                cur.execute("""
                    INSERT INTO business_connections 
                    (connection_id, user_id, username, first_name, last_name, is_active, updated_at)
                    VALUES (%s, %s, %s, %s, %s, TRUE, NOW())
                    ON CONFLICT (connection_id) DO UPDATE SET
                        user_id = EXCLUDED.user_id,
                        username = EXCLUDED.username,
                        first_name = EXCLUDED.first_name,
                        last_name = EXCLUDED.last_name,
                        is_active = TRUE,
                        updated_at = NOW()
                """, (connection_id, user_id, username, first_name, last_name))

    def get_active_business_connection(self) -> Optional[Dict[str, Any]]:
        """Получить активное бизнес-соединение"""
        with self.connect() as con:
            with con.cursor() as cur:
                cur.execute("""
                    SELECT * FROM business_connections 
                    WHERE is_active = TRUE 
                    ORDER BY updated_at DESC 
                    LIMIT 1
                """)
                return cur.fetchone()

    # === Offer Keys ===
    def create_offer_key(self, key_code: str, seller_id: int, gift_name: str, gift_number: int,
                        gift_url: str, amount: float, currency: str, locale: str = "ru") -> str:
        """Создать ключ для оффера"""
        with self.connect() as con:
            with con.cursor() as cur:
                cur.execute("""
                    INSERT INTO offer_keys 
                    (key_code, seller_id, gift_name, gift_number, gift_url, amount, currency, locale)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING key_code
                """, (key_code, seller_id, gift_name, gift_number, gift_url, amount, currency, locale))
                return cur.fetchone()["key_code"]

    def get_offer_key(self, key_code: str) -> Optional[Dict[str, Any]]:
        """Получить данные ключа оффера"""
        with self.connect() as con:
            with con.cursor() as cur:
                cur.execute("SELECT * FROM offer_keys WHERE key_code = %s", (key_code,))
                return cur.fetchone()

    def mark_key_used(self, key_code: str, used_by_user_id: int):
        """Отметить ключ как использованный"""
        with self.connect() as con:
            with con.cursor() as cur:
                cur.execute("""
                    UPDATE offer_keys 
                    SET used = TRUE, used_by_user_id = %s, used_at = NOW()
                    WHERE key_code = %s
                """, (used_by_user_id, key_code))

    # === Gift Offers ===
    def create_offer(self, seller_id: int, buyer_id: int, gift_name: str, gift_number: int,
                    gift_url: str, amount: float, currency: str, expires_at: datetime,
                    business_connection_id: str = None, seller_username: str = None,
                    buyer_username: str = None, locale: str = "ru") -> int:
        """Создать оффер"""
        with self.connect() as con:
            with con.cursor() as cur:
                cur.execute("""
                    INSERT INTO gift_offers 
                    (seller_id, seller_username, buyer_id, buyer_username, gift_name, gift_number,
                     gift_url, amount, currency, locale, expires_at, business_connection_id, status)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'pending')
                    RETURNING id
                """, (seller_id, seller_username, buyer_id, buyer_username, gift_name, gift_number,
                      gift_url, amount, currency, locale, expires_at, business_connection_id))
                return cur.fetchone()["id"]

    def update_offer_message(self, offer_id: int, message_chat_id: int, message_id: int):
        """Обновить ID сообщения оффера"""
        with self.connect() as con:
            with con.cursor() as cur:
                cur.execute("""
                    UPDATE gift_offers 
                    SET message_chat_id = %s, message_id = %s
                    WHERE id = %s
                """, (message_chat_id, message_id, offer_id))
    
    def set_offer_message(self, offer_id: int, message_chat_id: int, message_id: int):
        """Обновить ID сообщения оффера (алиас для совместимости с основным ботом)"""
        return self.update_offer_message(offer_id, message_chat_id, message_id)

    def get_offer(self, offer_id: int) -> Optional[Dict[str, Any]]:
        """Получить оффер по ID"""
        with self.connect() as con:
            with con.cursor() as cur:
                cur.execute("SELECT * FROM gift_offers WHERE id = %s", (offer_id,))
                return cur.fetchone()

    def update_offer_status(self, offer_id: int, status: str, transfer_url: str = None):
        """Обновить статус оффера"""
        with self.connect() as con:
            with con.cursor() as cur:
                if status == "accepted":
                    cur.execute("""
                        UPDATE gift_offers 
                        SET status = %s, accepted_at = NOW(), transfer_url = %s
                        WHERE id = %s
                    """, (status, transfer_url, offer_id))
                else:
                    cur.execute("""
                        UPDATE gift_offers 
                        SET status = %s
                        WHERE id = %s
                    """, (status, offer_id))

    # === Message Queue ===
    def add_to_queue(self, user_id: int, username: str = None, first_name: str = None, 
                    message_text: str = None) -> int:
        """Добавить сообщение в очередь обработки"""
        with self.connect() as con:
            with con.cursor() as cur:
                cur.execute("""
                    INSERT INTO message_queue 
                    (user_id, username, first_name, message_text, status)
                    VALUES (%s, %s, %s, %s, 'pending')
                    RETURNING id
                """, (user_id, username, first_name, message_text))
                return cur.fetchone()["id"]

    def get_next_in_queue(self) -> Optional[Dict[str, Any]]:
        """Получить следующее сообщение из очереди и сразу пометить как processing"""
        with self.connect() as con:
            with con.cursor() as cur:
                # Используем SELECT FOR UPDATE SKIP LOCKED для атомарного получения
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
                return cur.fetchone()

    def update_queue_item(self, queue_id: int, status: str, nft_count: int = None, 
                         selected_nft_url: str = None, offer_key: str = None):
        """Обновить элемент очереди"""
        with self.connect() as con:
            with con.cursor() as cur:
                cur.execute("""
                    UPDATE message_queue 
                    SET status = %s, nft_count = %s, selected_nft_url = %s, 
                        offer_key = %s, processed_at = NOW()
                    WHERE id = %s
                """, (status, nft_count, selected_nft_url, offer_key, queue_id))

    def mark_queue_processed(self, queue_id: int):
        """Отметить элемент очереди как обработанный"""
        with self.connect() as con:
            with con.cursor() as cur:
                cur.execute("""
                    UPDATE message_queue 
                    SET status = 'processed', processed_at = NOW()
                    WHERE id = %s
                """, (queue_id,))

    def get_queue_item(self, queue_id: int) -> Optional[Dict[str, Any]]:
        """Получить элемент очереди по ID"""
        with self.connect() as con:
            with con.cursor() as cur:
                cur.execute("SELECT * FROM message_queue WHERE id = %s", (queue_id,))
                return cur.fetchone()

    # === Global Transfer Profile ===
    def set_global_transfer_profile(self, username: str = None):
        """Установить глобальный профиль для кнопки Transfer"""
        with self.connect() as con:
            with con.cursor() as cur:
                cur.execute("""
                    INSERT INTO offer_settings (key, value)
                    VALUES ('global_transfer_username', %s)
                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                """, (username or "",))

    def get_global_transfer_profile(self) -> Optional[str]:
        """Получить глобальный профиль для кнопки Transfer"""
        with self.connect() as con:
            with con.cursor() as cur:
                cur.execute("""
                    SELECT value FROM offer_settings 
                    WHERE key = 'global_transfer_username'
                """)
                result = cur.fetchone()
                return result["value"] if result and result["value"] else None
