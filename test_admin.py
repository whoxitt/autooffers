"""
Тест команды /admin
"""
from config import load_config
from database import Database

config = load_config()
db = Database(config.database_url)

print("=" * 50)
print("ТЕСТ КОМАНДЫ /ADMIN")
print("=" * 50)

# Проверка 1: get_all_telethon_accounts()
print("\n1. Проверка get_all_telethon_accounts()...")
try:
    accounts = db.get_all_telethon_accounts()
    print(f"✅ Работает! Найдено аккаунтов: {len(accounts)}")
    for acc in accounts:
        print(f"   - ID: {acc['id']}, Phone: {acc['phone']}, Active: {acc['is_active']}")
except Exception as e:
    print(f"❌ ОШИБКА: {e}")

# Проверка 2: get_active_business_connection()
print("\n2. Проверка get_active_business_connection()...")
try:
    bc = db.get_active_business_connection()
    if bc:
        print(f"✅ Работает! Найдено: {bc['first_name']} (@{bc['username']})")
    else:
        print("⚠️ Business connection не найден")
except Exception as e:
    print(f"❌ ОШИБКА: {e}")

# Проверка 3: get_global_transfer_profile()
print("\n3. Проверка get_global_transfer_profile()...")
try:
    profile = db.get_global_transfer_profile()
    print(f"✅ Работает! Профиль: {profile or 'не установлен'}")
except Exception as e:
    print(f"❌ ОШИБКА: {e}")

print("\n" + "=" * 50)
print("ТЕСТ ЗАВЕРШЁН")
print("=" * 50)

db.close()
