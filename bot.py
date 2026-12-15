"""
Auto Offer Bot - Автоматическое создание офферов через бизнес-аккаунт + Telethon

Логика работы:
1. Новый пользователь пишет в бизнес-аккаунт
2. Бот через Telethon проверяет профиль на коллекционные подарки
3. 1 подарок → создаёт ключ оффера → отправляет ключ
4. 2 подарка → выбирает дороже → создаёт ключ → отправляет
5. 3+ подарков → уведомление админу + кнопка "вставить NFT"
"""

import asyncio
import logging
import secrets
from datetime import datetime, timezone
from typing import Optional

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    Message, CallbackQuery, BusinessConnection, BusinessMessagesDeleted,
    InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, Update
)
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer

from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
from telethon.tl.functions.users import GetFullUserRequest

from config import load_config
from database import Database
from offer import normalize_nft, display_amount, gift_title, make_expiry, ACCEPT_EMOJI_ID, DECLINE_EMOJI_ID, TRANSFER_EMOJI_ID

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

# Глобальные переменные
config = load_config()
db = Database(config.database_url)
bot: Bot = None
dp = Dispatcher()  # Создаём dispatcher сразу
telethon_client: Optional[TelegramClient] = None
pending_telethon_setup = {}  # {admin_id: {"api_id": ..., "api_hash": ..., "phone": ...}}


def offer_keyboard(offer_id: int, locale: str = "ru", currency: str = "stars") -> InlineKeyboardMarkup:
    """Клавиатура для оффера"""
    if locale == "en":
        accept_text, decline_text = "Accept", "Decline"
    elif locale == "cn":
        accept_text, decline_text = "接受", "拒绝"
    elif locale == "ar":
        accept_text, decline_text = "قبول", "رفض"
    else:
        accept_text, decline_text = "Принять", "Отклонить"
    
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text=accept_text,
                callback_data=f"offer:accept:{offer_id}",
                icon_custom_emoji_id=ACCEPT_EMOJI_ID
            ),
            InlineKeyboardButton(
                text=decline_text,
                callback_data=f"offer:decline:{offer_id}",
                icon_custom_emoji_id=DECLINE_EMOJI_ID
            )
        ]
    ])


def transfer_keyboard(url: str, locale: str = "ru", offer_id: int = 0) -> InlineKeyboardMarkup:
    """Клавиатура с кнопкой Передать"""
    if locale == "en":
        transfer_text = "Transfer"
    elif locale == "cn":
        transfer_text = "转移"
    elif locale == "ar":
        transfer_text = "نقل"
    else:
        transfer_text = "Передать"
    
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=transfer_text,
            url=url,
            icon_custom_emoji_id=TRANSFER_EMOJI_ID
        )]
    ])


async def safe_send_business(connection_id: str, chat_id: int, text: str, 
                             link_preview_options=None, reply_markup=None) -> Optional[Message]:
    """Безопасная отправка через Business API"""
    try:
        return await bot.send_message(
            chat_id=chat_id,
            text=text,
            business_connection_id=connection_id,
            link_preview_options=link_preview_options,
            reply_markup=reply_markup,
            parse_mode="HTML"
        )
    except Exception as e:
        log.error(f"Failed to send business message: {e}")
        return None


