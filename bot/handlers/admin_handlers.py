from __future__ import annotations

import asyncio
import logging
import secrets
from decimal import Decimal, InvalidOperation

from aiogram import Bot, F, Router, html
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bot.filters.admin_filter import IsAdmin
from bot.keyboards.admin_kb import (
    get_admin_leads_kb,
    get_admin_main_kb,
    get_admin_products_kb,
    get_broadcast_confirm_kb,
    get_cancel_kb,
    get_lead_action_kb,
    get_licenses_select_product_kb,
    get_product_manage_kb,
)
from bot.states.admin import (
    AddLicenseSG,
    AddProductSG,
    BroadcastSG,
    EditProductSG,
)
from database.models import (
    ConsultationLead,
    Invoice,
    InvoiceStatus,
    LeadStatus,
    License,
    Product,
    User,
    WithdrawalRequest,
    WithdrawalStatus,
)

logger = logging.getLogger(__name__)

router = Router()
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


# ---------------------------------------------------------------------------
# Background Task: Broadcast
# ---------------------------------------------------------------------------

async def _run_broadcast_task(
        bot: Bot,
        users: list[int],
        from_chat_id: int,
        msg_id: int,
        admin_chat_id: int,
) -> None:
    """Send broadcast message to all users in background."""
    success_count = 0
    fail_count = 0

    for user_id in users:
        try:
            await bot.copy_message(
                chat_id=user_id,
                from_chat_id=from_chat_id,
                message_id=msg_id,
            )
            success_count += 1
            await asyncio.sleep(0.04)  # Rate limit: ~25 msg/s
        except Exception:
            fail_count += 1

    try:
        await bot.send_message(
            chat_id=admin_chat_id,
            text=(
                f"📢 <b>پایان ارسال همگانی!</b>\n\n"
                f"✅ ارسال موفق: <b>{success_count}</b>\n"
                f"❌ ناموفق / مسدودشده: <b>{fail_count}</b>"
            ),
        )
    except Exception as exc:
        logger.error("Failed to send broadcast summary to admin %s: %s", admin_chat_id, exc)


# ---------------------------------------------------------------------------
# 1. Main Navigation & Cancellation
# ---------------------------------------------------------------------------

@router.message(Command("admin"))
@router.message(F.text.contains("پنل مدیریت"))
async def admin_panel(message: Message, state: FSMContext) -> None:
    """Enter admin panel via /admin or reply menu button."""
    await state.clear()
    await message.answer(
        "👨‍💼 <b>به پنل مدیریت خوش آمدید.</b>",
        reply_markup=get_admin_main_kb(),
    )


@router.callback_query(F.data.in_({"admin_main", "admin:main"}))
async def back_to_admin_main(call: CallbackQuery, state: FSMContext) -> None:
    """Return to main admin menu."""
    await state.clear()
    await call.message.edit_text(
        "👨‍💼 <b>پنل مدیریت:</b>",
        reply_markup=get_admin_main_kb(),
    )
    await call.answer()


@router.callback_query(F.data.in_({"admin_cancel", "admin:cancel"}))
async def cancel_action(call: CallbackQuery, state: FSMContext) -> None:
    """Cancel current operation."""
    await state.clear()
    await call.message.edit_text(
        "❌ عملیات لغو شد.",
        reply_markup=get_admin_main_kb(),
    )
    await call.answer()


# ---------------------------------------------------------------------------
# 2. System Stats
# ---------------------------------------------------------------------------

