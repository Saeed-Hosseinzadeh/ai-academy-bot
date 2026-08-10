from aiogram import Router, F
from aiogram.types import Message
from aiogram.filters import CommandStart, CommandObject
from aiogram.fsm.context import FSMContext
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from database.models import User, Product
from bot.keyboards.reply import get_main_menu
from bot.keyboards.inline import get_products_kb
from bot.states.user_states import ConsultationForm

router = Router()


@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject, session: AsyncSession):
    telegram_id = message.from_user.id
    referral_input = command.args  # e.g., /start ref_12345

    # Check if user exists
    result = await session.execute(select(User).where(User.telegram_id == telegram_id))
    user = result.scalar_one_or_none()

    if not user:
        referred_by_id = None
        # Parse referral link
        if referral_input and referral_input.startswith("ref_"):
            try:
                ref_id = int(referral_input.replace("ref_", ""))
                if ref_id != telegram_id:  # Prevent self-referral
                    ref_user = await session.execute(select(User).where(User.telegram_id == ref_id))
                    if ref_user.scalar_one_or_none():
                        referred_by_id = ref_id
            except ValueError:
                pass

        new_user = User(
            telegram_id=telegram_id,
            full_name=message.from_user.full_name,
            username=message.from_user.username,
            referral_code=f"ref_{telegram_id}",
            referred_by=referred_by_id
        )
        session.add(new_user)
        await session.commit()
        await message.answer("خوش آمدید! حساب کاربری شما با موفقیت ایجاد شد.", reply_markup=get_main_menu())
    else:
        # Update user info if changed
        user.full_name = message.from_user.full_name
        user.username = message.from_user.username
        await session.commit()
        await message.answer("خوش برگشتید!", reply_markup=get_main_menu())


@router.message(F.text == "🛒 محصولات و لایسنس‌ها")
async def show_products(message: Message, session: AsyncSession):
    result = await session.execute(select(Product).where(Product.is_active == True))
    products = result.scalars().all()

    if not products:
        await message.answer("در حال حاضر هیچ محصولی فعال نیست.")
        return

    await message.answer(
        "لطفا محصول مورد نظر خود را انتخاب کنید:",
        reply_markup=get_products_kb(products)
    )


@router.message(F.text == "🔗 لینک دعوت من")
async def show_referral(message: Message, session: AsyncSession):
    result = await session.execute(select(User).where(User.telegram_id == message.from_user.id))
    user = result.scalar_one()
    bot_username = (await message.bot.get_me()).username
    ref_link = f"https://t.me/{bot_username}?start={user.referral_code}"
    await message.answer(f"لینک دعوت اختصاصی شما:\n\n<code>{ref_link}</code>")


@router.message(F.text == "📞 ثبت درخواست مشاوره")
async def start_consultation(message: Message, state: FSMContext):
    await state.set_state(ConsultationForm.phone_number)
    await message.answer("لطفا شماره تماس خود را وارد کنید:")