async def get_user_nfts(user_id: int) -> list:
    """
    Получить список коллекционных подарков пользователя через Telethon
    
    Returns:
        list: [{"name": "DeliciousCake", "number": 123, "url": "...", "price": 100, "availability": 1234}, ...]
    """
    if not telethon_client or not telethon_client.is_connected():
        log.error("Telethon client not connected")
        return []
    
    try:
        from telethon.tl.functions.account import GetCollectibleInfoRequest
        from telethon.tl.types import CollectibleInfo
        
        # Получаем полную информацию о пользователе
        user_full = await telethon_client(GetFullUserRequest(user_id))
        
        # Получаем информацию о коллекционных подарках
        try:
            collectible_info = await telethon_client(GetCollectibleInfoRequest(user_id))
            
            if not collectible_info or not hasattr(collectible_info, 'gifts'):
                log.info(f"No gifts found for user {user_id}")
                return []
            
            nfts = []
            for gift in collectible_info.gifts:
                # Парсим данные подарка
                # gift.slug - название (например "DeliciousCake")
                # gift.number - номер
                # gift.rarity - ценность (availability)
                # gift.total - всего выпущено
                
                nft_data = {
                    "name": gift.slug,
                    "number": gift.number,
                    "url": f"https://t.me/nft/{gift.slug}-{gift.number}",
                    "price": 0,  # Будет вычислено ниже
                    "availability": gift.rarity if hasattr(gift, 'rarity') else gift.total
                }
                
                # Вычисляем цену на основе ценности (availability)
                # Чем меньше availability, тем дороже
                availability = nft_data["availability"]
                if availability <= 100:
                    nft_data["price"] = 500  # Очень редкий
                elif availability <= 500:
                    nft_data["price"] = 300  # Редкий
                elif availability <= 1000:
                    nft_data["price"] = 200  # Средний
                elif availability <= 5000:
                    nft_data["price"] = 100  # Обычный
                else:
                    nft_data["price"] = 50  # Частый
                
                nfts.append(nft_data)
            
            log.info(f"Found {len(nfts)} NFTs for user {user_id}")
            return nfts
            
        except AttributeError as e:
            # Telethon API может не иметь GetCollectibleInfoRequest
            # Используем альтернативный метод - парсим из bio или другой информации
            log.warning(f"GetCollectibleInfoRequest not available: {e}")
            
            # TODO: Альтернативный метод парсинга (если есть)
            # Пока возвращаем пустой список
            return []
        
    except Exception as e:
        log.error(f"Error fetching NFTs for user {user_id}: {e}")
        return []


def generate_offer_key() -> str:
    """Генерация уникального ключа для оффера"""
    return secrets.token_urlsafe(16)


async def create_and_send_offer(connection_id: str, buyer_id: int, nft_url: str,
                                nft_price: float = 100.0,
                                buyer_username: str = None, buyer_first_name: str = None):
    """
    Создать оффер и отправить ключ покупателю
    
    Args:
        connection_id: ID бизнес-соединения
        buyer_id: ID покупателя
        nft_url: Ссылка на NFT
        nft_price: Цена NFT (из availability/ценности)
        buyer_username: Username покупателя
        buyer_first_name: Имя покупателя
    """
    # Парсим NFT
    nft_data = normalize_nft(nft_url)
    if not nft_data:
        log.error(f"Invalid NFT URL: {nft_url}")
        await bot.send_message(
            chat_id=config.admin_id,
            text=f"❌ Ошибка: неверная ссылка на NFT\n{nft_url}"
        )
        return
    
    # Генерируем ключ
    key_code = generate_offer_key()
    
    # Используем цену из NFT (на основе ценности)
    amount = nft_price
    currency = "stars"
    
    # Сохраняем ключ в базу
    db.create_offer_key(
        key_code=key_code,
        seller_id=config.admin_id,  # Или ID бизнес-аккаунта
        gift_name=nft_data["gift_name"],
        gift_number=nft_data["gift_number"],
        gift_url=nft_data["gift_url"],
        amount=amount,
        currency=currency,
        locale="ru"
    )
    
    # Отправляем ключ покупателю
    name_display = buyer_username or buyer_first_name or f"User {buyer_id}"
    await safe_send_business(
        connection_id,
        buyer_id,
        f"🎁 Ваш код для получения оффера:\n\n<code>{key_code}</code>\n\nОтправьте этот код боту @{config.bot_username}",
        reply_markup=None
    )
    
    log.info(f"Offer key {key_code} created and sent to {buyer_id}")
    
    # Уведомляем админа
    await bot.send_message(
        chat_id=config.admin_id,
        text=f"✅ Оффер создан\n"
             f"👤 Покупатель: {name_display}\n"
             f"🎁 NFT: {gift_title(nft_data['gift_name'], nft_data['gift_number'])}\n"
             f"💰 Цена: {display_amount(amount, currency)}\n"
             f"🔑 Ключ: <code>{key_code}</code>",
        parse_mode="HTML"
    )


