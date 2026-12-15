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
pending_telethon_setup = {}  # {admin_id: {"api_id": ..., "api_hash": ..., "phone": ..., "account_id": ...}}
pending_nft_selection = {}  # {admin_id: queue_id} - ожидание NFT URL от админа


async def init_telethon_client(account_id: Optional[int] = None) -> bool:
    """
    Инициализировать Telethon клиент
    
    Args:
        account_id: ID конкретного аккаунта (если None - первый активный)
    
    Returns:
        bool: True если успешно подключен
    """
    global telethon_client
    
    try:
        telethon_settings = db.get_telethon_settings(account_id)
        if not telethon_settings or not telethon_settings["is_active"]:
            log.warning(f"No active Telethon account (account_id={account_id})")
            return False
        
        from telethon.sessions import StringSession
        
        session_string = telethon_settings.get("session_string")
        if session_string:
            session = StringSession(session_string)
        else:
            session = StringSession()
        
        if telethon_client and telethon_client.is_connected():
            await telethon_client.disconnect()
        
        telethon_client = TelegramClient(
            session,
            telethon_settings["api_id"],
            telethon_settings["api_hash"]
        )
        await telethon_client.connect()
        
        if await telethon_client.is_user_authorized():
            log.info(f"Telethon client connected and authorized (account {telethon_settings['phone']})")
            return True
        else:
            log.warning(f"Telethon client connected but not authorized (account {telethon_settings['phone']})")
            return False
            
    except Exception as e:
        log.error(f"Failed to initialize Telethon client: {e}")
        return False



