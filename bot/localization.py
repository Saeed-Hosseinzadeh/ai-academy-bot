"""Language preferences and Telegram request localization for private user chats."""
from contextvars import ContextVar

from aiogram import BaseMiddleware, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import BigInteger, String
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Mapped, mapped_column

from bot.keyboards.reply import get_main_menu_keyboard
from bot.translations import MENU_LABELS, translate
from core.config import settings
from core.database import async_session_factory
from database.models import Base, UserRole


class LanguagePreference(Base):
    __tablename__ = "telegram_language_preferences"

    telegram_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    language: Mapped[str] = mapped_column(String(2), nullable=False)


locale_context = ContextVar("locale_context", default=None)
router = Router(name="languages")
LANGUAGES = {"fa": "فارسی", "ar": "العربية", "en": "English"}


class LanguageMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        sender = data.get("event_from_user")
        if sender is None:
            return await handler(event, data)
        preference = await data["session"].get(LanguagePreference, sender.id)
        locale = preference.language if preference else (sender.language_code or "fa").split("-")[0]
        if locale not in LANGUAGES:
            locale = "fa"
        if preference is None:
            stmt = insert(LanguagePreference).values(telegram_id=sender.id, language=locale)
            await data["session"].execute(stmt.on_conflict_do_nothing())
            await data["session"].commit()
        token = locale_context.set((sender.id, locale))
        try:
            if isinstance(event, Message) and event.text in MENU_LABELS:
                canonical = MENU_LABELS[event.text]
                if canonical != event.text:
                    event = event.model_copy(update={"text": canonical})
            return await handler(event, data)
        finally:
            locale_context.reset(token)


def button_style(button):
    action = getattr(button, "callback_data", "") or ""
    if action.startswith(("cancel", "prod_delete", "withdrawal_reject")) or button.text.startswith(("❌", "🗑", "⛔")):
        return "danger"
    if action.startswith(("confirm", "pay_", "check_join", "withdrawal_approve")) or getattr(button, "url", None) or button.text.startswith("✅"):
        return "success"
    return "primary"


async def localize_request(make_request, bot, method):
    context = locale_context.get()
    recipient = getattr(method, "chat_id", None)
    if context and (recipient == context[0] or getattr(method, "callback_query_id", None)):
        language = context[1]
    elif isinstance(recipient, int) and recipient > 0 and isinstance(getattr(method, "text", None), str):
        # Delivery, renewal and support notifications can run outside a user update.
        async with async_session_factory() as session:
            preference = await session.get(LanguagePreference, recipient)
            language = preference.language if preference else "fa"
    else:
        language = "fa"
    updates = {}
    for field in ("text", "caption"):
        value = getattr(method, field, None)
        if isinstance(value, str):
            updates[field] = translate(value, language)
    markup = getattr(method, "reply_markup", None)
    for key in ("keyboard", "inline_keyboard"):
        rows = getattr(markup, key, None)
        if rows:
            localized = [[button.model_copy(update={"text": translate(button.text, language),
                                                   "style": getattr(button, "style", None) or button_style(button)})
                          for button in row] for row in rows]
            updates["reply_markup"] = markup.model_copy(update={key: localized})
    return await make_request(bot, method.model_copy(update=updates) if updates else method)


@router.message(Command("language", "lang"))
@router.message(F.text == "🌐 زبان")
async def select_language(message: Message):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=name, callback_data=f"language:{code}")]
        for code, name in LANGUAGES.items()
    ])
    await message.answer("زبان را انتخاب کنید / اختر اللغة / Choose your language", reply_markup=keyboard)


@router.callback_query(F.data.in_({f"language:{code}" for code in LANGUAGES}))
async def change_language(callback: CallbackQuery, session, user=None):
    code = callback.data.split(":")[1]
    stmt = insert(LanguagePreference).values(telegram_id=callback.from_user.id, language=code)
    await session.execute(stmt.on_conflict_do_update(
        index_elements=[LanguagePreference.telegram_id], set_={"language": code}
    ))
    await session.commit()
    locale_context.set((callback.from_user.id, code))
    await callback.answer()
    is_admin = callback.from_user.id in settings.ADMIN_IDS or (
        user is not None and user.role in (UserRole.ADMIN, UserRole.SUPER_ADMIN)
    )
    await callback.message.answer("زبان تغییر کرد.", reply_markup=get_main_menu_keyboard(is_admin))