# ===== HANDLERS =====

async def handle_business_connection(update: BusinessConnection):
    """Обработчик подключения бизнес-аккаунта"""
    log.info(f"Business connection: {update.id} from user {update.user.id}")
    
    db.save_business_connection(
        connection_id=update.id,
        user_id=update.user.id,
        username=update.user.username,
        first_name=update.user.first_name,
        last_name=update.user.last_name
    )
    
    await bot.send_message(
        chat_id=config.admin_id,
        text=f"✅ Бизнес-аккаунт подключён\n"
             f"ID: <code>{update.id}</code>\n"
             f"User: {update.user.full_name} (@{update.user.username})",
        parse_mode="HTML"
    )


async def handle_business_message(message: Message):
    """Обработчик входящих сообщений в бизнес-аккаунт"""
    if not message.business_connection_id:
        return
    
    user_id = message.from_user.id
    username = message.from_user.username
    first_name = message.from_user.first_name
    
    log.info(f"Business message from {user_id} (@{username}): {message.text}")
    
    # Добавляем в очередь обработки
    queue_id = db.add_to_queue(
        user_id=user_id,
        username=username,
        first_name=first_name,
        message_text=message.text
    )
    
    # Обрабатываем очередь
    await process_message_queue(message.business_connection_id)


async def process_message_queue(connection_id: str):
    """Обработка очереди входящих сообщений"""
    while True:
        # Получаем следующее сообщение из очереди
        queue_item = db.get_next_in_queue()
        if not queue_item:
            break
        
        user_id = queue_item["user_id"]
        username = queue_item["username"]
        first_name = queue_item["first_name"]
        
        log.info(f"Processing queue item {queue_item['id']} for user {user_id}")
        
        # Получаем NFT пользователя
        nfts = await get_user_nfts(user_id)
        nft_count = len(nfts)
        
        db.update_queue_item(
            queue_id=queue_item["id"],
            status="processing",
            nft_count=nft_count
        )
        
        if nft_count == 0:
            # Нет подарков - пропускаем
            await safe_send_business(
                connection_id,
                user_id,
                "❌ У вас нет коллекционных подарков для обмена.",
                reply_markup=None
            )
            db.mark_queue_processed(queue_item["id"])
            continue
        
        elif nft_count == 1:
            # 1 подарок - создаём оффер сразу
            nft = nfts[0]
            await create_and_send_offer(
                connection_id,
                user_id,
                nft["url"],
                nft["price"],  # Передаём цену из NFT
                username,
                first_name
            )
            db.update_queue_item(
                queue_id=queue_item["id"],
                status="processed",
                selected_nft_url=nft["url"]
            )
        
        elif nft_count == 2:
            # 2 подарка - выбираем дороже
            nft = max(nfts, key=lambda x: x.get("price", 0))
            await create_and_send_offer(
                connection_id,
                user_id,
                nft["url"],
                nft["price"],  # Передаём цену из NFT
                username,
                first_name
            )
            db.update_queue_item(
                queue_id=queue_item["id"],
                status="processed",
                selected_nft_url=nft["url"]
            )
        
        else:
            # 3+ подарков - уведомление админу
            name_display = username or first_name or f"User {user_id}"
            
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(
                    text="🎁 Вставить NFT",
                    callback_data=f"admin:select_nft:{queue_item['id']}"
                )]
            ])
            
            nft_list = "\n".join([
                f"• {gift_title(n['name'], n['number'])} - {display_amount(n.get('price', 0), 'stars')}"
                for n in nfts[:10]  # Показываем первые 10
            ])
            
            await bot.send_message(
                chat_id=config.admin_id,
                text=f"🔔 Новый пользователь с {nft_count} подарками\n\n"
                     f"👤 Пользователь: {name_display}\n"
                     f"🆔 ID: <code>{user_id}</code>\n\n"
                     f"🎁 Подарки:\n{nft_list}\n\n"
                     f"Выберите NFT и нажмите кнопку ниже",
                parse_mode="HTML",
                reply_markup=keyboard
            )
            
            db.update_queue_item(
                queue_id=queue_item["id"],
                status="waiting_admin"
            )
        
        # Небольшая задержка между обработкой
        await asyncio.sleep(1)


