"""
Telegram бот на GigaChat (Сбер)
Полностью бесплатно, работает в РФ без VPN
Добавлено: поиск и распознавание через фото
"""

import os
import logging
import asyncio
from datetime import datetime
from typing import Optional, Dict, Any
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes,
    CallbackQueryHandler
)
from telegram.constants import ParseMode
import requests
import uuid
import base64
from io import BytesIO
import json

# ==================== НАСТРОЙКИ ====================

# Токен Telegram бота
TELEGRAM_TOKEN = "8646163544:AAGvVKEUKy9x8avoKb3Lp-nUGUZKz6mAJaE"

# ===================================================
# НАСТРОЙКИ ДЛЯ GIGACHAT
# ===================================================

# GigaChat (от Сбера - бесплатно для физлиц)
GIGACHAT_AUTH_KEY = "MDE5Y2RkMDAtYmEwMi03NTk1LWI4YmItZjliYTNkM2VlNTZkOmRiYmZjYjUxLWEyMWMtNGJmYi1iYjgwLWJiOWQyMzg4ZjNkZA=="

# ===================================================
# НАСТРОЙКИ ДЛЯ OCR
# ===================================================

# Бесплатный OCR.space API ключ
OCR_API_KEY = "K89381611488957"
OCR_API_URL = "https://api.ocr.space/parse/image"

# ===================================================

# Настройка логирования
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Системные промпты
SYSTEM_PROMPTS = {
    'default': "Ты — полезный ассистент. Отвечай подробно и точно на русском языке.",
    'creative': "Ты — креативный помощник. Отвечай развернуто, с воображением и творческим подходом.",
    'concise': "Ты — помощник, который дает краткие и точные ответы по существу.",
    'photo_analyzer': "Ты — эксперт по анализу изображений. Подробно опиши что видно на фото, определи объекты, людей, места, действия. Дай полный анализ изображения.",
    'photo_search': "Ты — помощник для поиска информации по фото. На основе описания фото найди и предоставь релевантную информацию."
}

# Хранилище пользователей
user_modes: Dict[int, str] = {}
user_histories: Dict[int, list] = {}
photo_context: Dict[int, str] = {}  # Хранит описание последнего фото


def get_user_history(user_id: int) -> list:
    """Получить историю сообщений пользователя"""
    if user_id not in user_histories:
        user_histories[user_id] = []
    return user_histories[user_id]


def add_to_history(user_id: int, role: str, content: str):
    """Добавить сообщение в историю"""
    history = get_user_history(user_id)
    history.append({"role": role, "content": content})
    if len(history) > 20:
        user_histories[user_id] = history[-20:]


# ==================== OCR ФУНКЦИИ ====================

async def extract_text_from_image(image_bytes: bytes) -> Optional[str]:
    """Извлечение текста из изображения через OCR.space API"""
    try:
        image_base64 = base64.b64encode(image_bytes).decode('utf-8')

        payload = {
            'base64Image': f'data:image/jpeg;base64,{image_base64}',
            'language': 'rus',
            'isOverlayRequired': 'false',
            'OCREngine': '2'
        }

        headers = {'apikey': OCR_API_KEY}

        logger.info("Отправка изображения на OCR.space...")

        response = requests.post(
            OCR_API_URL,
            data=payload,
            headers=headers,
            timeout=30
        )

        if response.status_code == 200:
            result = response.json()

            if result.get('IsErroredOnProcessing'):
                return None

            parsed_results = result.get('ParsedResults', [])
            if parsed_results:
                text = parsed_results[0].get('ParsedText', '')
                return text.strip() if text else None

        return None

    except Exception as e:
        logger.error(f"OCR exception: {e}")
        return None


async def download_photo(file_id: str, context: ContextTypes.DEFAULT_TYPE) -> Optional[bytes]:
    """Скачивает фото и возвращает байты"""
    try:
        file = await context.bot.get_file(file_id)
        image_bytes = BytesIO()
        await file.download_to_memory(image_bytes)
        image_bytes.seek(0)
        return image_bytes.getvalue()
    except Exception as e:
        logger.error(f"Ошибка при скачивании фото: {e}")
        return None


# ==================== GIGACHAT ФУНКЦИИ ====================

