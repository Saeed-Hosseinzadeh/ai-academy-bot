# bot/handlers/admin_handlers.py

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bot.filters.admin_filter import AdminFilter
from bot.keyboards.admin_kb import (
    get_admin_leads_kb,
    get_admin_main_kb,
    get_admin_products_kb,
    get_lead_action_kb,
)
from database.models import ConsultationLead, Invoice, Product, User, LeadStatus

router = Router()
router.message.filter(AdminFilter())
router.callback_query.filter(AdminFilter())


@router.message(Command("admin"))
@router.message(F.text.lower().in_({"admin", "/admin"}))
async def admin_panel(message: Message) -> None:
    await message.answer("به پنل مدیریت خوش آمدید:", reply_markup=get_admin_main_kb())


@router.callback_query(F.data == "admin_main")
async def back_to_admin_main(call: CallbackQuery) -> None:
    await call.message.edit_text("پنل مدیریت:", reply_markup=get_admin_main_kb())
    await call.answer()


@router.callback_query(F.data == "admin_stats")
async def show_stats(call: CallbackQuery, session: AsyncSession) -> None:
    user_count = (await session.execute(select(func.count(User.id)))).scalar() or 0
    order_count = (await session.execute(select(func.count(Invoice.id)))).scalar() or 0

    await call.message.edit_text(
        f"📊 <b>آمار کلی سیستم</b>\n\n"
        f"👥 تعداد کاربران: <b>{user_count}</b>\n"
        f"🧾 تعداد سفارشات: <b>{order_count}</b>",
        reply_markup=get_admin_main_kb(),
    )
    await call.answer()


@router.callback_query(F.data == "admin_leads")
async def show_leads(call: CallbackQuery, session: AsyncSession) -> None:
    stmt = select(ConsultationLead).order_by(ConsultationLead.created_at.desc()).limit(10)
    leads = (await session.execute(stmt)).scalars().all()

    if not leads:
        await call.answer("درخواستی یافت نشد.", show_alert=True)
        return

    await call.message.edit_text("لیست آخرین درخواست‌های مشاوره:", reply_markup=get_admin_leads_kb(leads))
    await call.answer()


@router.callback_query(F.data.startswith("lead_view:"))
async def view_lead(call: CallbackQuery, session: AsyncSession) -> None:
    try:
        lead_id = int(call.data.split(":")[1])
    except (IndexError, ValueError):
        await call.answer("شناسه نامعتبر است.", show_alert=True)
        return

    lead = await session.scalar(select(ConsultationLead).where(ConsultationLead.id == lead_id))
    if lead is None:
        await call.answer("این درخواست یافت نشد.", show_alert=True)
        return

    note = lead.user_answers.get("note", "-") if lead.user_answers else "-"
    text = (
        f"👤 <b>درخواست مشاوره #{lead.id}</b>\n\n"
        f"📞 <b>شماره:</b> <code>{lead.phone_number}</code>\n"
        f"🎯 <b>نوع:</b> {lead.consultation_type}\n"
        f"📝 <b>توضیحات:</b> {note}\n"
        f"📌 <b>وضعیت فعلی:</b> {lead.status}"
    )

    await call.message.edit_text(text, reply_markup=get_lead_action_kb(lead_id))
    await call.answer()


@router.callback_query(F.data.startswith("lead_status:"))
async def update_lead_status(call: CallbackQuery, session: AsyncSession) -> None:
    try:
        _, lead_id, status = call.data.split(":")
        lead_id_int = int(lead_id)
        allowed = {LeadStatus.PENDING_ADMIN.value, LeadStatus.ANSWERED.value}
        if status not in allowed:
            raise ValueError
    except ValueError:
        await call.answer("وضعیت نامعتبر است.", show_alert=True)
        return

    await session.execute(
        update(ConsultationLead)
        .where(ConsultationLead.id == lead_id_int)
        .values(status=status)
    )
    await session.commit()
    await call.answer("وضعیت درخواست بروزرسانی شد.")
    await show_leads(call, session)


@router.callback_query(F.data == "admin_products")
async def show_admin_products(call: CallbackQuery, session: AsyncSession) -> None:
    products = (await session.execute(select(Product))).scalars().all()
    if not products:
        await call.answer("محصولی در دیتابیس ثبت نشده است.", show_alert=True)
        return

    await call.message.edit_text(
        "لیست محصولات (جهت فعال/غیرفعال‌سازی کلیک کنید):",
        reply_markup=get_admin_products_kb(products),
    )
    await call.answer()


@router.callback_query(F.data.startswith("prod_toggle:"))
async def toggle_product_status(call: CallbackQuery, session: AsyncSession) -> None:
    try:
        prod_id = int(call.data.split(":")[1])
    except (IndexError, ValueError):
        await call.answer("شناسه محصول نامعتبر است.", show_alert=True)
        return

    product = await session.scalar(select(Product).where(Product.id == prod_id))
    if product is None:
        await call.answer("محصول یافت نشد.", show_alert=True)
        return

    product.is_active = not product.is_active
    await session.commit()
    await call.answer(
        f"وضعیت {product.name} به {'فعال' if product.is_active else 'غیرفعال'} تغییر یافت."
    )
    await show_admin_products(call, session)