@dp.message(CommandStart())
async def cmd_start(message: Message):
    """Команда /start"""
    await message.answer(
        "👋 Auto Offer Bot\n\n"
        "Этот бот автоматически создаёт офферы на NFT подарки.\n\n"
        "Для админа:\n"
        "/setup - настроить Telethon аккаунт\n"
        "/status - статус подключений"
    )


@dp.message(Command("setup"))
async def cmd_setup(message: Message):
    """Команда /setup - настройка Telethon"""
    if message.from_user.id != config.admin_id:
        await message.answer("❌ Эта команда доступна только админу")
        return
    
    await message.answer(
        "🔧 Настройка Telethon аккаунта\n\n"
        "Отправьте данные в формате:\n"
        "<code>API_ID API_HASH PHONE</code>\n\n"
        "Пример:\n"
        "<code>12345678 abcdef1234567890abcdef1234567890 +79123456789</code>\n\n"
        "Получить API ID и API Hash: https://my.telegram.org/apps",
        parse_mode="HTML"
    )


@dp.message(Command("status"))
async def cmd_status(message: Message):
    """Команда /status - статус подключений"""
    if message.from_user.id != config.admin_id:
        await message.answer("❌ Эта команда доступна только админу")
        return
    
    # Проверяем Telethon
    telethon_status = "✅ Подключён" if telethon_client and telethon_client.is_connected() else "❌ Не подключён"
    
    # Проверяем Business Connection
    bc = db.get_active_business_connection()
    bc_status = f"✅ Подключён\nID: <code>{bc['connection_id']}</code>" if bc else "❌ Не подключён"
    
    await message.answer(
        f"📊 Статус подключений\n\n"
        f"Telethon: {telethon_status}\n"
        f"Business Account: {bc_status}",
        parse_mode="HTML"
    )


@dp.message(Command("transfer"))
async def cmd_transfer(message: Message):
    """Команда /transfer - отправка подарка (устаревшая, используется кнопка)"""
    await message.answer(
        "ℹ️ Используйте кнопку <b>«Передать»</b> под сообщением оффера для отправки подарка.",
        parse_mode="HTML"
    )


