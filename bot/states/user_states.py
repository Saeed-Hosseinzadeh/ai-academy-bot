from aiogram.fsm.state import State, StatesGroup


class ConsultationForm(StatesGroup):
    phone_number = State()
    waiting_for_phone = State()
    topic = State()
    waiting_for_topic = State()
    consultation_type = State()
    waiting_for_type = State()
    full_name = State()
    description = State()
    custom_answers = State()
    waiting_for_answers = State()