@router.callback_query(F.data.in_({"admin_stats", "admin:stats"}))
async def show_stats(call: CallbackQuery, session: AsyncSession) -> None:
    """Show global system stats."""
    user_count = (await session.execute(select(func.count(User.id)))).scalar() or 0
    order_count = (await session.execute(select(func.count(Invoice.id)))).scalar() or 0

    total_irr_raw = (
                        await session.execute(
                            select(func.sum(Invoice.amount_irr)).where(Invoice.status == InvoiceStatus.PAID)
                        )
                    ).scalar() or 0
    total_irr = int(total_irr_raw)

    total_usdt_raw = (
                         await session.execute(
                             select(func.sum(Invoice.amount_usdt)).where(Invoice.status == InvoiceStatus.PAID)
                         )
                     ).scalar() or 0
    total_usdt = Decimal(str(total_usdt_raw))

    sold_licenses = (
                        await session.execute(
                            select(func.count(License.id)).where(License.is_used.is_(True))
                        )
                    ).scalar() or 0

    available_licenses = (
                             await session.execute(
                                 select(func.count(License.id)).where(License.is_used.is_(False))
                             )
                         ).scalar() or 0

    pending_withdrawals = (
                              await session.execute(
                                  select(func.count(WithdrawalRequest.id)).where(
                                      WithdrawalRequest.status == WithdrawalStatus.PENDING
                                  )
                              )
                          ).scalar() or 0

    text = (
        f"📊 <b>آمار و گزارشات سیستم</b>\n\n"
        f"👥 کل کاربران: <b>{user_count:,}</b>\n"
        f"🧾 کل فاکتورها: <b>{order_count:,}</b>\n\n"
        f"🔑 لایسنس‌های فروخته‌شده: <b>{sold_licenses:,}</b>\n"
        f"🟢 لایسنس‌های موجود: <b>{available_licenses:,}</b>\n\n"
        f"⏳ درخواست‌های برداشت در انتظار تسویه: <b>{pending_withdrawals:,}</b>\n\n"
        f"💰 <b>کل درآمد تاییدشده:</b>\n"
        f"  ▫️ ریالی: <b>{total_irr:,} تومان</b>\n"
        f"  ▫️ تتری: <b>{total_usdt:,.2f} USDT</b>"
    )

    await call.message.edit_text(text, reply_markup=get_admin_main_kb())
    await call.answer()


# ---------------------------------------------------------------------------
# 3. Product Management (Viewing, Editing, Deleting)
# ---------------------------------------------------------------------------

@router.callback_query(F.data.in_({"admin_products", "admin:products"}))
async def show_admin_products(call: CallbackQuery, session: AsyncSession) -> None:
    """Show list of all products."""
    products = (await session.execute(select(Product).order_by(Product.id))).scalars().all()
    await call.message.edit_text(
        "📦 <b>لیست محصولات:</b>\n"
        "جهت ویرایش، فعال/غیرفعال‌سازی، حذف یا افزودن لایسنس روی محصول کلیک کنید.",
        reply_markup=get_admin_products_kb(products),
    )
    await call.answer()


@router.callback_query(F.data.startswith(("prod_manage:", "admin:product:view:")))
async def manage_product(call: CallbackQuery, session: AsyncSession) -> None:
    """View details of a single product."""
    prod_id = int(call.data.split(":")[-1])
    product = await session.scalar(select(Product).where(Product.id == prod_id))

    if not product:
        await call.answer("❌ محصول یافت نشد.", show_alert=True)
        return

    unused_licenses = (
                          await session.execute(
                              select(func.count(License.id)).where(
                                  License.product_id == prod_id, License.is_used.is_(False)
                              )
                          )
                      ).scalar() or 0

    description_text = (
        product.description
        if product.description and product.description.strip() not in ("-", "")
        else "ثبت نشده"
    )

    price_usdt_str = f"{Decimal(str(product.price_usdt)):,.2f}" if product.price_usdt is not None else "0.00"

    text = (
        f"📦 <b>نام محصول:</b> {html.quote(product.title)}\n"
        f"📝 <b>توضیحات:</b> {html.quote(description_text)}\n"
        f"💵 <b>قیمت ریالی:</b> {int(product.price_irr):,} تومان\n"
        f"🪙 <b>قیمت تتری:</b> {price_usdt_str} USDT\n"
        f"🔘 <b>وضعیت:</b> {'🟢 فعال' if product.is_active else '🔴 غیرفعال'}\n\n"
        f"🔑 <b>موجودی لایسنس‌های آماده:</b> <code>{unused_licenses}</code> عدد"
    )

    await call.message.edit_text(
        text,
        reply_markup=get_product_manage_kb(product.id, product.is_active),
    )
    await call.answer()


@router.callback_query(F.data.startswith("prod_toggle:"))
async def toggle_product_status(call: CallbackQuery, session: AsyncSession) -> None:
    """Toggle active/inactive status of product."""
    prod_id = int(call.data.split(":")[-1])
    product = await session.scalar(select(Product).where(Product.id == prod_id))

    if not product:
        await call.answer("❌ محصول یافت نشد.", show_alert=True)
        return

    product.is_active = not product.is_active
    await session.commit()
    await call.answer(
        f"وضعیت محصول به {'فعال 🟢' if product.is_active else 'غیرفعال 🔴'} تغییر کرد.",
        show_alert=False,
    )
    await manage_product(call, session)


