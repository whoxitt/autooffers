"""
Миграция: telethon_settings - поддержка нескольких аккаунтов

Удаляет ограничение single_row и добавляет поддержку нескольких Telethon аккаунтов
"""
import psycopg2
from config import load_config

config = load_config()

def migrate():
    conn = psycopg2.connect(config.database_url)
    cur = conn.cursor()
    
    try:
        print("Starting migration: telethon_settings multi-account support...")
        
        # 1. Создаём новую таблицу
        cur.execute("""
            CREATE TABLE IF NOT EXISTS telethon_settings_new (
                id BIGSERIAL PRIMARY KEY,
                api_id INTEGER NOT NULL,
                api_hash TEXT NOT NULL,
                phone TEXT NOT NULL,
                session_string TEXT,
                is_active BOOLEAN DEFAULT TRUE,
                name TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        
        # 2. Копируем данные из старой таблицы (если есть)
        cur.execute("""
            INSERT INTO telethon_settings_new (api_id, api_hash, phone, session_string, is_active, name, created_at, updated_at)
            SELECT api_id, api_hash, phone, session_string, is_active, phone, created_at, updated_at
            FROM telethon_settings
            WHERE api_id IS NOT NULL
            ON CONFLICT DO NOTHING
        """)
        
        # 3. Удаляем старую таблицу
        cur.execute("DROP TABLE IF EXISTS telethon_settings CASCADE")
        
        # 4. Переименовываем новую
        cur.execute("ALTER TABLE telethon_settings_new RENAME TO telethon_settings")
        
        # 5. Создаём индекс
        cur.execute("CREATE INDEX IF NOT EXISTS idx_telethon_active ON telethon_settings(is_active)")
        
        conn.commit()
        print("✅ Migration completed successfully!")
        
    except Exception as e:
        conn.rollback()
        print(f"❌ Migration failed: {e}")
        raise
    finally:
        cur.close()
        conn.close()

if __name__ == "__main__":
    migrate()