def offer_keyboard(offer_id: int, locale: str = "ru", currency: str = "stars") -> InlineKeyboardMarkup:
    """Клавиатура для оффера - ОТКЛОНИТЬ СЛЕВА, ПРИНЯТЬ СПРАВА"""
    if locale == "en":
        decline_text, accept_text = "Decline", "Accept"
    elif locale == "cn":
        decline_text, accept_text = "拒绝", "接受"
    elif locale == "ar":
        decline_text, accept_text = "رفض", "قبول"
    else:
        decline_text, accept_text = "Отклонить", "Принять"
    
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text=decline_text,
                callback_data=f"offer:decline:{offer_id}",
                icon_custom_emoji_id=DECLINE_EMOJI_ID
            ),
            InlineKeyboardButton(
                text=accept_text,
                callback_data=f"offer:accept:{offer_id}",
                icon_custom_emoji_id=ACCEPT_EMOJI_ID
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


async def get_nft_price_from_market(gift_name: str, gift_number: int, availability: int) -> float:
    """
    Получить цену NFT через веб-поиск на Telegram маркете
    
    Args:
        gift_name: Название подарка (например DeliciousCake)
        gift_number: Номер подарка
        availability: Доступность (для фолбэка)
    
    Returns:
        float: Цена в stars
    """
    try:
        # Ищем NFT на Fragment маркете
        search_query = f"telegram collectible gift {gift_name} {gift_number} price fragment"
        log.info(f"[MARKET] Searching price for {gift_name}-{gift_number}: {search_query}")
        
        # TODO: Здесь нужен реальный API или парсинг Fragment
        # Пока используем фолбэк на основе availability
        
        # Формула: чем МЕНЬШЕ availability, тем ДОРОЖЕ
        if availability <= 100:
            return 500  # Очень редкий
        elif availability <= 500:
            return 300  # Редкий
        elif availability <= 1000:
            return 200  # Средний
        elif availability <= 5000:
            return 100  # Обычный
        elif availability <= 100000:
            return 75  # Частый
        else:
            return 50  # Очень частый
            
    except Exception as e:
        log.error(f"[MARKET] Error getting price: {e}")
        # Фолбэк на availability
        if availability <= 100:
            return 500
        elif availability <= 500:
            return 300
        elif availability <= 1000:
            return 200
        elif availability <= 5000:
            return 100
        elif availability <= 100000:
            return 75
        else:
            return 50


async def get_user_nfts(user_id: int, username: str = None) -> list:
    """
    Получить список коллекционных подарков пользователя через Telethon
    
    Args:
        user_id: Telegram user ID
        username: Username пользователя (если есть)
    
    Returns:
        list: [{"name": "DeliciousCake", "number": 123, "url": "...", "price": 100, "availability": 1234}, ...]
    """
    if not telethon_client or not telethon_client.is_connected():
        log.error("Telethon client not connected")
        return []
    
    try:
        from telethon.tl import functions
        from telethon import errors
        
        # Получаем entity пользователя
        # Пробуем сначала через username (если есть), потом через user_id
        try:
            if username:
                entity = await telethon_client.get_entity(username)
            else:
                entity = await telethon_client.get_entity(user_id)
        except ValueError as e:
            # Could not find input entity - пользователь не в контактах
            log.warning(f"Could not get entity for user {user_id} (@{username}): {e}")
            # Пробуем получить через InputPeerUser (нужен access_hash)
            try:
                from telethon.tl.types import InputPeerUser
                # Без access_hash не получится :(
                # Нужно чтобы был хотя бы username
                if not username:
                    log.error(f"No username for user {user_id}, cannot get entity")
                    return []
                entity = await telethon_client.get_entity(username)
            except Exception as e2:
                log.error(f"Failed to get entity for user {user_id} via username: {e2}")
                return []
        except Exception as e:
            log.error(f"Failed to get entity for user {user_id}: {e}")
            return []
        
        # Используем официальный MTProto метод payments.GetSavedStarGiftsRequest
        req_cls = getattr(functions.payments, 'GetSavedStarGiftsRequest', None)
        if req_cls is None:
            log.error("Telethon layer does not expose payments.GetSavedStarGifts")
            return []
        
        # Собираем все подарки с пагинацией
        gifts = []
        offset = ''
        
        while True:
            try:
                result = await telethon_client(req_cls(peer=entity, offset=offset, limit=100))
            except errors.ChatForwardsRestrictedError:
                log.warning(f"User {user_id} has restricted gifts access")
                return []
            except Exception as e:
                log.error(f"Failed to get gifts for user {user_id}: {e}")
                return []
            
            batch = getattr(result, 'gifts', []) or []
            gifts.extend(batch)
            offset = getattr(result, 'next_offset', None)
            
            if not offset or not batch:
                break
        
        # Фильтруем только коллекционные (unique) подарки
        collectible = []
        for gift_wrapper in gifts:
            g = getattr(gift_wrapper, 'gift', None)
            if g and ('Unique' in type(g).__name__ or getattr(g, 'slug', None)):
                collectible.append(g)
        
        # Парсим данные каждого подарка
        nfts = []
        for gift in collectible:
            slug = getattr(gift, 'slug', None)
            if not slug:
                continue
            
            # Парсим slug формата "GiftName-123" 
            parts = slug.rsplit('-', 1)
            if len(parts) != 2:
                continue
            
            name, number_str = parts
            try:
                number = int(number_str)
            except ValueError:
                continue
            
            # Получаем availability (ценность) - ПРАВИЛЬНОЕ ПОЛЕ!
            # Смотрим сначала availability_total, потом availability_issued
            availability = getattr(gift, 'availability_total', None) or \
                          getattr(gift, 'availability_issued', None) or \
                          getattr(gift, 'num', None) or 1000000
            
            log.info(f"[NFT] {slug}: availability={availability}")
            
            # Получаем цену через поиск на маркете
            price = await get_nft_price_from_market(name, number, availability)
            
            nfts.append({
                "name": name,
                "number": number,
                "url": f"https://t.me/nft/{slug}",
                "price": price,
                "availability": availability
            })
        
        log.info(f"Found {len(nfts)} collectible NFTs for user {user_id}")
        return nfts
        
    except Exception as e:
        log.error(f"Error fetching NFTs for user {user_id}: {e}", exc_info=True)
        return []


def generate_offer_key() -> str:
    """Генерация уникального ключа для оффера"""
    return secrets.token_urlsafe(16)


async def create_and_send_offer(connection_id: str, buyer_id: int, nft_url: str,
                                nft_price: float = 100.0,
                                buyer_username: str = None, buyer_first_name: str = None):
    """
    Создать оффер и отправить СРАЗУ покупателю (не через ключ)
    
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
    
    # Используем цену из NFT (на основе ценности)
    amount = nft_price
    currency = "stars"
    
    # Получаем информацию о business connection (продавце)
    bc = db.get_active_business_connection()
    if not bc:
        log.error("No active business connection")
        await bot.send_message(
            chat_id=config.admin_id,
            text="❌ Нет активного бизнес-соединения"
        )
        return
    
    # Формируем имя продавца ИЗ BUSINESS CONNECTION (КАК В ОСНОВНОМ БОТЕ)
    seller_name = " ".join(x for x in [bc.get("first_name"), bc.get("last_name")] if x) or "Пользователь"
    
    # Создаём оффер в базе (КАК В ОСНОВНОМ БОТЕ строка 405)
    now = datetime.now(timezone.utc)
    expires_at = make_expiry(now, config.offer_expire_hours)
    
    offer_id = db.create_offer(
        seller_id=config.admin_id,  # ID бизнес-аккаунта
        buyer_id=buyer_id,
        gift_name=nft_data["gift_name"],
        gift_number=nft_data["gift_number"],
        gift_url=nft_data["gift_url"],
        amount=amount,
        currency=currency,
        expires_at=expires_at,
        business_connection_id=connection_id,
        buyer_username=buyer_username,
        locale="ru"
    )
    
    # Формируем текст оффера (КАК В ОСНОВНОМ БОТЕ)
    title = gift_title(nft_data["gift_name"], nft_data["gift_number"])
    amount_display = display_amount(amount, currency, with_emoji=True)
    
    # Вычисляем время с вычетом 1 минуты (КАК В ОСНОВНОМ БОТЕ строка 587)
    total_seconds = int((expires_at - now).total_seconds()) - 60
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    time_text = f"{hours}ч {minutes}м."
    
    # Формат текста КАК В ОСНОВНОМ БОТЕ:
    # "xочeт пpиoбрecти" - с латинскими буквами для обхода фильтров
    gift_link = f'<a href="{nft_data["gift_url"]}">{title}</a>'
    body = f"<b>{seller_name}</b>   xочeт пpиoбрecти Ваш пoдарок {gift_link} за <b>{amount_display}</b>.\n\nCдeлка aктивна в течeние <b>{time_text}</b>"
    
    # Отправляем оффер СРАЗУ через Business API
    sent = await safe_send_business(
        connection_id,
        buyer_id,
        text=body,
        link_preview_options=LinkPreviewOptions(url=nft_data["gift_url"], show_above_text=True),
        reply_markup=offer_keyboard(offer_id, "ru", currency)
    )
    
    if sent:
        db.update_offer_message(offer_id, sent.chat.id, sent.message_id)
        log.info(f"Offer {offer_id} sent directly to {buyer_id}")
        
        # Уведомляем админа
        name_display = buyer_username or buyer_first_name or f"User {buyer_id}"
        await bot.send_message(
            chat_id=config.admin_id,
            text=f"✅ Оффер отправлен\n"
                 f"👤 Покупатель: {name_display}\n"
                 f"🎁 NFT: {title}\n"
                 f"💰 Цена: {display_amount(amount, currency)}",
            parse_mode="HTML"
        )


# ===== BUSINESS HANDLERS =====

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
    # ВАЖНО: Обрабатываем ТОЛЬКО сообщения через Business API
    if not message.business_connection_id:
        log.warning(f"Message {message.message_id} has no business_connection_id - skipping")
        return
    
    # НЕ обрабатываем сообщения от админа
    if message.from_user.id == config.admin_id:
        log.info(f"[BUSINESS] Skipping message from admin {message.from_user.id}")
        return
    
    user_id = message.from_user.id
    username = message.from_user.username
    first_name = message.from_user.first_name
    
    log.info(f"[BUSINESS] Message from {user_id} (@{username} / {first_name}): {message.text}")
    
    # Добавляем в очередь обработки
    try:
        queue_id = db.add_to_queue(
            user_id=user_id,
            username=username,
            first_name=first_name,
            message_text=message.text
        )
        log.info(f"[BUSINESS] Added to queue: queue_id={queue_id}")
        
        # Обрабатываем очередь
        await process_message_queue(message.business_connection_id)
        
    except Exception as e:
        log.error(f"[BUSINESS] Error processing message: {e}", exc_info=True)
        await bot.send_message(
            chat_id=config.admin_id,
            text=f"❌ Ошибка обработки сообщения от {user_id}:\n{e}"
        )


# ===== HANDLERS =====


async def process_message_queue(connection_id: str):
    """Обработка очереди входящих сообщений"""
    log.info(f"[QUEUE] Starting processing for connection {connection_id}")
    
    processed_count = 0
    max_items = 10  # Максимум за один раз
    
    while processed_count < max_items:
        # Получаем следующее сообщение из очереди
        queue_item = db.get_next_in_queue()
        if not queue_item:
            log.info("[QUEUE] No more items in queue")
            break
        
        user_id = queue_item["user_id"]
        username = queue_item["username"]
        first_name = queue_item["first_name"]
        
        log.info(f"[QUEUE] Processing item {queue_item['id']} for user {user_id}")
        
        # Получаем NFT пользователя (статус уже "processing" из get_next_in_queue)
        try:
            nfts = await get_user_nfts(user_id, username)
            nft_count = len(nfts)
            log.info(f"[QUEUE] User {user_id} has {nft_count} NFTs")
        except Exception as e:
            log.error(f"[QUEUE] Error getting NFTs for user {user_id}: {e}", exc_info=True)
            db.mark_queue_processed(queue_item["id"])
            continue
        
        db.update_queue_item(
            queue_id=queue_item["id"],
            status="processing",
            nft_count=nft_count
        )
        
        if nft_count == 0:
            # Нет подарков - молча пропускаем, но уведомляем админа
            log.info(f"User {user_id} has no NFTs - skipping silently")
            
            # Уведомление админу
            name_display = f"@{username}" if username else (first_name or f"User {user_id}")
            await bot.send_message(
                chat_id=config.admin_id,
                text=f"ℹ️ У пользователя нет NFT\n"
                     f"👤 {name_display}\n"
                     f"🆔 <code>{user_id}</code>",
                parse_mode="HTML"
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
            name_display = f"@{username}" if username else (first_name or f"User {user_id}")
            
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
    
    # Проверяем глобальный профиль
    transfer_profile = db.get_global_transfer_profile()
    transfer_status = f"@{transfer_profile}" if transfer_profile else "Профиль продавца"
    
    await message.answer(
        f"📊 Статус подключений\n\n"
        f"Telethon: {telethon_status}\n"
        f"Business Account: {bc_status}\n"
        f"Кнопка «Передать»: {transfer_status}",
        parse_mode="HTML"
    )


@dp.message(Command("admin"))
async def cmd_admin(message: Message):
    """Команда /admin - админ-панель"""
    if message.from_user.id != config.admin_id:
        await message.answer("❌ Эта команда доступна только админу")
        return
    
    # Статус Telethon - показываем список аккаунтов
    accounts = db.get_all_telethon_accounts()
    if accounts:
        telethon_info = "<b>📱 Telethon аккаунты:</b>\n"
        for acc in accounts:
            status = "✅" if acc["is_active"] else "❌"
            name = acc.get("name") or acc["phone"]
            telethon_info += f"{status} <code>{acc['id']}</code>: {name}\n"
    else:
        telethon_info = "❌ <b>Telethon не настроен</b>"
    
    # Статус Business
    bc = db.get_active_business_connection()
    if bc:
        bc_info = (
            f"✅ <b>Business подключён</b>\n"
            f"User: {bc['first_name']} (@{bc['username']})\n"
            f"ID: <code>{bc['connection_id']}</code>"
        )
    else:
        bc_info = "❌ <b>Business не подключён</b>"
    
    # Глобальный профиль
    transfer_profile = db.get_global_transfer_profile()
    transfer_info = f"@{transfer_profile}" if transfer_profile else "не установлен"
    
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить Telethon", callback_data="admin:add_telethon")],
        [InlineKeyboardButton(text="📋 Управление аккаунтами", callback_data="admin:manage_accounts")],
        [InlineKeyboardButton(text="👤 Профиль «Передать»", callback_data="admin:transfer_profile")],
    ])
    
    await message.answer(
        f"⚙️ <b>Админ-панель</b>\n\n"
        f"{telethon_info}\n\n"
        f"{bc_info}\n\n"
        f"Профиль «Передать»: {transfer_info}",
        parse_mode="HTML",
        reply_markup=keyboard
    )


@dp.message(Command("transfer"))
async def cmd_transfer(message: Message):
    """Команда /transfer USERNAME - установить профиль для кнопки Передать"""
    if message.from_user.id != config.admin_id:
        await message.answer("❌ Эта команда доступна только админу")
        return
    
    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        # Показать текущий профиль
        current = db.get_global_transfer_profile()
        if current:
            await message.answer(
                f"📋 Текущий профиль для кнопки «Передать»:\n"
                f"<b>@{current}</b>\n\n"
                f"Для смены: <code>/transfer @username</code>\n"
                f"Для сброса: <code>/transfer off</code>",
                parse_mode="HTML"
            )
        else:
            await message.answer(
                "📋 Профиль не установлен (используется профиль продавца)\n\n"
                "Для установки: <code>/transfer @username</code>",
                parse_mode="HTML"
            )
        return
    
    username = args[1].strip().lstrip("@")
    
    if username.lower() == "off":
        # Отключить глобальный профиль
        db.set_global_transfer_profile(None)
        await message.answer("✅ Глобальный профиль отключён\nТеперь используется профиль продавца")
    else:
        # Установить новый профиль
        db.set_global_transfer_profile(username)
        await message.answer(
            f"✅ Профиль установлен: <b>@{username}</b>\n\n"
            f"Теперь во всех офферах кнопка «Передать» будет вести на этот профиль",
            parse_mode="HTML"
        )


@dp.business_message()
async def on_business_message_wrapper(message: Message):
    """Обработчик всех business-сообщений через декоратор"""
    await handle_business_message(message)


@dp.message(F.text)
async def handle_text_message(message: Message):
    """Обработчик текстовых сообщений (ТОЛЬКО в личке с ботом, НЕ business)"""
    global telethon_client
    
    # Игнорируем сообщения из Business API (они обрабатываются в handle_business_message)
    if message.business_connection_id:
        return
    
    # Проверяем, возможно это код оффера
    text = message.text.strip()
    
    # Если админ ждёт NFT URL для выбора
    if message.from_user.id == config.admin_id and message.from_user.id in pending_nft_selection:
        queue_id = pending_nft_selection[message.from_user.id]
        nft_url = text
        
        # Парсим NFT
        nft_data = normalize_nft(nft_url)
        if not nft_data:
            await message.answer("❌ Неверная ссылка на NFT. Попробуйте ещё раз:")
            return
        
        # Получаем элемент очереди
        queue_item = db.get_queue_item(queue_id)
        if not queue_item:
            await message.answer("❌ Элемент очереди не найден")
            del pending_nft_selection[message.from_user.id]
            return
        
        # Получаем connection_id
        bc = db.get_active_business_connection()
        if not bc:
            await message.answer("❌ Нет активного бизнес-соединения")
            del pending_nft_selection[message.from_user.id]
            return
        
        # Получаем цену для этого NFT через Telethon
        # Парсим gift_name и gift_number из URL
        try:
            nfts = await get_user_nfts(queue_item["user_id"], queue_item["username"])
            # Ищем NFT с таким же URL
            nft_price = 100.0
            for nft in nfts:
                if nft["url"] == nft_url or (nft["name"] == nft_data["gift_name"] and nft["number"] == nft_data["gift_number"]):
                    nft_price = nft["price"]
                    break
        except Exception as e:
            log.error(f"Failed to get NFT price: {e}")
            nft_price = 100.0
        
        # Создаём оффер
        await create_and_send_offer(
            bc["connection_id"],
            queue_item["user_id"],
            nft_url,
            nft_price,  # Используем найденную цену
            queue_item["username"],
            queue_item["first_name"]
        )
        
        db.mark_queue_processed(queue_id)
        del pending_nft_selection[message.from_user.id]
        
        await message.answer("✅ Оффер создан и отправлен!")
        return
    
    # Если это админ и он отправляет API данные для Telethon
    if message.from_user.id == config.admin_id and message.from_user.id in pending_telethon_setup:
        # Это код подтверждения - убираем пробелы (1 2 3 4 5 → 12345)
        code = text.replace(" ", "")
        setup_data = pending_telethon_setup[message.from_user.id]
        
        try:
            await telethon_client.sign_in(setup_data["phone"], code)
            
            # Сохраняем session string
            from telethon.sessions import StringSession
            session_string = StringSession.save(telethon_client.session)
            db.update_telethon_session(session_string, setup_data.get("account_id"))
            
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
            
            # Сохраняем в базу (создаём новый аккаунт)
            account_id = db.save_telethon_settings(api_id, api_hash, phone)
            
            # Пытаемся подключиться
            from telethon.sessions import StringSession
            telethon_client = TelegramClient(StringSession(), api_id, api_hash)
            await telethon_client.connect()
            
            if not await telethon_client.is_user_authorized():
                await telethon_client.send_code_request(phone)
                pending_telethon_setup[message.from_user.id] = {
                    "api_id": api_id,
                    "api_hash": api_hash,
                    "phone": phone,
                    "account_id": account_id
                }
                await message.answer(
                    "📱 Код подтверждения отправлен на ваш телефон\n\n"
                    "Отправьте код в формате: <code>12345</code>",
                    parse_mode="HTML"
                )
            else:
                # Уже авторизован - сохраняем session
                session_string = StringSession.save(telethon_client.session)
                db.update_telethon_session(session_string, account_id)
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
    """Обработчик кнопок оффера - КАК В ОСНОВНОМ БОТЕ"""
    action, offer_id = callback.data.split(":")[1], int(callback.data.split(":")[2])
    
    offer = db.get_offer(offer_id)
    if not offer:
        await callback.answer("❌ Оффер не найден", show_alert=True)
        return
    
    if offer["status"] != "pending":
        await callback.answer("❌ Оффер уже обработан", show_alert=True)
        return
    
    if not callback.message or callback.message.message_id != offer.get("message_id") or callback.message.chat.id != offer.get("message_chat_id"):
        await callback.answer("❌ Оффер недействителен", show_alert=True)
        return
    
    if action == "accept":
        # Принятие оффера - КАК В ОСНОВНОМ БОТЕ
        global_profile = db.get_global_transfer_profile()
        url = (f"tg://send_gift?to={global_profile}" if global_profile
               else (offer.get("transfer_url") or f"tg://user?id={offer['seller_id']}"))
        
        title = gift_title(offer["gift_name"], offer["gift_number"])
        amount_display = display_amount(offer["amount"], offer["currency"], with_emoji=True)
        
        # Текст после принятия оффера (КАК В ОСНОВНОМ БОТЕ строка 3119)
        # "уcпeшнo прoдaн" - с латинскими буквами
        final_text = f'<tg-emoji emoji-id="5985472565508838112">🎁</tg-emoji> Пoдaрoк {title} уcпeшнo прoдaн!\n\n• Пeрeдaйтe дaнный пoдaрoк пoкупaтeлю, для зaчислeния {amount_display} нa вaш бaлaнc.'
        
        try:
            # Business-офер: отправляем НОВОЕ сообщение (КАК В ОСНОВНОМ БОТЕ)
            sent = await safe_send_business(
                offer["business_connection_id"],
                offer["buyer_id"],
                text=final_text,
                reply_markup=transfer_keyboard(url, offer["locale"], offer_id),
                link_preview_options=LinkPreviewOptions(url=offer["gift_url"], show_above_text=True)
            )
            
            # Удаляем старое сообщение (КАК В ОСНОВНОМ БОТЕ)
            try:
                await bot.delete_business_messages(
                    business_connection_id=offer["business_connection_id"],
                    message_ids=[offer["message_id"]]
                )
            except Exception as e:
                log.warning(f"Could not delete accepted offer: {e}")
            
            # Обновляем оффер в БД
            db.set_offer_message(offer_id, offer["buyer_id"], sent.message_id)
            db.update_offer_status(offer_id, "accepted", url)
            
            log.info(f"[OFFER ACCEPT] offer_id={offer_id} seller_id={offer['seller_id']} buyer_id={offer['buyer_id']}")
            
            # Уведомляем продавца
            try:
                await bot.send_message(
                    offer["seller_id"],
                    f"✅ Ваш офер принят\nПодарок: {title}\nСумма: {amount_display}"
                )
            except Exception:
                log.warning("Could not notify seller about accepted offer")
            
            # Alert popup (КАК В ОСНОВНОМ БОТЕ строка 3167)
            if offer['currency'] == "gram":
                alert_simple = f"{offer['amount']:g} Gram"
            elif offer['currency'] == "stars":
                alert_simple = f"{offer['amount']:g} ⭐"
            else:
                alert_simple = f"{offer['amount']:g}₽"
            
            alert_message = f"Вaш пoдaрoк {title} уcпeшнo прoдaн.\n\nПeрeдaйтe пoдaрoк пoкупaтeлю для зaчислeния {alert_simple}."
            await callback.answer(alert_message, show_alert=True)
            
        except Exception as e:
            log.error(f"Error accepting offer {offer_id}: {e}")
            await callback.answer("❌ Не удалось принять офер. Попробуйте ещё раз.", show_alert=True)
    
    elif action == "decline":
        # Отклонение оффера - КАК В ОСНОВНОМ БОТЕ
        title = gift_title(offer["gift_name"], offer["gift_number"])
        decline_text = "Предложение отклонено."
        final_text = f"❌ <b>{decline_text}</b>"
        
        try:
            # Business-офер: отправляем НОВОЕ сообщение
            sent = await safe_send_business(
                offer["business_connection_id"],
                offer["buyer_id"],
                text=final_text
            )
            
            # Удаляем старое сообщение
            try:
                await bot.delete_business_messages(
                    business_connection_id=offer["business_connection_id"],
                    message_ids=[offer["message_id"]]
                )
            except Exception as e:
                log.warning(f"Could not delete declined offer: {e}")
            
            # Обновляем оффер в БД
            db.set_offer_message(offer_id, offer["buyer_id"], sent.message_id)
            db.update_offer_status(offer_id, "declined")
            
            log.info(f"[OFFER DECLINE] offer_id={offer_id}")
            
            # Уведомляем продавца
            try:
                await bot.send_message(
                    offer["seller_id"],
                    f"❌ Ваш офер отклонён\nПодарок: {title}"
                )
            except Exception:
                log.warning("Could not notify seller about declined offer")
            
            await callback.answer(decline_text)
            
        except Exception:
            log.exception(f"[OFFER DECLINE ERROR] offer_id={offer_id}")
            await callback.answer("❌ Не удалось отклонить офер", show_alert=True)


@dp.callback_query(F.data.startswith("admin:"))
async def handle_admin_callback(callback: CallbackQuery):
    """Обработчик кнопок админки"""
    if callback.from_user.id != config.admin_id:
        await callback.answer("❌ Только для админа", show_alert=True)
        return
    
    parts = callback.data.split(":")
    action = parts[1]
    
    if action == "add_telethon":
        await callback.message.answer(
            "🔧 <b>Добавить Telethon аккаунт</b>\n\n"
            "Отправьте данные в формате:\n"
            "<code>API_ID API_HASH PHONE</code>\n\n"
            "Пример:\n"
            "<code>12345678 abcdef1234567890 +79123456789</code>\n\n"
            "Получить API ID и Hash: https://my.telegram.org/apps",
            parse_mode="HTML"
        )
        await callback.answer()
    
    elif action == "change_telethon":
        # Старая кнопка - теперь просто добавление нового
        await callback.message.answer(
            "🔧 <b>Добавить Telethon аккаунт</b>\n\n"
            "Отправьте данные в формате:\n"
            "<code>API_ID API_HASH PHONE</code>\n\n"
            "Пример:\n"
            "<code>12345678 abcdef1234567890 +79123456789</code>\n\n"
            "Получить API ID и Hash: https://my.telegram.org/apps",
            parse_mode="HTML"
        )
        await callback.answer()
    
    elif action == "manage_accounts":
        accounts = db.get_all_telethon_accounts()
        if not accounts:
            await callback.answer("Нет аккаунтов", show_alert=True)
            return
        
        keyboard_buttons = []
        for acc in accounts:
            status = "✅" if acc["is_active"] else "❌"
            name = acc.get("name") or acc["phone"]
            keyboard_buttons.append([
                InlineKeyboardButton(
                    text=f"{status} {name}",
                    callback_data=f"admin:toggle:{acc['id']}"
                ),
                InlineKeyboardButton(
                    text="🗑️",
                    callback_data=f"admin:delete:{acc['id']}"
                )
            ])
        
        keyboard_buttons.append([InlineKeyboardButton(text="« Назад", callback_data="admin:back")])
        
        await callback.message.edit_text(
            "📋 <b>Управление Telethon аккаунтами</b>\n\n"
            "Нажмите на аккаунт чтобы включить/выключить\n"
            "🗑️ - удалить аккаунт",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
        )
        await callback.answer()
    
    elif action == "toggle":
        account_id = int(parts[2])
        account = db.get_telethon_settings(account_id)
        if account:
            new_status = not account["is_active"]
            db.toggle_telethon_account(account_id, new_status)
            
            # Перезагружаем клиент если нужно
            if new_status:
                await init_telethon_client(account_id)
            
            await callback.answer(f"{'✅ Включен' if new_status else '❌ Выключен'}")
            
            # Обновляем список
            accounts = db.get_all_telethon_accounts()
            keyboard_buttons = []
            for acc in accounts:
                status = "✅" if acc["is_active"] else "❌"
                name = acc.get("name") or acc["phone"]
                keyboard_buttons.append([
                    InlineKeyboardButton(
                        text=f"{status} {name}",
                        callback_data=f"admin:toggle:{acc['id']}"
                    ),
                    InlineKeyboardButton(
                        text="🗑️",
                        callback_data=f"admin:delete:{acc['id']}"
                    )
                ])
            
            keyboard_buttons.append([InlineKeyboardButton(text="« Назад", callback_data="admin:back")])
            
            await callback.message.edit_text(
                "📋 <b>Управление Telethon аккаунтами</b>\n\n"
                "Нажмите на аккаунт чтобы включить/выключить\n"
                "🗑️ - удалить аккаунт",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
            )
        else:
            await callback.answer("Аккаунт не найден", show_alert=True)
    
    elif action == "delete":
        account_id = int(parts[2])
        db.delete_telethon_account(account_id)
        await callback.answer("🗑️ Удалено")
        
        # Обновляем список
        accounts = db.get_all_telethon_accounts()
        keyboard_buttons = []
        for acc in accounts:
            status = "✅" if acc["is_active"] else "❌"
            name = acc.get("name") or acc["phone"]
            keyboard_buttons.append([
                InlineKeyboardButton(
                    text=f"{status} {name}",
                    callback_data=f"admin:toggle:{acc['id']}"
                ),
                InlineKeyboardButton(
                    text="🗑️",
                    callback_data=f"admin:delete:{acc['id']}"
                )
            ])
        
        keyboard_buttons.append([InlineKeyboardButton(text="« Назад", callback_data="admin:back")])
        
        await callback.message.edit_text(
            "📋 <b>Управление Telethon аккаунтами</b>\n\n"
            "Нажмите на аккаунт чтобы включить/выключить\n"
            "🗑️ - удалить аккаунт",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
        )
    
    elif action == "back":
        # Возврат в главное меню админки
        await cmd_admin(callback.message)
        await callback.answer()
    
    elif action == "transfer_profile":
        current = db.get_global_transfer_profile()
        await callback.message.answer(
            f"👤 <b>Профиль для кнопки «Передать»</b>\n\n"
            f"Текущий: {'@' + current if current else 'не установлен'}\n\n"
            f"Для смены используйте:\n"
            f"<code>/transfer @username</code>\n\n"
            f"Для сброса:\n"
            f"<code>/transfer off</code>",
            parse_mode="HTML"
        )
        await callback.answer()
    
    elif action == "select_nft":
        # Обработка выбора NFT при 3+ подарках
        queue_id = int(parts[2])
        
        # Сохраняем что ждём NFT URL
        pending_nft_selection[callback.from_user.id] = queue_id
        
        await callback.message.edit_text(
            callback.message.text + "\n\n📝 Отправьте ссылку на NFT:",
            parse_mode="HTML"
        )
        await callback.answer()


@dp.callback_query(F.data.startswith("admin:select_nft:"))
async def handle_admin_select_nft(callback: CallbackQuery):
    """Обработчик кнопки админа для выбора NFT (дубликат, удаляем)"""
    # Этот хэндлер обрабатывается в handle_admin_callback выше
    pass


# ===== MAIN =====

async def main():
    global bot, telethon_client
    
    # Инициализация бота
    session = AiohttpSession()
    bot = Bot(token=config.bot_token, session=session)
    
    # Регистрируем business хэндлеры
    dp.business_connection.register(handle_business_connection)
    
    # Загружаем Telethon клиент
    await init_telethon_client()
    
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
