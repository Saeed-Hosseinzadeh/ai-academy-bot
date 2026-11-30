from html import escape

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from bot.filters.admin_filter import IsAdmin
from uuid import uuid4
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select

from database.models import Category, Product, License, User

router = Router(name="catalog")


@router.message(F.text == "🛍 خرید اکانت")
async def categories(message: Message, session):
    categories = (await session.scalars(select(Category).where(
        Category.is_active, Category.products.any(Product.is_active)
    ).order_by(Category.name))).all()
    buttons = [[InlineKeyboardButton(text=c.name, callback_data=f"catalog:{c.id}:0")] for c in categories]
    if await session.scalar(select(Product.id).where(Product.category_id.is_(None), Product.is_active).limit(1)):
        buttons.append([InlineKeyboardButton(text="سایر محصولات", callback_data="catalog:0:0")])
    if not buttons:
        await message.answer("❌ در حال حاضر هیچ محصولی برای خرید فعال نیست.")
        return
    await message.answer("دسته محصول را انتخاب کنید.", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))


@router.callback_query(F.data.regexp(r"^catalog:\d{1,10}:\d{1,6}$"))
async def products(callback: CallbackQuery, session):
    _, category, page = callback.data.split(":")
    category_id, offset = int(category), int(page) * 10
    query = select(Product).where(Product.is_active)
    if category_id:
        query = query.join(Category).where(Category.id == category_id, Category.is_active)
    else:
        query = query.where(Product.category_id.is_(None))
    rows = (await session.scalars(query.order_by(Product.id).offset(offset).limit(11))).all()
    buttons = [[InlineKeyboardButton(text=p.title, callback_data=f"select_product:{p.id}")] for p in rows[:10]]
    if offset:
        buttons.append([InlineKeyboardButton(text="قبلی", callback_data=f"catalog:{category}:{int(page)-1}")])
    if len(rows) > 10:
        buttons.append([InlineKeyboardButton(text="بعدی", callback_data=f"catalog:{category}:{int(page)+1}")])
    await callback.message.edit_text("محصول را انتخاب کنید." if rows else "محصولی موجود نیست.",
                                    reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    await callback.answer()


@router.message(Command("licenses"))
async def licenses(message: Message, session):
    if message.chat.type != "private":
        return
    rows = (await session.execute(select(Product.title, License.key).join(Product, Product.id == License.product_id)
        .join(User, User.id == License.user_id).where(User.telegram_id == message.from_user.id)
        .order_by(License.id.desc()))).all()
    if not rows:
        await message.answer("لایسنسی ثبت نشده است.")
    for title, key in rows:
        await message.answer(f"{escape(title)}\n<code>{escape(key)}</code>")

@router.message(Command("category"), IsAdmin())
async def manage_category(message: Message, command: CommandObject, session):
    name = (command.args or "").strip()
    if not name:
        rows = (await session.scalars(select(Category).order_by(Category.id))).all()
        await message.answer("\n".join(f"{r.id} · {escape(r.name)}" for r in rows) or "دسته‌ای ثبت نشده است.")
        return
    if len(name) > 128:
        await message.answer("نام دسته بیش از حد طولانی است.")
        return
    category = Category(name=name, slug=uuid4().hex)
    session.add(category)
    await session.commit()
    await message.answer(f"دسته ثبت شد. <code>{category.id}</code>")


@router.message(Command("categorize"), IsAdmin())
async def assign_category(message: Message, command: CommandObject, session):
    args = (command.args or "").split()
    if len(args) != 2 or not all(a.isascii() and a.isdigit() and len(a) < 10 for a in args):
        await message.answer("/categorize PRODUCT_ID CATEGORY_ID")
        return
    product = await session.get(Product, int(args[0]))
    category = await session.get(Category, int(args[1]))
    if not product or not category:
        await message.answer("محصول یا دسته پیدا نشد.")
        return
    product.category_id = category.id
    await session.commit()
    await message.answer("دسته محصول تغییر کرد.")