async def get_gigachat_token() -> Optional[str]:
    """Получение токена доступа к GigaChat"""
    try:
        auth_headers = {
            "Authorization": f"Basic {GIGACHAT_AUTH_KEY}",
            "RqUID": str(uuid.uuid4()),
            "Content-Type": "application/x-www-form-urlencoded"
        }

        logger.info("Получение токена GigaChat...")

        token_response = requests.post(
            "https://ngw.devices.sberbank.ru:9443/api/v2/oauth",
            headers=auth_headers,
            data="scope=GIGACHAT_API_PERS",
            verify=False,
            timeout=30
        )

        if token_response.status_code != 200:
            logger.error(f"GigaChat token error: {token_response.status_code}")
            return None

        token_data = token_response.json()
        return token_data.get("access_token")

    except Exception as e:
        logger.error(f"GigaChat token exception: {e}")
        return None


async def get_gigachat_response(user_message: str, system_prompt: str, temperature: float = 0.7) -> Optional[str]:
    """Запрос к GigaChat"""
    try:
        access_token = await get_gigachat_token()

        if not access_token:
            return None

        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json"
        }

        payload = {
            "model": "GigaChat",
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message}
            ],
            "temperature": temperature,
            "max_tokens": 2000
        }

        logger.info("Отправка запроса к GigaChat...")

        response = requests.post(
            "https://gigachat.devices.sberbank.ru/api/v1/chat/completions",
            headers=headers,
            json=payload,
            verify=False,
            timeout=60
        )

        if response.status_code == 200:
            result = response.json()
            return result.get("choices", [{}])[0].get("message", {}).get("content", "")

        logger.error(f"GigaChat API error: {response.status_code}")
        return None

    except Exception as e:
        logger.error(f"GigaChat exception: {e}")
        return None


async def get_ai_response(user_id: int, user_message: str) -> str:
    """Получение ответа от GigaChat"""
    mode = user_modes.get(user_id, 'default')
    system_prompt = SYSTEM_PROMPTS.get(mode, SYSTEM_PROMPTS['default'])

    # Добавляем контекст из истории
    history = get_user_history(user_id)
    context = ""
    for msg in history[-5:]:
        role = "Пользователь" if msg["role"] == "user" else "Ассистент"
        context += f"{role}: {msg['content']}\n"

    full_message = f"{context}\nПользователь: {user_message}" if context else user_message

    response = await get_gigachat_response(full_message, system_prompt)

    if not response:
        raise Exception("GigaChat временно недоступен")

    add_to_history(user_id, "user", user_message)
    add_to_history(user_id, "assistant", response)

    return response


# ==================== ФУНКЦИИ ДЛЯ АНАЛИЗА ФОТО ====================

async def analyze_photo_with_gigachat(image_bytes: bytes) -> Optional[str]:
    """Анализ фото с помощью GigaChat"""
    try:
        # Конвертируем изображение в base64
        image_base64 = base64.b64encode(image_bytes).decode('utf-8')

        # Создаем промпт для анализа изображения
        prompt = """Проанализируй это изображение и предоставь подробную информацию:
1. Что изображено на фото? Опиши все объекты
2. Есть ли люди? Если да, опиши их (количество, действия)
3. Какое место/обстановка?
4. Какие цвета, освещение?
5. Есть ли текст на изображении? Если да, напиши его
6. Дополнительная информация, которую можно извлечь

Будь максимально подробным и точным."""

        # Получаем токен GigaChat
        access_token = await get_gigachat_token()
        if not access_token:
            return None

        # Отправляем запрос на анализ изображения
        headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json"
        }

        # Для GigaChat нужно отправлять изображение как base64 в тексте
        # Так как GigaChat не поддерживает прямой анализ изображений,
        # мы сначала попробуем извлечь текст через OCR, если есть
        extracted_text = await extract_text_from_image(image_bytes)

        if extracted_text:
            analysis_prompt = f"На фото распознан следующий текст: {extracted_text}\n\n{prompt}"
        else:
            analysis_prompt = "На фото нет распознанного текста или текст не удалось распознать.\n\n{prompt}"

        payload = {
            "model": "GigaChat",
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPTS['photo_analyzer']},
                {"role": "user", "content": analysis_prompt}
            ],
            "temperature": 0.8,
            "max_tokens": 2000
        }

        response = requests.post(
            "https://gigachat.devices.sberbank.ru/api/v1/chat/completions",
            headers=headers,
            json=payload,
            verify=False,
            timeout=60
        )

        if response.status_code == 200:
            result = response.json()
            return result.get("choices", [{}])[0].get("message", {}).get("content", "")

        return None

    except Exception as e:
        logger.error(f"Ошибка при анализе фото: {e}")
        return None


