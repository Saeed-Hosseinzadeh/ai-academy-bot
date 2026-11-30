"""Conditional questions are matched against the applicant's consultation topic."""
from html import escape
from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message
from sqlalchemy import select

from bot.filters.admin_filter import IsAdmin
from bot.keyboards.inline import get_cancel_inline_keyboard
from database.models import LeadQuestion, ConsultationLead, LeadStatus

router = Router(name="lead_questions")

class Questionnaire(StatesGroup):
    answering = State()

@router.message(Command("question"), IsAdmin())
async def manage(message: Message, command: CommandObject, session):
    args = (command.args or "").strip()
    if not args:
        rows = (await session.scalars(select(LeadQuestion).order_by(LeadQuestion.id))).all()
        for row in rows:
            await message.answer(f"{row.id} · {escape(row.keyword)} · {escape(row.prompt)}")
        await message.answer("/question keyword | question\n/question * | question\n/question delete ID")
        return
    if args.startswith("delete ") and args[7:].isdigit() and len(args[7:]) < 10:
        question = await session.get(LeadQuestion, int(args[7:]))
        if question:
            await session.delete(question)
            await session.commit()
        await message.answer("✅")
        return
    keyword, sep, prompt = (v.strip() for v in args.partition("|"))
    if not sep or not 0 < len(keyword) <= 64 or not 0 < len(prompt) <= 256:
        await message.answer("/question keyword | question")
        return
    session.add(LeadQuestion(keyword=keyword.casefold(), prompt=prompt))
    await session.commit()
    await message.answer("✅")

@router.message(Command("leads"), IsAdmin())
async def filter_leads(message: Message, command: CommandObject, session):
    args = (command.args or "").split(maxsplit=1)
    if not args or args[0].upper() not in LeadStatus.__members__:
        await message.answer("/leads STATUS [keyword]\n" + " · ".join(LeadStatus.__members__))
        return
    q = select(ConsultationLead).where(ConsultationLead.status == LeadStatus[args[0].upper()])
    if len(args) == 2:
        q = q.where(ConsultationLead.topic.contains(args[1], autoescape=True))
    rows = (await session.scalars(q.order_by(ConsultationLead.id.desc()).limit(15))).all()
    await message.answer("\n".join(f"LD-{r.id} · {escape(r.full_name)}" for r in rows) or "—")

async def begin(message, state, session, topic):
    rows = (await session.scalars(select(LeadQuestion).order_by(LeadQuestion.id))).all()
    prompts = [r.prompt for r in rows if r.keyword == "*" or r.keyword in topic.casefold()]
    if prompts:
        await state.update_data(lead_prompts=prompts, lead_answers=[])
        await state.set_state(Questionnaire.answering)
        await message.answer(escape(prompts[0]), reply_markup=get_cancel_inline_keyboard("cancel_action"))
    return bool(prompts)

@router.message(Questionnaire.answering, F.text)
async def answer(message: Message, state):
    from bot.handlers.ticket_handlers import prompt_lead_time
    value = message.text.strip()
    if not 1 <= len(value) <= 256:
        await message.answer("۱–۲۵۶")
        return
    data = await state.get_data()
    prompts, answers = data["lead_prompts"], data["lead_answers"]
    answers.append(value)
    await state.update_data(lead_answers=answers)
    if len(answers) == len(prompts):
        await prompt_lead_time(message, state)
    else:
        await message.answer(escape(prompts[len(answers)]), reply_markup=get_cancel_inline_keyboard("cancel_action"))