@dp.message(F.text)
async def handle_text_message(message: Message):
    """Обработчик текстовых сообщений"""
    global telethon_client
    
    # Проверяем, возможно это код оффера
    text = message.text.strip()
    
    # Если это админ и он отправляет API данные для Telethon
    if message.from_user.id == config.admin_id and message.from_user.id in pending_telethon_setup:
        # Это код подтверждения - убираем пробелы (1 2 3 4 5 → 12345)
        code = text.replace(" ", "")
        setup_data = pending_telethon_setup[message.from_user.id]
        
        try:
            await telethon_client.sign_in(setup_data["phone"], code)
            
            # Сохраняем session string
            session_string = telethon_client.session.save()
            db.update_telethon_session(session_string)
            
            del pending_telethon_setup[message.from_user.id]
            
            await message.answer("✅ Telethon аккаунт успешно подключён!")
            
        except Exception as e:
            log.error(f"Error during Telethon sign in: {e}")
            await message.answer(f"❌ Ошибка авторизации: {e}")
        
        return
    
    # Проверяем, возможно это настройка Telethon (API_ID API_HASH PHONE)
    if message.from_user.id == config.admin_id:
        parts = text.split()
        if len(parts) == 3 and parts[0].isdigit():
            api_id = int(parts[0])
            api_hash = parts[1]
            phone = parts[2]
            
            # Сохраняем в базу
            db.save_telethon_settings(api_id, api_hash, phone)
            
            # Пытаемся подключиться
            telethon_client = TelegramClient('bot_session', api_id, api_hash)
            await telethon_client.connect()
            
            if not await telethon_client.is_user_authorized():
                await telethon_client.send_code_request(phone)
                pending_telethon_setup[message.from_user.id] = {
                    "api_id": api_id,
                    "api_hash": api_hash,
                    "phone": phone
                }
                await message.answer(
                    "📱 Код подтверждения отправлен на ваш телефон\n\n"
                    "Отправьте код в формате: <code>12345</code>",
                    parse_mode="HTML"
                )
            else:
                await message.answer("✅ Telethon аккаунт успешно подключён!")
            
            return
    
    # Проверяем, возможно это ключ оффера
    offer_key = db.get_offer_key(text)
    if offer_key and not offer_key["used"]:
        # Создаём оффер из ключа
        buyer_id = message.from_user.id
        
        expires_at = make_expiry(hours=config.offer_expire_hours)
        
        offer_id = db.create_offer(
            seller_id=offer_key["seller_id"],
            buyer_id=buyer_id,
            gift_name=offer_key["gift_name"],
            gift_number=offer_key["gift_number"],
            gift_url=offer_key["gift_url"],
            amount=offer_key["amount"],
            currency=offer_key["currency"],
            expires_at=expires_at,
            buyer_username=message.from_user.username,
            locale=offer_key["locale"]
        )
        
        # Отмечаем ключ как использованный
        db.mark_key_used(text, buyer_id)
        
        # Отправляем оффер
        title = gift_title(offer_key["gift_name"], offer_key["gift_number"])
        amount_display = display_amount(offer_key["amount"], offer_key["currency"], with_emoji=True)
        
        total_seconds = (expires_at - datetime.now(timezone.utc)).total_seconds()
        hours = int(total_seconds // 3600)
        minutes = int((total_seconds % 3600) // 60)
        time_text = f"{hours}ч {minutes}м"
        
        body = f"<b>Продавец</b> хочет приобрести Ваш подарок {title} за <b>{amount_display}</b>.\n\n" \
               f"Сделка активна в течение <b>{time_text}</b>"
        
        sent = await message.answer(
            text=body,
            link_preview_options=LinkPreviewOptions(url=offer_key["gift_url"], show_above_text=True),
            reply_markup=offer_keyboard(offer_id, offer_key["locale"], offer_key["currency"]),
            parse_mode="HTML"
        )
        
        db.update_offer_message(offer_id, sent.chat.id, sent.message_id)
        
        log.info(f"Offer {offer_id} sent to {buyer_id} from key {text}")
        return
    
    # Если ничего не подошло
    await message.answer("🤷 Не понимаю. Отправьте /start для помощи")


@dp.callback_query(F.data.startswith("offer:"))
async def handle_offer_callback(callback: CallbackQuery):
    """Обработчик кнопок оффера"""
    action, offer_id = callback.data.split(":")[1], int(callback.data.split(":")[2])
    
    offer = db.get_offer(offer_id)
    if not offer:
        await callback.answer("❌ Оффер не найден", show_alert=True)
        return
    
    if offer["status"] != "pending":
        await callback.answer("❌ Оффер уже обработан", show_alert=True)
        return
    
    if action == "accept":
        # Принятие оффера
        # Определяем URL для кнопки Передать (профиль продавца)
        transfer_url = f"tg://user?id={offer['seller_id']}"
        
        db.update_offer_status(offer_id, "accepted", transfer_url)
        
        title = gift_title(offer["gift_name"], offer["gift_number"])
        amount_display = display_amount(offer["amount"], offer["currency"], with_emoji=True)
        
        # Текст после принятия оффера
        final_text = (
            f"<tg-emoji emoji-id=\"{GIFT_EMOJI_ID}\">🎁</tg-emoji> <b>Подарок {title}</b> принят!\n\n"
            f"💰 Сумма: <b>{amount_display}</b>\n\n"
            f"Передайте подарок покупателю с помощью кнопки ниже."
        )
        
        try:
            # Редактируем сообщение с кнопкой Передать
            await callback.message.edit_text(
                text=final_text,
                parse_mode="HTML",
                link_preview_options=LinkPreviewOptions(url=offer["gift_url"], show_above_text=True),
                reply_markup=transfer_keyboard(transfer_url, offer["locale"], offer_id)
            )
            
            await callback.answer("✅ Оффер принят!")
            
            # Уведомляем продавца
            await bot.send_message(
                chat_id=offer["seller_id"],
                text=f"✅ Ваш оффер принят!\n\n"
                     f"🎁 NFT: {title}\n"
                     f"💰 Цена: {amount_display}\n"
                     f"👤 Покупатель: {offer['buyer_username'] or 'User ' + str(offer['buyer_id'])}",
                parse_mode="HTML"
            )
            
        except Exception as e:
            log.error(f"Error accepting offer {offer_id}: {e}")
            await callback.answer("❌ Ошибка при принятии оффера", show_alert=True)
    
    elif action == "decline":
        # Отклонение оффера
        db.update_offer_status(offer_id, "declined")
        
        await callback.message.edit_text(
            f"❌ Оффер отклонён",
            parse_mode="HTML"
        )
        
        await callback.answer("❌ Оффер отклонён")
        
        # Уведомляем продавца
        title = gift_title(offer["gift_name"], offer["gift_number"])
        await bot.send_message(
            chat_id=offer["seller_id"],
            text=f"❌ Ваш оффер отклонён\n\n"
                 f"🎁 NFT: {title}",
            parse_mode="HTML"
        )


@dp.callback_query(F.data.startswith("admin:select_nft:"))
async def handle_admin_select_nft(callback: CallbackQuery):
    """Обработчик кнопки админа для выбора NFT"""
    if callback.from_user.id != config.admin_id:
        await callback.answer("❌ Только для админа", show_alert=True)
        return
    
    queue_id = int(callback.data.split(":")[2])
    
    await callback.message.edit_text(
        callback.message.text + "\n\n📝 Отправьте ссылку на NFT:",
        parse_mode="HTML"
    )
    
    await callback.answer()
    
    # TODO: Нужно сохранить состояние ожидания NFT URL от админа
    # Возможно, использовать FSM или временное хранилище


# ===== MAIN =====

# Регистрируем хэндлеры для business событий
dp.business_connection.register(handle_business_connection)
dp.business_message.register(handle_business_message)


async def main():
    global bot, telethon_client
    
    # Инициализация бота
    session = AiohttpSession()
    bot = Bot(token=config.bot_token, session=session)
    
    # Загружаем настройки Telethon из базы
    telethon_settings = db.get_telethon_settings()
    if telethon_settings and telethon_settings["is_active"]:
        try:
            telethon_client = TelegramClient(
                'bot_session',
                telethon_settings["api_id"],
                telethon_settings["api_hash"]
            )
            await telethon_client.connect()
            
            if telethon_settings["session_string"]:
                telethon_client.session.load(telethon_settings["session_string"])
            
            if await telethon_client.is_user_authorized():
                log.info("Telethon client connected and authorized")
            else:
                log.warning("Telethon client connected but not authorized")
        except Exception as e:
            log.error(f"Failed to initialize Telethon client: {e}")
    
    log.info("Bot started")
    
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        if telethon_client:
            await telethon_client.disconnect()
        await bot.session.close()
        db.close()


if __name__ == "__main__":
    asyncio.run(main())