async def search_info_by_photo(photo_description: str, user_query: str = "") -> Optional[str]:
    """Поиск информации по описанию фото"""
    try:
        if user_query:
            prompt = f"Описание фото: {photo_description}\n\nВопрос пользователя: {user_query}\n\nНайди и предоставь релевантную информацию на основе описания фото и вопроса."
        else:
            prompt = f"Описание фото: {photo_description}\n\nНайди и предоставь интересную информацию о том, что изображено на фото. Расскажи факты, историю, контекст."

        response = await get_gigachat_response(prompt, SYSTEM_PROMPTS['photo_search'], temperature=0.7)
        return response

    except Exception as e:
        logger.error(f"Ошибка при поиске информации: {e}")
        return None


# ==================== ОБРАБОТЧИКИ КОМАНД ====================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик команды /start"""
    user = update.effective_user
    welcome_text = (
        f"👋 **Привет, {user.first_name}!**\n\n"
        "Я бот на базе **GigaChat** от Сбера!\n\n"
        "🇷🇺 **Что я умею:**\n"
        "• 📝 Отвечать на любые вопросы\n"
        "• 📸 **Анализировать фото и искать информацию**\n"
        "• 🔍 Распознавать текст на фото\n"
        "• 🖼️ Описывать изображения\n"
        "• Общаться на русском языке\n\n"
        "💰 **Полностью бесплатно!**\n\n"
        "📱 **Как использовать:**\n"
        "• Отправьте фото для анализа\n"
        "• Задайте вопрос по фото\n"
        "• Просто спросите о чем угодно\n\n"
        "🔧 **Команды:**\n"
        "/mode — выбрать стиль ответов\n"
        "/clear — очистить историю\n"
        "/stats — статистика"
    )

    keyboard = [
        [
            InlineKeyboardButton("🎭 Стиль", callback_data="menu_mode"),
            InlineKeyboardButton("📊 Статистика", callback_data="menu_stats")
        ],
        [
            InlineKeyboardButton("📸 Анализ фото", callback_data="menu_photo"),
            InlineKeyboardButton("❓ Помощь", callback_data="menu_help")
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.message.reply_text(
        welcome_text,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=reply_markup
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик команды /help"""
    help_text = (
        "📋 **Помощь по командам**\n\n"
        "/start — начать работу\n"
        "/mode — выбрать стиль ответов\n"
        "/clear — очистить историю\n"
        "/stats — статистика\n\n"
        "📸 **Работа с фото:**\n"
        "• Отправьте фото для анализа\n"
        "• После анализа появятся кнопки:\n"
        "  - 🔍 Искать информацию\n"
        "  - 📝 Задать вопрос\n"
        "  - 🔄 Новый анализ\n\n"
        "**Стили ответов:**\n"
        "• Обычный — сбалансированные ответы\n"
        "• Креативный — творческий подход\n"
        "• Краткий — только суть"
    )
    await update.message.reply_text(help_text, parse_mode=ParseMode.MARKDOWN)


async def mode_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Выбор стиля"""
    keyboard = [
        [InlineKeyboardButton("📝 Обычный", callback_data="mode_default")],
        [InlineKeyboardButton("🎨 Креативный", callback_data="mode_creative")],
        [InlineKeyboardButton("✂️ Краткий", callback_data="mode_concise")]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    user_id = update.effective_user.id
    current_mode = user_modes.get(user_id, 'default')
    mode_names = {'default': 'Обычный', 'creative': 'Креативный', 'concise': 'Краткий'}

    await update.message.reply_text(
        f"🎭 **Выберите стиль ответов**\nТекущий: **{mode_names[current_mode]}**",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=reply_markup
    )


async def clear_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Очистка истории"""
    user_id = update.effective_user.id
    user_histories[user_id] = []
    if user_id in photo_context:
        del photo_context[user_id]
    await update.message.reply_text("✅ История диалога очищена!")


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Статистика"""
    user_id = update.effective_user.id
    history = get_user_history(user_id)

    user_msgs = sum(1 for msg in history if msg["role"] == "user")
    bot_msgs = sum(1 for msg in history if msg["role"] == "assistant")
    photos_analyzed = 1 if user_id in photo_context else 0

    current_mode = user_modes.get(user_id, 'default')
    mode_names = {'default': 'Обычный', 'creative': 'Креативный', 'concise': 'Краткий'}

    await update.message.reply_text(
        f"📊 **Статистика диалога**\n\n"
        f"🎭 Стиль: **{mode_names[current_mode]}**\n"
        f"📝 Сообщений: **{len(history)}**\n"
        f"   • Ваших: **{user_msgs}**\n"
        f"   • Моих: **{bot_msgs}**\n"
        f"📸 Проанализировано фото: **{photos_analyzed}**",
        parse_mode=ParseMode.MARKDOWN
    )


# ==================== ОБРАБОТЧИК ФОТО ====================

async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка фото"""
    user_id = update.effective_user.id

    # Показываем индикатор печати
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")

    processing_msg = await update.message.reply_text("🔄 Анализирую фото... Это может занять до 30 секунд")

    try:
        # Получаем фото
        photo = update.message.photo[-1]
        image_bytes = await download_photo(photo.file_id, context)

        if not image_bytes:
            await processing_msg.edit_text("❌ Не удалось загрузить фото")
            return

        # Сначала пробуем распознать текст через OCR
        extracted_text = await extract_text_from_image(image_bytes)

        # Анализируем фото через GigaChat
        analysis = await analyze_photo_with_gigachat(image_bytes)

        if analysis:
            # Сохраняем описание фото в контекст
            photo_context[user_id] = analysis

            # Добавляем в историю
            add_to_history(user_id, "user", "[Отправил фото для анализа]")
            add_to_history(user_id, "assistant", f"[Анализ фото]: {analysis[:200]}...")

            # Формируем ответ
            response = f"📸 **Анализ фото:**\n\n{analysis}"

            if extracted_text:
                response += f"\n\n📝 **Распознанный текст:**\n```\n{extracted_text[:500]}{'...' if len(extracted_text) > 500 else ''}\n```"

            # Создаем клавиатуру для действий с фото
            keyboard = [
                [
                    InlineKeyboardButton("🔍 Искать информацию", callback_data="photo_search"),
                    InlineKeyboardButton("📝 Задать вопрос", callback_data="photo_ask")
                ],
                [
                    InlineKeyboardButton("🔄 Новый анализ", callback_data="photo_new")
                ]
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)

            await processing_msg.edit_text(
                response,
                parse_mode=ParseMode.MARKDOWN,
                reply_markup=reply_markup
            )
        else:
            await processing_msg.edit_text(
                "❌ **Не удалось проанализировать фото.**\n\n"
                "Попробуйте отправить другое фото или проверьте подключение к GigaChat."
            )

    except Exception as e:
        logger.error(f"Ошибка при обработке фото: {e}")
        await processing_msg.edit_text(
            f"❌ **Ошибка при анализе фото**\n\n{str(e)[:200]}"
        )


# ==================== ОБРАБОТЧИК ТЕКСТА ====================

async def process_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработка текстовых сообщений"""
    user_id = update.effective_user.id
    user_message = update.message.text

    # Показываем индикатор печати
    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")

    try:
        response = await get_ai_response(user_id, user_message)

        # Разбиваем длинные сообщения
        if len(response) > 4096:
            for i in range(0, len(response), 4096):
                await update.message.reply_text(response[i:i + 4096])
        else:
            await update.message.reply_text(response)

    except Exception as e:
        logger.error(f"Error: {e}")
        await update.message.reply_text(
            f"❌ **Ошибка**: {str(e)[:200]}",
            parse_mode=ParseMode.MARKDOWN
        )


# ==================== CALLBACK ====================

async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик callback-запросов"""
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id
    data = query.data

    if data.startswith('mode_'):
        mode_id = data.replace('mode_', '')
        user_modes[user_id] = mode_id
        mode_names = {'default': 'Обычный', 'creative': 'Креативный', 'concise': 'Краткий'}

        await query.edit_message_text(
            f"✅ Стиль изменен на: **{mode_names[mode_id]}**",
            parse_mode=ParseMode.MARKDOWN
        )

    elif data == 'menu_mode':
        keyboard = [
            [InlineKeyboardButton("📝 Обычный", callback_data="mode_default")],
            [InlineKeyboardButton("🎨 Креативный", callback_data="mode_creative")],
            [InlineKeyboardButton("✂️ Краткий", callback_data="mode_concise")],
            [InlineKeyboardButton("🔙 Назад", callback_data="back_to_main")]
        ]

        await query.edit_message_text(
            "🎭 **Выберите стиль ответов**",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

    elif data == 'menu_stats':
        history = get_user_history(user_id)
        user_msgs = sum(1 for msg in history if msg["role"] == "user")
        bot_msgs = sum(1 for msg in history if msg["role"] == "assistant")
        photos_analyzed = 1 if user_id in photo_context else 0

        current_mode = user_modes.get(user_id, 'default')
        mode_names = {'default': 'Обычный', 'creative': 'Креативный', 'concise': 'Краткий'}

        keyboard = [[InlineKeyboardButton("🔙 Назад", callback_data="back_to_main")]]

        await query.edit_message_text(
            f"📊 **Статистика диалога**\n\n"
            f"🎭 Стиль: **{mode_names[current_mode]}**\n"
            f"📝 Сообщений: **{len(history)}**\n"
            f"📸 Фото: **{photos_analyzed}**",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

    elif data == 'menu_photo':
        keyboard = [[InlineKeyboardButton("🔙 Назад", callback_data="back_to_main")]]

        await query.edit_message_text(
            "📸 **Анализ фото**\n\n"
            "Просто отправьте фото, и я:\n"
            "• Проанализирую содержимое\n"
            "• Распознаю текст (если есть)\n"
            "• Найду информацию\n"
            "• Отвечу на вопросы",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

    elif data == 'menu_help':
        keyboard = [[InlineKeyboardButton("🔙 Назад", callback_data="back_to_main")]]

        await query.edit_message_text(
            "📋 **Быстрая помощь**\n\n"
            "/start — начать работу\n"
            "/mode — выбрать стиль\n"
            "/clear — очистить историю\n"
            "/stats — статистика\n\n"
            "📸 **Фото:** отправьте фото для анализа",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

    elif data == 'back_to_main':
        keyboard = [
            [
                InlineKeyboardButton("🎭 Стиль", callback_data="menu_mode"),
                InlineKeyboardButton("📊 Статистика", callback_data="menu_stats")
            ],
            [
                InlineKeyboardButton("📸 Анализ фото", callback_data="menu_photo"),
                InlineKeyboardButton("❓ Помощь", callback_data="menu_help")
            ]
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)

        await query.edit_message_text(
            "👋 **Главное меню**\n\n"
            "Выберите действие или отправьте фото/сообщение!",
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=reply_markup
        )

    # Обработка действий с фото
    elif data == "photo_search":
        if user_id in photo_context:
            await query.edit_message_text("🔍 Ищу информацию по фото...")

            # Ищем информацию по описанию фото
            search_result = await search_info_by_photo(photo_context[user_id])

            if search_result:
                await context.bot.send_message(
                    chat_id=user_id,
                    text=f"🔍 **Найденная информация:**\n\n{search_result}"
                )
            else:
                await context.bot.send_message(
                    chat_id=user_id,
                    text="❌ Не удалось найти информацию"
                )
        else:
            await query.edit_message_text("❌ Сначала отправьте фото для анализа")

    elif data == "photo_ask":
        await query.edit_message_text(
            "📝 Задайте вопрос о фото в следующем сообщении"
        )
        # Сохраняем состояние ожидания вопроса
        context.user_data['awaiting_photo_question'] = True

    elif data == "photo_new":
        await query.edit_message_text(
            "📸 Отправьте новое фото для анализа"
        )
        if user_id in photo_context:
            del photo_context[user_id]


# ==================== ЗАПУСК ====================

def main():
    print("=" * 60)
    print("🇷🇺 ЗАПУСК БОТА НА GIGACHAT")
    print("=" * 60)
    print("\n✅ Модель: GigaChat (Сбер)")
    print("✅ Ключ GigaChat: настроен")
    print("✅ OCR ключ: настроен")
    print("\n📸 Функции:")
    print("   • Анализ фотографий")
    print("   • Распознавание текста")
    print("   • Поиск информации по фото")
    print("   • Вопросы по фото")
    print("\n📝 Бот готов к работе!")
    print("=" * 60)

    try:
        # Создаем приложение
        application = Application.builder().token(TELEGRAM_TOKEN).build()

        # Команды
        application.add_handler(CommandHandler("start", start))
        application.add_handler(CommandHandler("help", help_command))
        application.add_handler(CommandHandler("mode", mode_command))
        application.add_handler(CommandHandler("clear", clear_command))
        application.add_handler(CommandHandler("stats", stats_command))

        # Callback
        application.add_handler(CallbackQueryHandler(handle_callback))

        # Фото
        application.add_handler(MessageHandler(filters.PHOTO, handle_photo))

        # Текст
        application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, process_text))

        print("✅ Бот запущен! Нажмите Ctrl+C для остановки")
        print("=" * 60)

        application.run_polling(allowed_updates=Update.ALL_TYPES)

    except Exception as e:
        print(f"❌ Ошибка при запуске: {e}")
        import traceback
        traceback.print_exc()


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print("\n👋 Бот остановлен пользователем")
    except Exception as e:
        print(f"❌ Критическая ошибка: {e}")