# --- Edit Product Details ---

@router.callback_query(F.data.startswith("prod_edit_name:"))
async def start_edit_name(call: CallbackQuery, state: FSMContext) -> None:
    prod_id = int(call.data.split(":")[-1])
    await state.update_data(product_id=prod_id)
    await state.set_state(EditProductSG.title)
    await call.message.edit_text(
        "✏️ لطفاً <b>نام جدید محصول</b> را وارد کنید:",
        reply_markup=get_cancel_kb(),
    )
    await call.answer()


@router.message(EditProductSG.title)
async def process_edit_name(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if not message.text or not message.text.strip():
        await message.answer(
            "❌ لطفاً نام محصول را به‌صورت متنی وارد کنید:",
            reply_markup=get_cancel_kb(),
        )
        return

    data = await state.get_data()
    prod_id: int = data["product_id"]
    new_title = message.text.strip()

    await session.execute(update(Product).where(Product.id == prod_id).values(title=new_title))
    await session.commit()
    await state.clear()

    await message.answer(
        f"✅ نام محصول به <b>{html.quote(new_title)}</b> تغییر یافت.",
        reply_markup=get_admin_main_kb(),
    )


@router.callback_query(F.data.startswith("prod_edit_desc:"))
async def start_edit_desc(call: CallbackQuery, state: FSMContext) -> None:
    prod_id = int(call.data.split(":")[-1])
    await state.update_data(product_id=prod_id)
    await state.set_state(EditProductSG.description)
    await call.message.edit_text(
        "📝 لطفاً <b>توضیحات جدید محصول</b> را وارد کنید\n"
        "(برای پاک‌کردن توضیحات، کاراکتر '-' را ارسال کنید):",
        reply_markup=get_cancel_kb(),
    )
    await call.answer()


@router.message(EditProductSG.description)
async def process_edit_desc(message: Message, state: FSMContext, session: AsyncSession) -> None:
    if not message.text:
        await message.answer(
            "❌ لطفاً توضیحات متنی وارد کنید (یا '-' برای خالی‌کردن):",
            reply_markup=get_cancel_kb(),
        )
        return

    data = await state.get_data()
    prod_id: int = data["product_id"]
    raw = message.text.strip()
    new_desc: str | None = None if raw == "-" else raw

    await session.execute(
        update(Product).where(Product.id == prod_id).values(description=new_desc)
    )
    await session.commit()
    await state.clear()

    await message.answer(
        "✅ توضیحات محصول با موفقیت به‌روزرسانی شد.",
        reply_markup=get_admin_main_kb(),
    )


@router.callback_query(F.data.startswith("prod_edit_irr:"))
async def start_edit_irr(call: CallbackQuery, state: FSMContext) -> None:
    prod_id = int(call.data.split(":")[-1])
    await state.update_data(product_id=prod_id)
    await state.set_state(EditProductSG.price_irr)
    await call.message.edit_text(
        "💵 لطفاً <b>قیمت جدید به تومان (ریالی)</b> را به‌صورت عدد وارد کنید:",
        reply_markup=get_cancel_kb(),
    )
    await call.answer()


@router.message(EditProductSG.price_irr)
async def process_edit_irr(message: Message, state: FSMContext, session: AsyncSession) -> None:
    raw = (message.text or "").strip().replace(",", "").replace("،", "")
    try:
        new_price = Decimal(raw)
        if new_price < 0:
            raise ValueError()
    except Exception:
        await message.answer(
            "❌ لطفاً یک عدد معتبر وارد کنید:",
            reply_markup=get_cancel_kb(),
        )
        return

    data = await state.get_data()
    prod_id: int = data["product_id"]

    await session.execute(
        update(Product).where(Product.id == prod_id).values(price_irr=float(new_price))
    )
    await session.commit()
    await state.clear()

    await message.answer(
        f"✅ قیمت ریالی محصول به <b>{int(new_price):,} تومان</b> تغییر یافت.",
        reply_markup=get_admin_main_kb(),
    )


@router.callback_query(F.data.startswith("prod_edit_usdt:"))
async def start_edit_usdt(call: CallbackQuery, state: FSMContext) -> None:
    prod_id = int(call.data.split(":")[-1])
    await state.update_data(product_id=prod_id)
    await state.set_state(EditProductSG.price_usdt)
    await call.message.edit_text(
        "🪙 لطفاً <b>قیمت جدید تتری (USDT)</b> را وارد کنید:\nمثال: 3.50",
        reply_markup=get_cancel_kb(),
    )
    await call.answer()


@router.message(EditProductSG.price_usdt)
async def process_edit_usdt(message: Message, state: FSMContext, session: AsyncSession) -> None:
    raw = (message.text or "").strip()
    try:
        new_price = Decimal(raw)
        if new_price < 0:
            raise ValueError()
    except (InvalidOperation, ValueError):
        await message.answer(
            "❌ لطفاً قیمت تتری را به‌صورت عدد مثبت وارد کنید (مثال: 2.50):",
            reply_markup=get_cancel_kb(),
        )
        return

    data = await state.get_data()
    prod_id: int = data["product_id"]

    await session.execute(
        update(Product).where(Product.id == prod_id).values(price_usdt=float(new_price))
    )
    await session.commit()
    await state.clear()

    await message.answer(
        f"✅ قیمت تتری محصول به <b>{new_price} USDT</b> تغییر یافت.",
        reply_markup=get_admin_main_kb(),
    )


# --- Delete Product ---

@router.callback_query(F.data.startswith("prod_delete_ask:"))
async def ask_delete_product(call: CallbackQuery, session: AsyncSession) -> None:
    prod_id = int(call.data.split(":")[-1])
    product = await session.scalar(select(Product).where(Product.id == prod_id))

    if not product:
        await call.answer("❌ محصول یافت نشد.", show_alert=True)
        return

    builder = InlineKeyboardBuilder()
    builder.button(
        text="⚠️ بله، حذف کامل شود",
        callback_data=f"prod_delete_confirm:{prod_id}",
    )
    builder.button(text="❌ انصراف", callback_data=f"prod_manage:{prod_id}")
    builder.adjust(1)

    await call.message.edit_text(
        f"🚨 <b>آیا از حذف کامل محصول «{html.quote(product.title)}» اطمینان دارید؟</b>\n\n"
        f"⚠️ <i>با حذف محصول، تمام لایسنس‌های مرتبط نیز پاک خواهند شد.</i>",
        reply_markup=builder.as_markup(),
    )
    await call.answer()


@router.callback_query(F.data.startswith("prod_delete_confirm:"))
async def confirm_delete_product(call: CallbackQuery, session: AsyncSession) -> None:
    prod_id = int(call.data.split(":")[-1])
    product = await session.scalar(select(Product).where(Product.id == prod_id))

    if not product:
        await call.answer("❌ محصول یافت نشد.", show_alert=True)
        return

    try:
        await session.execute(delete(License).where(License.product_id == prod_id))
        await session.delete(product)
        await session.commit()
        await call.answer("✅ محصول با موفقیت حذف شد.")
        await show_admin_products(call, session)
    except Exception as exc:
        await session.rollback()
        logger.error("Failed to delete product %s: %s", prod_id, exc)
        await call.answer(
            "❌ خطا در حذف محصول. ممکن است فاکتورهای وابسته وجود داشته باشند.",
            show_alert=True,
        )


# ---------------------------------------------------------------------------
# 4. FSM: Add New Product
# ---------------------------------------------------------------------------

@router.callback_query(F.data.in_({"prod_add", "admin:product:add"}))
async def start_add_product(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(AddProductSG.title)
    await call.message.edit_text(
        "➕ <b>افزودن محصول جدید</b>\n\nلطفاً <b>نام محصول</b> را وارد کنید:",
        reply_markup=get_cancel_kb(),
    )
    await call.answer()


@router.message(AddProductSG.title)
async def process_prod_name(message: Message, state: FSMContext) -> None:
    if not message.text or not message.text.strip():
        await message.answer(
            "❌ لطفاً نام محصول را به‌صورت متنی وارد کنید:",
            reply_markup=get_cancel_kb(),
        )
        return

    await state.update_data(title=message.text.strip())
    await state.set_state(AddProductSG.description)
    await message.answer(
        "لطفاً <b>توضیحات محصول</b> را وارد کنید\n(برای رد کردن '-' ارسال کنید):",
        reply_markup=get_cancel_kb(),
    )


@router.message(AddProductSG.description)
async def process_prod_desc(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer(
            "❌ لطفاً توضیحات متنی وارد کنید (یا '-' برای رد کردن):",
            reply_markup=get_cancel_kb(),
        )
        return

    raw = message.text.strip()
    await state.update_data(description=None if raw == "-" else raw)
    await state.set_state(AddProductSG.price_irr)
    await message.answer(
        "لطفاً <b>قیمت به تومان (ریالی)</b> را به‌صورت عدد وارد کنید:\nمثال: 150000",
        reply_markup=get_cancel_kb(),
    )


@router.message(AddProductSG.price_irr)
async def process_prod_price_irr(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip().replace(",", "").replace("،", "")
    try:
        price_irr = Decimal(raw)
        if price_irr < 0:
            raise ValueError()
    except Exception:
        await message.answer(
            "❌ لطفاً یک عدد معتبر وارد کنید:",
            reply_markup=get_cancel_kb(),
        )
        return

    await state.update_data(price_irr=float(price_irr))
    await state.set_state(AddProductSG.price_usdt)
    await message.answer(
        "لطفاً <b>قیمت تتری (USDT)</b> را وارد کنید:\nمثال: 2.50",
        reply_markup=get_cancel_kb(),
    )


@router.message(AddProductSG.price_usdt)
async def process_prod_price_usdt(
        message: Message, state: FSMContext, session: AsyncSession
) -> None:
    raw = (message.text or "").strip()
    try:
        price_usdt = Decimal(raw)
        if price_usdt < 0:
            raise ValueError()
    except Exception:
        await message.answer(
            "❌ لطفاً قیمت تتری را به‌صورت عددی وارد کنید (مثال: 2.50):",
            reply_markup=get_cancel_kb(),
        )
        return

    data = await state.get_data()
    title_val = data["title"]

    random_hex = secrets.token_hex(4)
    slug = f"prod-{random_hex}"

    new_product = Product(
        title=title_val,
        slug=slug,
        description=data.get("description"),
        price_irr=data["price_irr"],
        price_usdt=float(price_usdt),
        is_active=True,
    )
    session.add(new_product)
    await session.commit()
    await state.clear()

    await message.answer(
        f"✅ محصول <b>{html.quote(new_product.title)}</b> با موفقیت ایجاد شد.",
        reply_markup=get_admin_main_kb(),
    )


# ---------------------------------------------------------------------------
# 5. Licenses Management
# ---------------------------------------------------------------------------

@router.callback_query(F.data.in_({"admin_licenses_main", "admin:licenses"}))
async def show_licenses_menu(call: CallbackQuery, session: AsyncSession) -> None:
    """Select a product to view or add licenses."""
    products = (await session.execute(select(Product).order_by(Product.id))).scalars().all()

    if not products:
        await call.answer("هیچ محصولی ثبت نشده است.", show_alert=True)
        return

    await call.message.edit_text(
        "🔑 جهت مشاهده یا افزودن لایسنس، محصول مورد نظر را انتخاب کنید:",
        reply_markup=get_licenses_select_product_kb(products),
    )
    await call.answer()


@router.callback_query(F.data.startswith(("lic_prod_select:", "admin:lic:select:", "lic_add_to:")))
async def start_add_license(
        call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    """Start bulk license upload for product."""
    prod_id = int(call.data.split(":")[-1])
    product = await session.scalar(select(Product).where(Product.id == prod_id))

    if not product:
        await call.answer("❌ محصول یافت نشد.", show_alert=True)
        return

    await state.update_data(product_id=prod_id)
    await state.set_state(AddLicenseSG.licenses_text)

    await call.message.edit_text(
        f"🔑 <b>افزودن لایسنس برای:</b> {html.quote(product.title)}\n\n"
        f"لطفاً کدهای لایسنس را ارسال کنید.\n"
        f"⚠️ <b>هر لایسنس را در یک خط مجزا بنویسید.</b>",
        reply_markup=get_cancel_kb(),
    )
    await call.answer()


@router.message(AddLicenseSG.licenses_text)
async def process_bulk_licenses(
        message: Message, state: FSMContext, session: AsyncSession
) -> None:
    """Save submitted licenses."""
    if not message.text:
        await message.answer(
            "❌ لطفاً کدهای لایسنس را به‌صورت متنی ارسال کنید:",
            reply_markup=get_cancel_kb(),
        )
        return

    lines = [line.strip() for line in message.text.split("\n") if line.strip()]
    if not lines:
        await message.answer(
            "❌ هیچ کد لایسنس معتبری دریافت نشد. دوباره ارسال کنید:",
            reply_markup=get_cancel_kb(),
        )
        return

    data = await state.get_data()
    prod_id: int = data["product_id"]

    new_licenses = [
        License(product_id=prod_id, key=code, is_used=False)
        for code in lines
    ]
    session.add_all(new_licenses)
    await session.commit()
    await state.clear()

    await message.answer(
        f"🎉 <b>{len(new_licenses)} عدد لایسنس جدید با موفقیت به دیتابیس اضافه شد.</b>",
        reply_markup=get_admin_main_kb(),
    )


# ---------------------------------------------------------------------------
# 6. Consultation Leads
# ---------------------------------------------------------------------------

LEAD_STATUS_MAP: dict[LeadStatus, str] = {
    LeadStatus.NEW: "🆕 جدید",
    LeadStatus.PENDING_ADMIN: "⏳ در انتظار بررسی",
    LeadStatus.IN_PROGRESS: "⏳ در حال بررسی",
    LeadStatus.DONE: "✅ بررسی شد",
    LeadStatus.REJECTED: "❌ رد شده",
    LeadStatus.ANSWERED: "✅ پاسخ داده شده",
}


@router.callback_query(F.data.in_({"admin_leads", "admin:consultations"}))
async def show_leads(call: CallbackQuery, session: AsyncSession) -> None:
    """Show consultation leads."""
    stmt = (
        select(ConsultationLead)
        .order_by(ConsultationLead.created_at.desc())
        .limit(15)
    )
    leads = (await session.execute(stmt)).scalars().all()

    if not leads:
        await call.answer("هیچ درخواستی ثبت نشده است.", show_alert=True)
        return

    await call.message.edit_text(
        "📞 <b>آخرین درخواست‌های مشاوره:</b>",
        reply_markup=get_admin_leads_kb(leads),
    )
    await call.answer()


@router.callback_query(F.data.startswith("lead_view:"))
async def view_lead(call: CallbackQuery, session: AsyncSession) -> None:
    """View details of a single consultation lead."""
    lead_id = int(call.data.split(":")[-1])
    lead = await session.scalar(
        select(ConsultationLead).where(ConsultationLead.id == lead_id)
    )

    if not lead:
        await call.answer("❌ درخواست یافت نشد.", show_alert=True)
        return

    status_display = LEAD_STATUS_MAP.get(lead.status, str(lead.status))

    text = (
        f"👤 <b>درخواست مشاوره #{lead.id}</b>\n\n"
        f"👤 <b>نام:</b> {html.quote(lead.full_name)}\n"
        f"📞 <b>شماره تماس:</b> <code>{html.quote(lead.phone or 'ثبت نشده')}</code>\n"
        f"🎯 <b>موضوع:</b> {html.quote(lead.topic or 'عمومی')}\n"
        f"📝 <b>توضیحات:</b> {html.quote(lead.notes or '-')}\n"
        f"📌 <b>وضعیت:</b> {html.quote(status_display)}"
    )

    await call.message.edit_text(text, reply_markup=get_lead_action_kb(lead_id))
    await call.answer()


@router.callback_query(F.data.startswith("lead_status:"))
async def update_lead_status(call: CallbackQuery, session: AsyncSession) -> None:
    """Update status of consultation lead."""
    parts = call.data.split(":")
    lead_id = int(parts[1])
    status_str = parts[2]

    try:
        new_status = LeadStatus(status_str)
    except ValueError:
        await call.answer("❌ وضعیت نامعتبر است.", show_alert=True)
        return

    lead = await session.scalar(
        select(ConsultationLead).where(ConsultationLead.id == lead_id)
    )
    if not lead:
        await call.answer("❌ درخواست یافت نشد.", show_alert=True)
        return

    await session.execute(
        update(ConsultationLead)
        .where(ConsultationLead.id == lead_id)
        .values(status=new_status)
    )
    await session.commit()
    await call.answer("✅ وضعیت درخواست با موفقیت به روز شد.")
    await show_leads(call, session)


# ---------------------------------------------------------------------------
# 7. Broadcast System
# ---------------------------------------------------------------------------

@router.callback_query(F.data.in_({"admin_broadcast", "admin:broadcast"}))
async def start_broadcast(call: CallbackQuery, state: FSMContext) -> None:
    """Start broadcast FSM flow."""
    await state.set_state(BroadcastSG.message)
    await call.message.edit_text(
        "📢 <b>ارسال پیام همگانی</b>\n\n"
        "پیام خود را ارسال کنید (متن، تصویر + کپشن و غیره).\n"
        "این پیام عیناً برای تمام کاربران ارسال خواهد شد.",
        reply_markup=get_cancel_kb(),
    )
    await call.answer()


@router.message(BroadcastSG.message)
async def receive_broadcast_message(message: Message, state: FSMContext) -> None:
    """Receive broadcast message and ask confirmation."""
    await state.update_data(
        broadcast_msg_id=message.message_id,
        from_chat_id=message.chat.id,
    )
    await state.set_state(BroadcastSG.confirm)
    await message.answer(
        "❓ <b>آیا از ارسال این پیام به تمامی کاربران اطمینان دارید؟</b>",
        reply_markup=get_broadcast_confirm_kb(),
    )


@router.callback_query(BroadcastSG.confirm, F.data == "broadcast_confirm")
async def confirm_broadcast(
        call: CallbackQuery, state: FSMContext, session: AsyncSession
) -> None:
    """Execute broadcast in background."""
    data = await state.get_data()
    msg_id: int = data["broadcast_msg_id"]
    from_chat_id: int = data["from_chat_id"]
    await state.clear()

    users = (
        await session.execute(
            select(User.telegram_id).where(User.is_banned.is_(False))
        )
    ).scalars().all()

    await call.message.edit_text(
        f"⏳ <b>ارسال همگانی در پس‌زمینه آغاز شد.</b>\n"
        f"پیام شما به <b>{len(users)}</b> کاربر ارسال می‌شود.\n"
        f"گزارش نهایی پس از اتمام برای شما ارسال خواهد شد.",
        reply_markup=get_admin_main_kb(),
    )
    await call.answer()

    bot = call.bot
    if bot is None:
        return

    asyncio.create_task(
        _run_broadcast_task(
            bot=bot,
            users=list(users),
            from_chat_id=from_chat_id,
            msg_id=msg_id,
            admin_chat_id=call.from_user.id,
        )
    )


# ---------------------------------------------------------------------------
# 8. Withdrawal Requests Management
# ---------------------------------------------------------------------------

@router.callback_query(F.data.in_({"admin_withdrawals", "admin:withdrawals"}))
async def show_withdrawals(call: CallbackQuery, session: AsyncSession) -> None:
    """Show list of pending withdrawal requests."""
    stmt = (
        select(WithdrawalRequest)
        .where(WithdrawalRequest.status == WithdrawalStatus.PENDING)
        .order_by(WithdrawalRequest.created_at.desc())
    )
    requests = (await session.execute(stmt)).scalars().all()

    if not requests:
        await call.answer("هیچ درخواست برداشتی در انتظار تسویه نیست.", show_alert=True)
        return

    builder = InlineKeyboardBuilder()
    for req in requests:
        method_label = "TRC20" if req.payout_method == "payout_trc20" else "شبا"
        builder.button(
            text=f"⏳ #{req.id} | {int(req.amount):,} تومان ({method_label})",
            callback_data=f"withdrawal_view:{req.id}",
        )
    builder.button(text="🔙 بازگشت", callback_data="admin_main")
    builder.adjust(1)

    await call.message.edit_text(
        "📤 <b>لیست درخواست‌های برداشت در انتظار تسویه:</b>\n"
        "جهت بررسی و تعیین تکلیف روی درخواست موردنظر کلیک کنید:",
        reply_markup=builder.as_markup(),
    )
    await call.answer()


@router.callback_query(F.data.startswith("withdrawal_view:"))
async def view_withdrawal(call: CallbackQuery, session: AsyncSession) -> None:
    """View details of a single withdrawal request."""
    req_id = int(call.data.split(":")[-1])
    req = await session.scalar(
        select(WithdrawalRequest).where(WithdrawalRequest.id == req_id)
    )

    if not req:
        await call.answer("❌ درخواست یافت نشد.", show_alert=True)
        return

    user = await session.scalar(select(User).where(User.id == req.user_id))
    user_info = (
        f"<code>{user.telegram_id}</code> (@{user.username})"
        if user and user.username
        else f"<code>{user.telegram_id if user else 'نامشخص'}</code>"
    )

    method_title = "TRC20 (ترون)" if req.payout_method == "payout_trc20" else "شماره شبا"

    text = (
        f"📤 <b>جزئیات درخواست برداشت #{req.id}</b>\n\n"
        f"👤 <b>کاربر:</b> {user_info}\n"
        f"💰 <b>مبلغ:</b> <b>{int(req.amount):,} تومان</b>\n"
        f"💳 <b>روش تسویه:</b> {method_title}\n"
        f"📍 <b>آدرس/شبا:</b> <code>{req.payout_address}</code>\n"
        f"📌 <b>وضعیت:</b> {req.status.value if hasattr(req.status, 'value') else req.status}"
    )

    builder = InlineKeyboardBuilder()
    if req.status == WithdrawalStatus.PENDING:
        builder.button(text="✅ تأیید و پرداخت شد", callback_data=f"withdrawal_approve:{req.id}")
        builder.button(text="❌ رد و عودت وجه", callback_data=f"withdrawal_reject:{req.id}")
    builder.button(text="🔙 بازگشت به لیست", callback_data="admin_withdrawals")
    builder.adjust(2, 1)

    await call.message.edit_text(text, parse_mode="HTML", reply_markup=builder.as_markup())
    await call.answer()


@router.callback_query(F.data.startswith("withdrawal_approve:"))
async def approve_withdrawal(call: CallbackQuery, session: AsyncSession, bot: Bot) -> None:
    """Approve a pending withdrawal request."""
    req_id = int(call.data.split(":")[-1])
    req = await session.scalar(
        select(WithdrawalRequest).where(WithdrawalRequest.id == req_id).with_for_update()
    )

    if not req or req.status != WithdrawalStatus.PENDING:
        await call.answer("❌ این درخواست معتبر نیست یا قبلاً تعیین تکلیف شده است.", show_alert=True)
        return

    req.status = WithdrawalStatus.APPROVED
    await session.commit()

    user = await session.scalar(select(User).where(User.id == req.user_id))
    if user:
        try:
            await bot.send_message(
                chat_id=user.telegram_id,
                text=(
                    f"🎉 <b>درخواست برداشت شما واریز شد!</b>\n\n"
                    f"🆔 کد پیگیری: <code>{req.id}</code>\n"
                    f"💰 مبلغ: <b>{int(req.amount):,} تومان</b>\n\n"
                    f"✅ مبلغ درخواستی با موفقیت به حساب/کیف‌پول شما واریز گردید."
                ),
                parse_mode="HTML",
            )
        except Exception as exc:
            logger.error("Failed to send withdrawal approval notice to user %s: %s", user.telegram_id, exc)

    await call.answer("✅ درخواست تسویه شد و پیام واریز برای کاربر ارسال گردید.", show_alert=True)
    await show_withdrawals(call, session)


@router.callback_query(F.data.startswith("withdrawal_reject:"))
async def reject_withdrawal(call: CallbackQuery, session: AsyncSession, bot: Bot) -> None:
    """Reject a pending withdrawal request and refund wallet balance."""
    req_id = int(call.data.split(":")[-1])
    req = await session.scalar(
        select(WithdrawalRequest).where(WithdrawalRequest.id == req_id).with_for_update()
    )

    if not req or req.status != WithdrawalStatus.PENDING:
        await call.answer("❌ این درخواست معتبر نیست یا قبلاً تعیین تکلیف شده است.", show_alert=True)
        return

    user = await session.scalar(select(User).where(User.id == req.user_id).with_for_update())

    req.status = WithdrawalStatus.REJECTED
    if user:
        user.wallet_balance += req.amount

    await session.commit()

    if user:
        try:
            await bot.send_message(
                chat_id=user.telegram_id,
                text=(
                    f"❌ <b>درخواست برداشت شما رد شد.</b>\n\n"
                    f"🆔 کد پیگیری: <code>{req.id}</code>\n"
                    f"💰 مبلغ: <b>{int(req.amount):,} تومان</b>\n\n"
                    f"🔄 مبلغ درخواستی به موجودی کیف پول شما بازگردانده شد."
                ),
                parse_mode="HTML",
            )
        except Exception as exc:
            logger.error("Failed to send withdrawal rejection notice to user %s: %s", user.telegram_id, exc)

    await call.answer("❌ درخواست رد شد و مبلغ به کیف پول کاربر عودت داده شد.", show_alert=True)
    await show_withdrawals(call, session)