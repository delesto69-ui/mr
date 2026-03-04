import asyncio
import json
import os
from datetime import datetime, timedelta

from aiogram import Bot, Dispatcher, executor, types
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.contrib.fsm_storage.memory import MemoryStorage
from aiogram.dispatcher import FSMContext
from aiogram.dispatcher.filters.state import State, StatesGroup
from aiogram.dispatcher.handler import CancelHandler           # ✅ добавлено
from aiogram.dispatcher.middlewares import BaseMiddleware       # ✅ добавлено

# -------------------------
# Настройки
# -------------------------
TELEGRAM_TOKEN = "8340520379:AAEslDcNvxzRWUOe_Fqu2b-ZgK2Gkgzx7us"
CRYPTO_PAY_TOKEN = "47059:AAvcZRnzJpANlmXSaGo5ZoYk8JNYrJYtPs7"
CRYPTO_PAY_URL = "https://testnet-pay.crypt.bot/api/"
CHANNEL_ID = -1002910315075
CHANNEL_LINK = "https://t.me/MRdice_x2"
BOT_LINK = "https://t.me/MRdice_robot"
BOT_USERNAME = BOT_LINK.split("/")[-1]

# JSON файлы
BANLIST_FILE = "banlist.json"
USERS_FILE = "users.json"
BALANCE_FILE = "balance.json"
PROMO_FILE = "promo.json"
DAILY_FILE = "daily.json"
PAID_FILE = "paid_invoices.json"
DUP_LOG_FILE = "dup_clicks.json"
FEE_PERCENT = 0.05  # комиссия 5%




# === Антидюп и комиссия ===
PAID_FILE = "paid_invoices.json"
DUP_LOG_FILE = "dup_clicks.json"
FEE_PERCENT = 0.05  # комиссия 5%

ADMINS_ID = [7519329836]

LOGS_ENABLED = True  # по умолчанию включены

def load_paid_invoices():
    return load_json(PAID_FILE)

def mark_invoice_paid(invoice_id):
    data = load_paid_invoices()
    data[str(invoice_id)] = True
    save_json(PAID_FILE, data)

def is_invoice_paid(invoice_id):
    data = load_paid_invoices()
    return str(invoice_id) in data

# === учёт кликов по кнопке "Я оплатил" ===
def count_dup_click(user_id):
    data = load_json(DUP_LOG_FILE)
    data[str(user_id)] = data.get(str(user_id), 0) + 1
    save_json(DUP_LOG_FILE, data)
    return data[str(user_id)]


async def send_log(text: str):
    """Отправка логов админу"""
    if LOGS_ENABLED:
        for admin in ADMINS_ID:
            try:
                await bot.send_message(admin, f"<b>{text}</b>", parse_mode="HTML")
            except:
                pass

# -------------------------
# Кнопка для канала
# -------------------------
def get_channel_button():
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("💰 Сделать ставку", url="https://t.me/MRdice_robot?start=start"))
    return kb

bot = Bot(token=TELEGRAM_TOKEN, parse_mode="HTML")
storage = MemoryStorage()
dp = Dispatcher(bot, storage=storage)

users = {}

pvp_lobbies = {}  # Трибуны PVP: {код: {...}}

# ------------------------------------------------
# Защита от повторных нажатий / одновременных игр
# ------------------------------------------------
active_games = set()  # хранит user_id игроков, которые в процессе игры

# === Ограничение на создание трибун (PVP) ===
user_lobby_history = {}  # {user_id: [datetime]} — история времени создания трибун
user_active_lobby = set()  # {user_id} — у кого сейчас активная трибуна
# -------------------------
# FSM
# -------------------------
class BetStates(StatesGroup):
    waiting_amount = State()

class RPSStates(StatesGroup):
    waiting_amount = State()

class PromoStates(StatesGroup):
    waiting_code = State()

class BanStates(StatesGroup):
    waiting_user_id = State()
    waiting_time = State()

class TreasuryStates(StatesGroup):
    waiting_amount = State()
    waiting_withdraw = State()

class PromoCreateStates(StatesGroup):
    waiting_code = State()
    waiting_amount = State()
    waiting_uses = State()

class TreasuryStates(StatesGroup):
    waiting_amount = State()            # пополнение профиля
    waiting_withdraw = State()          # вывод профиля
    waiting_treasury_add = State()      # пополнение казны
    waiting_treasury_withdraw = State() # снятие из казны

class ExchangeStates(StatesGroup):
    waiting_ton_amount = State()
    waiting_payment = State()

class WithdrawStates(StatesGroup):
    waiting_amount = State()

class BroadcastStates(StatesGroup):
    waiting_text = State()
    waiting_buttons = State()
    waiting_links = State()

class PvpStates(StatesGroup):
    waiting_bet = State()       
    waiting_privacy = State()    
    waiting_password = State()   
    waiting_code = State()       
# -------------------------
# JSON utils
# -------------------------
def load_json(path):
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)

def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=4)

# -------------------------
# Работа с балансом
# -------------------------
def get_balance(user_id: int) -> float:
    data = load_json(BALANCE_FILE)
    return data.get(str(user_id), 0.0)

def set_balance(user_id: int, amount: float):
    data = load_json(BALANCE_FILE)
    data[str(user_id)] = round(amount, 2)
    save_json(BALANCE_FILE, data)

def add_balance(user_id: int, amount: float):
    set_balance(user_id, get_balance(user_id) + amount)

def sub_balance(user_id: int, amount: float) -> bool:
    bal = get_balance(user_id)
    if bal >= amount:
        set_balance(user_id, bal - amount)
        return True
    return False

# -------------------------
# Проверка приписки в нике
# -------------------------
def has_bot_tag(user: types.User) -> bool:
    """Проверяет, есть ли у игрока приписка с именем бота в нике/username"""
    target = f"@{BOT_USERNAME}".lower()
    fields = [
        (f"@{user.username}" if user.username else "").lower(),
        (user.first_name or "").lower(),
        (user.last_name or "").lower(),
    ]
    return any(target in f for f in fields)

# -------------------------
# CryptoPay utils
# -------------------------
def create_invoice(amount, tg_user_id, asset="USDT", desc=None):
    url = CRYPTO_PAY_URL + "createInvoice"
    payload = {
        "asset": asset,
        "amount": str(amount),
        "description": desc or f"Пополнение от {tg_user_id}",
        "hidden_message": "Спасибо за оплату!",
        "payload": str(tg_user_id)
    }
    headers = {"Crypto-Pay-API-Token": CRYPTO_PAY_TOKEN}
    try:
        r = requests.post(url, json=payload, headers=headers).json()
        if r.get("ok"):
            result = r["result"]
            return result["bot_invoice_url"], result["invoice_id"]
    except Exception as e:
        print(f"[ERROR] create_invoice: {e}")
    return None, None

def get_cryptopay_balances():
    url = CRYPTO_PAY_URL + "getBalance"
    headers = {"Crypto-Pay-API-Token": CRYPTO_PAY_TOKEN}
    try:
        r = requests.get(url, headers=headers).json()
        if r.get("ok"):
            balances = {}
            for b in r["result"]:
                code = b["currency_code"]
                balances[code] = float(b["available"])
            return balances
    except Exception as e:
        print(f"[ERROR get_cryptopay_balances]: {e}")
    return {}

def check_invoice(invoice_id):
    url = CRYPTO_PAY_URL + "getInvoices"
    headers = {"Crypto-Pay-API-Token": CRYPTO_PAY_TOKEN}
    params = {"invoice_ids": str(invoice_id)}
    try:
        r = requests.get(url, headers=headers, params=params).json()
        if r.get("ok") and r.get("result") and "items" in r["result"]:
            item = r["result"]["items"][0]
            if item["status"] == "paid":
                return True
    except Exception as e:
        print(f"[ERROR] check_invoice: {e}")
    return False

def create_check(amount):
    url = CRYPTO_PAY_URL + "createCheck"
    headers = {"Crypto-Pay-API-Token": CRYPTO_PAY_TOKEN}
    payload = {"asset": "USDT", "amount": str(amount), "spend_id": str(uuid.uuid4())}
    try:
        r = requests.post(url, json=payload, headers=headers).json()
        if r.get("ok"):
            return r["result"]["bot_check_url"]
    except Exception as e:
        print(f"[ERROR] create_check: {e}")
    return None

# -------------------------
# Бан utils
# -------------------------
def is_banned(user_id: int):
    banlist = load_json(BANLIST_FILE)
    if str(user_id) in banlist:
        until = datetime.fromisoformat(banlist[str(user_id)])
        if datetime.now() < until:
            return until
        else:
            banlist.pop(str(user_id))
            save_json(BANLIST_FILE, banlist)
    return None

def ban_user(user_id: int, hours: int):
    banlist = load_json(BANLIST_FILE)
    until = datetime.now() + timedelta(hours=hours)
    banlist[str(user_id)] = until.isoformat()
    save_json(BANLIST_FILE, banlist)

def unban_user(user_id: int):
    banlist = load_json(BANLIST_FILE)
    if str(user_id) in banlist:
        banlist.pop(str(user_id))
        save_json(BANLIST_FILE, banlist)

# -------------------------
# Users utils
# -------------------------
def get_user_data(user_id: int):
    data = load_json(USERS_FILE)
    if str(user_id) not in data:
        data[str(user_id)] = {
            "username": "",
            "wins": 0,
            "losses": 0,
            "bets": 0,
            "turnover": 0
        }
        save_json(USERS_FILE, data)
    return data

def get_rank(turnover: float) -> str:
    if turnover < 100:
        return "🥉 Bronze"
    elif turnover < 10000:
        return "🥈 Silver"
    elif turnover < 100000:
        return "🥇 Gold"
    else:
        return "🏆 Champion"

def update_user(user_id: int, username: str, win: bool, amount: float):
    data = get_user_data(user_id)
    u = data[str(user_id)]
    u["username"] = username or ""
    u["bets"] += 1
    u["turnover"] += amount
    if win:
        u["wins"] += 1
    else:
        u["losses"] += 1
    save_json(USERS_FILE, data)

# --- Получение курса TON/USDT ---
def get_ton_price():
    try:
        r = requests.get(
            "https://api.coingecko.com/api/v3/simple/price?ids=the-open-network&vs_currencies=usd"
        ).json()
        return r["the-open-network"]["usd"]
    except Exception as e:
        print(f"[ERROR get_ton_price]: {e}")
        return None

def get_stats():
    data = load_json(USERS_FILE)
    total_users = len(data)
    total_wins = sum(u["wins"] for u in data.values())
    total_losses = sum(u["losses"] for u in data.values())
    total_bets = sum(u["bets"] for u in data.values())
    total_turnover = sum(u["turnover"] for u in data.values())
    win_rate = (total_wins / total_bets * 100) if total_bets else 0
    loss_rate = (total_losses / total_bets * 100) if total_bets else 0
    return total_users, total_wins, total_losses, total_bets, win_rate, loss_rate, total_turnover

# -------------------------
# Кнопки
# -------------------------
def main_buttons(is_admin=False):
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(InlineKeyboardButton("💰 Сделать ставку", callback_data="make_bet"))
    kb.add(InlineKeyboardButton("👤 Профиль", callback_data="profile"))
    kb.add(InlineKeyboardButton("🎁 Ежедневный бонус", callback_data="daily_bonus")) 
    kb.add(InlineKeyboardButton("💲TON → USDT", callback_data="exchange"))
    kb.add(InlineKeyboardButton("🎫 Промокод", callback_data="promo"))
    kb.add(InlineKeyboardButton("📢 Канал", url=CHANNEL_LINK))
    kb.add(InlineKeyboardButton("🎲 1 раз в 24ч.", callback_data="daily_dice"))
    if is_admin:
        kb.add(InlineKeyboardButton("⚙️ Админ панель", callback_data="admin_panel"))
    return kb

def back_button():
    return InlineKeyboardMarkup().add(InlineKeyboardButton("⬅️ Назад", callback_data="back_main"))

def admin_buttons():
    kb = InlineKeyboardMarkup(row_width=1)
    kb.add(
        InlineKeyboardButton("🚫 Забанить", callback_data="ban"),
        InlineKeyboardButton("✅ Разбанить", callback_data="unban"),
        InlineKeyboardButton("📊 Статистика", callback_data="stats"),
        InlineKeyboardButton("📥 Пополнить казну", callback_data="treasury_add"),
        InlineKeyboardButton("📤 Снять с казны", callback_data="treasury_withdraw"),
        InlineKeyboardButton("🎫 Создать промокод", callback_data="create_promo"),
        InlineKeyboardButton("💬 Рассылка", callback_data="broadcast"),
        InlineKeyboardButton("💎 Сделать розыгрыш", callback_data="create_giveaway"),  # ✅ новая кнопка
        InlineKeyboardButton("✅ Включить логи", callback_data="logs_on"),
        InlineKeyboardButton("❌ Отключить логи", callback_data="logs_off"),
        InlineKeyboardButton("⬅️ Назад", callback_data="back_main")
    )
    return kb

# -------------------------
# START
# -------------------------
@dp.message_handler(commands=["start"], state="*")
async def start(msg: types.Message, state: FSMContext):
    # проверяем текущее состояние
    current_state = await state.get_state()
    if current_state is not None:
        # если есть активное состояние → сбросить
        await state.finish()

    banned_until = is_banned(msg.from_user.id)
    if banned_until:
        await msg.answer(f"🚫 Вы забанены в боте до: {banned_until.strftime('%Y-%m-%d %H:%M:%S')}")
        return

    is_admin = msg.from_user.id in ADMINS_ID
    sent = await msg.answer(
        "🎲 Добро пожаловать в MR.dice!\nВыберите действие:",
        reply_markup=main_buttons(is_admin)
    )
    users[msg.from_user.id] = {"bet_msg_id": sent.message_id}
# -------------------------
# Профиль
# -------------------------
@dp.callback_query_handler(lambda c: c.data == "profile")
async def profile(call: types.CallbackQuery):
    data = get_user_data(call.from_user.id)
    u = data[str(call.from_user.id)]
    rank = get_rank(u['turnover'])
    bal = get_balance(call.from_user.id)

    txt = (
        f"👤 Ваш профиль\n\n"
        f"Юзернейм: @{call.from_user.username}\n"
        f"ID: {call.from_user.id}\n"
        f"Ранг: {rank}\n\n"
        f"Баланс: {bal} USDT\n\n"
        f"Выигрышей: {u['wins']}\n"
        f"Проигрышей: {u['losses']}\n"
        f"Ставок всего: {u['bets']}\n"
        f"Оборот: {u['turnover']} USDT"
    )

    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(InlineKeyboardButton("💳 Баланс", callback_data="balance"))
    kb.add(InlineKeyboardButton("⬅️ Назад", callback_data="back_main"))

    await call.message.edit_text(txt, reply_markup=kb)

@dp.callback_query_handler(lambda c: c.data == "create_promo")
async def promo_create_start(call: types.CallbackQuery):
    if call.from_user.id not in ADMINS_ID:
        return
    await call.message.edit_text("Введите название промокода:", reply_markup=back_button())
    await PromoCreateStates.waiting_code.set()

@dp.message_handler(state=PromoCreateStates.waiting_code)
async def promo_create_code(msg: types.Message, state: FSMContext):
    await state.update_data(code=msg.text.strip())
    await msg.answer("Введите сумму (USDT):")
    await PromoCreateStates.waiting_amount.set()

@dp.message_handler(state=PromoCreateStates.waiting_amount)
async def promo_create_amount(msg: types.Message, state: FSMContext):
    try:
        amount = float(msg.text)
    except:
        await msg.answer("❌ Введите число.")
        return
    await state.update_data(amount=amount)
    await msg.answer("Введите количество использований:")
    await PromoCreateStates.waiting_uses.set()

@dp.message_handler(state=PromoCreateStates.waiting_uses)
async def promo_create_uses(msg: types.Message, state: FSMContext):
    try:
        uses = int(msg.text)
    except:
        await msg.answer("❌ Введите число.")
        return

    data = await state.get_data()
    promos = get_promo()
    promos[data["code"]] = {"amount": data["amount"], "uses_left": uses, "activated_by": []}
    save_promo(promos)

    await msg.answer(
    f"✅ Создан промокод!\n"
    f"🖨️ Название: <b>{data['code']}</b>\n"
    f"👥 Активаций: <b>{uses}</b>\n"
    f"💲 Сумма: <b>{data['amount']}</b>"
)
# -------------------------
# Пополнение профиля (игрока)
# -------------------------
@dp.callback_query_handler(lambda c: c.data == "deposit")
async def deposit_start(call: types.CallbackQuery):
    await call.message.edit_text("Введите сумму для пополнения (от 2 до 1 000 000 USDT):", reply_markup=back_button())
    await TreasuryStates.waiting_amount.set()

@dp.message_handler(state=TreasuryStates.waiting_amount)
async def deposit_process(msg: types.Message, state: FSMContext):
    try:
        amount = float(msg.text)
    except:
        await msg.answer("❌ Введите число.")
        return
    if amount < 2 or amount > 1000000:
        await msg.answer("❌ Сумма должна быть от 2 до 1 000 000 USDT")
        return

    url, invoice_id = create_invoice(amount, msg.from_user.id, desc="Пополнение профиля")
    if not url:
        await msg.answer("❌ Ошибка при создании счёта.")
        await state.finish()
        return

    # сохраняем данные строго для игрока
    users[msg.from_user.id] = {"invoice_id": invoice_id, "deposit_amount": amount}
    kb = InlineKeyboardMarkup().add(
        InlineKeyboardButton("💳 Оплатить", url=url),
        InlineKeyboardButton("✅ Проверить оплату", callback_data="check_deposit")
    )
    await msg.answer(f"💰 Оплатите {amount} USDT для пополнения профиля:", reply_markup=kb)
    await state.finish()

@dp.callback_query_handler(lambda c: c.data == "exchange")
async def start_exchange(call: types.CallbackQuery, state: FSMContext):
    await call.message.edit_text("💸 Получаю курс TON...")
    price = get_ton_price()
    if not price:
        await call.message.edit_text("❌ Не удалось получить курс TON.")
        return

    await call.message.answer(
        f"📊 Текущий курс:\n1 TON = {price} USDT\n\nВведите сумму TON для обмена:",
        reply_markup=back_button()
    )
    await ExchangeStates.waiting_ton_amount.set()
    await state.update_data(price=price)


@dp.message_handler(state=ExchangeStates.waiting_ton_amount)
async def process_ton_amount(msg: types.Message, state: FSMContext):
    try:
        ton_amount = float(msg.text)
    except ValueError:
        await msg.answer("❌ Введите число (например: 5)")
        return

    if ton_amount < 1:
        await msg.answer("❌ Минимальная сумма обмена — 1 TON")
        return

    data = await state.get_data()
    price = data["price"]

    usdt_no_fee = ton_amount * price
    fee = round(usdt_no_fee * 0.2, 2)  # комиссия 20%
    usdt_final = round(usdt_no_fee - fee, 2)

    url, invoice_id = create_invoice(ton_amount, msg.from_user.id, asset="TON", desc="Обмен TON → USDT")
    if not url:
        await msg.answer("❌ Ошибка при создании счёта.")
        await state.finish()
        return

    users[msg.from_user.id] = {
        "exchange_invoice": invoice_id,
        "usdt_final": usdt_final
    }

    kb = InlineKeyboardMarkup().add(
        InlineKeyboardButton("💳 Оплатить TON", url=url),
        InlineKeyboardButton("✅ Проверить оплату", callback_data="check_exchange")
    )

    await msg.answer(
        f"💸 Обмен TON → USDT\n\n"
        f"Сумма: {ton_amount} TON\n"
        f"К зачислению после комиссии: {usdt_final} USDT\n\n"
        f"Оплатите счёт и нажмите 'Проверить оплату'",
        reply_markup=kb
    )
    await ExchangeStates.waiting_payment.set()


@dp.callback_query_handler(lambda c: c.data == "check_exchange", state=ExchangeStates.waiting_payment)
async def check_exchange(call: types.CallbackQuery, state: FSMContext):
    user = users.get(call.from_user.id)
    if not user or "exchange_invoice" not in user:
        await call.answer("❌ Нет активного обмена.")
        return

    ok = check_invoice(user["exchange_invoice"])
    if ok:
        before = get_balance(call.from_user.id)
        add_balance(call.from_user.id, user["usdt_final"])
        after = get_balance(call.from_user.id)

        if after > before:
            await call.message.edit_text(
                f"✅ Обмен успешен!\n"
                f"На ваш баланс зачислено {user['usdt_final']} USDT"
            )
            await send_log(
                f"💱 Новый обмен!\n"
                f"👤 Пользователь: <a href='tg://user?id={call.from_user.id}'>{call.from_user.full_name}</a>\n"
                f"💲 Сумма TON: {user.get('ton_amount', '?')}\n"
                f"💸 Сумма USDT: {user['usdt_final']}\n"
                f"🕰️ Статус: ✅ Успешный обмен"
            )
        else:
            await call.message.edit_text("❗ Ошибка при зачислении обмена. Админы уведомлены.")
            await send_log(
                f"💱 Новый обмен!\n"
                f"👤 Пользователь: <a href='tg://user?id={call.from_user.id}'>{call.from_user.full_name}</a>\n"
                f"💲 Сумма TON: {user.get('ton_amount', '?')}\n"
                f"💸 Сумма USDT: {user['usdt_final']}\n"
                f"🕰️ Статус: ❗Оплата найдена, но баланс не зачислен!"
            )

        users.pop(call.from_user.id, None)
        await state.finish()
    else:
        await call.answer("❌ Оплата не найдена. Попробуйте позже.")

@dp.callback_query_handler(lambda c: c.data == "check_exchange", state=ExchangeStates.waiting_payment)
async def check_exchange(call: types.CallbackQuery, state: FSMContext):
    user = users.get(call.from_user.id)
    if not user or "exchange_invoice" not in user:
        await call.answer("❌ Нет активного обмена.")
        return

    ok = check_invoice(user["exchange_invoice"])
    if ok:
        add_balance(call.from_user.id, user["usdt_final"])
        await call.message.edit_text(
            f"✅ Обмен успешен!\n"
            f"На ваш баланс зачислено {user['usdt_final']} USDT"
        )
        users.pop(call.from_user.id, None)
        await state.finish()
    else:
        await call.answer("❌ Оплата не найдена. Попробуйте позже.")

@dp.callback_query_handler(lambda c: c.data == "check_deposit")
async def check_deposit(call: types.CallbackQuery):
    user_id = call.from_user.id
    user = users.get(user_id)
    if not user or "invoice_id" not in user:
        await call.answer("❌ Нет активного пополнения.")
        return

    invoice_id = user["invoice_id"]
    original = float(user.get("deposit_amount", 0.0))

    # Считаем количество кликов
    clicks = count_dup_click(user_id)

    # Если уже оплачено — не начисляем, а фиксируем возможный дюп
    if is_invoice_paid(invoice_id):
        if clicks > 1:
            await call.message.answer(
                "❗❗Вы подозреваетесь в дюпе❗❗\n"
                "👤 Администратор уведомлен, если вы получили бан — дюп подтверждён."
            )
            await send_log(
                f"❗❗ВОЗМОЖНАЯ ПОПЫТКА ДЮПА❗❗\n"
                f"👤 Пользователь: <a href='tg://user?id={user_id}'>{call.from_user.full_name}</a>\n"
                f"😶‍🌫️ Причина: многократное нажатие на кнопку 'Я оплатил' ({clicks} раз)"
            )
        await call.answer("✅ Этот платёж уже зачислен.")
        return

    # Проверяем оплату через CryptoBot API
    ok = check_invoice(invoice_id)
    if ok:
        fee = round(original * FEE_PERCENT, 2)
        credited = round(original - fee, 2)

        # Добавляем на баланс чистую сумму
        add_balance(user_id, credited)
        mark_invoice_paid(invoice_id)

        await call.message.edit_text(
            "✅ Пополнение успешно!\n"
            f"➕ Оплата: {original} USDT\n"
            f"💸 Комиссия: {fee} USDT (−{int(FEE_PERCENT*100)}%)\n"
            f"💎 Начислено: {credited} USDT\n"
            f"💳 Баланс: {get_balance(user_id)} USDT"
        )
        await send_log(
            f"✅ Пополнение с комиссией\n"
            f"👤 Пользователь: <a href='tg://user?id={user_id}'>{call.from_user.full_name}</a>\n"
            f"💰 Оплата: {original} USDT → {credited} USDT (−{fee})\n"
            f"🕰️ Статус: ✅ Успешно"
        )
        users.pop(user_id, None)
    else:
        await call.answer("❌ Оплата не найдена.")

@dp.callback_query_handler(lambda c: c.data == "treasury_withdraw")
async def treasury_withdraw(call: types.CallbackQuery):
    if call.from_user.id not in ADMINS_ID:
        return
    await call.message.edit_text("Введите сумму для снятия из казны:", reply_markup=back_button())
    await TreasuryStates.waiting_withdraw.set()

@dp.message_handler(state=TreasuryStates.waiting_withdraw)
async def treasury_withdraw_process(msg: types.Message, state: FSMContext):
    try:
        amount = float(msg.text)
    except:
        await msg.answer("❌ Введите число.")
        return
    if not sub_balance("treasury", amount):
        await msg.answer("❌ В казне недостаточно средств.")
        await state.finish()
        return

    check_url = create_check(amount)
    if check_url:
        kb = InlineKeyboardMarkup().add(InlineKeyboardButton("💸 Забрать", url=check_url))
        await msg.answer(f"📤 Чек на {amount} USDT для снятия создан:", reply_markup=kb)
    else:
        await msg.answer("❌ Ошибка при создании чека.")
    await state.finish()

@dp.callback_query_handler(lambda c: c.data == "treasury_add")
async def treasury_add_start(call: types.CallbackQuery):
    if call.from_user.id not in ADMINS_ID:
        return
    await call.message.edit_text(
        "Введите сумму для пополнения казны (USDT):",
        reply_markup=back_button()
    )
    await TreasuryStates.waiting_treasury_add.set()

@dp.callback_query_handler(lambda c: c.data == "treasury_withdraw")
async def treasury_withdraw(call: types.CallbackQuery):
    if call.from_user.id not in ADMINS_ID:
        return
    await call.message.edit_text("Введите сумму для снятия из казны (USDT):", reply_markup=back_button())
    await TreasuryStates.waiting_treasury_withdraw.set()


# === Снятие из казны (чек без проверки баланса) ===
@dp.message_handler(state=TreasuryStates.waiting_treasury_withdraw)
async def treasury_withdraw_process(msg: types.Message, state: FSMContext):
    try:
        amount = float(msg.text)
    except:
        await msg.answer("❌ Введите число.")
        return

    check_url = create_check(amount)
    if check_url:
        kb = InlineKeyboardMarkup().add(
            InlineKeyboardButton("💸 Забрать", url=check_url)
        )
        await msg.answer(f"📤 Чек на {amount} USDT создан:", reply_markup=kb)
    else:
        await msg.answer("❌ Ошибка при создании чека.")
    await state.finish()


# === Пополнение казны (счёт без записи в баланс) ===
# === Пополнение казны (с проверкой оплаты, но без зачисления) ===
@dp.message_handler(state=TreasuryStates.waiting_treasury_add)
async def treasury_add_process(msg: types.Message, state: FSMContext):
    try:
        amount = float(msg.text)
    except:
        await msg.answer("❌ Введите число.")
        return

    if amount < 1:
        await msg.answer("❌ Минимальная сумма пополнения — 1 USDT")
        return

    url, invoice_id = create_invoice(amount, msg.from_user.id, asset="USDT", desc="Пополнение казны")
    if not url:
        await msg.answer("❌ Ошибка при создании счёта.")
        await state.finish()
        return

    # сохраняем данные для проверки
    users[msg.from_user.id] = {
        "treasury_invoice": invoice_id,
        "treasury_amount": amount
    }

    kb = InlineKeyboardMarkup().add(
        InlineKeyboardButton("💳 Оплатить", url=url),
        InlineKeyboardButton("✅ Я оплатил", callback_data="check_treasury_add")
    )
    await msg.answer(f"💰 Счёт на {amount} USDT для пополнения казны создан:", reply_markup=kb)
    await state.finish()


@dp.callback_query_handler(lambda c: c.data == "check_treasury_add")
async def check_treasury_add(call: types.CallbackQuery):
    user = users.get(call.from_user.id)
    if not user or "treasury_invoice" not in user:
        await call.answer("❌ Нет активного пополнения.")
        return

    ok = check_invoice(user["treasury_invoice"])
    if ok:
        before = get_balance("treasury")
        add_balance("treasury", user["treasury_amount"])
        after = get_balance("treasury")

        if after > before:
            await call.message.edit_text(
                f"✅ Казна пополнена на {user['treasury_amount']} USDT"
            )
            await send_log(
                f"🏦 Пополнение казны!\n"
                f"👤 Админ: <a href='tg://user?id={call.from_user.id}'>{call.from_user.full_name}</a>\n"
                f"💲 Сумма: {user['treasury_amount']} USDT\n"
                f"🕰️ Статус: ✅ Успешно зачислено"
            )
        else:
            await call.message.edit_text("❗ Ошибка при зачислении в казну. Админы уведомлены.")
            await send_log(
                f"🏦 Пополнение казны!\n"
                f"👤 Админ: <a href='tg://user?id={call.from_user.id}'>{call.from_user.full_name}</a>\n"
                f"💲 Сумма: {user['treasury_amount']} USDT\n"
                f"🕰️ Статус: ❗Оплата найдена, но баланс казны не изменился!"
            )

        users.pop(call.from_user.id, None)
    else:
        await call.answer("❌ Оплата не найдена. Попробуйте позже.")

# -------------------------
# Баланс меню
# -------------------------
@dp.callback_query_handler(lambda c: c.data == "balance")
async def balance_menu(call: types.CallbackQuery):
    bal = get_balance(call.from_user.id)
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("➕ Пополнить", callback_data="deposit"),
        InlineKeyboardButton("➖ Вывести", callback_data="withdraw")
    )
    kb.add(InlineKeyboardButton("⬅️ Назад", callback_data="profile"))
    await call.message.edit_text(f"💳 Ваш баланс: {bal} USDT", reply_markup=kb)

# -------------------------
# Пополнение (через CryptoBot invoice)
# -------------------------
@dp.callback_query_handler(lambda c: c.data == "deposit")
async def deposit_start(call: types.CallbackQuery):
    await call.message.edit_text("Введите сумму для пополнения (от 2 до 1 000 000 USDT):", reply_markup=back_button())
    await TreasuryStates.waiting_amount.set()

@dp.message_handler(state=TreasuryStates.waiting_amount)
async def deposit_process(msg: types.Message, state: FSMContext):
    try:
        amount = float(msg.text)
    except:
        await msg.answer("❌ Введите число.")
        return
    if amount < 2 or amount > 1000000:
        await msg.answer("❌ Сумма должна быть от 2 до 1 000 000 USDT")
        return

    url, invoice_id = create_invoice(amount, msg.from_user.id, desc="Пополнение баланса")
    if not url:
        await msg.answer("❌ Ошибка при создании счёта.")
        await state.finish()
        return

    users[msg.from_user.id] = {"invoice_id": invoice_id, "deposit_amount": amount}
    kb = InlineKeyboardMarkup().add(
        InlineKeyboardButton("💳 Оплатить", url=url),
        InlineKeyboardButton("✅ Проверить оплату", callback_data="check_deposit")
    )
    await msg.answer(f"💰 Оплатите {amount} USDT для пополнения:", reply_markup=kb)
    await state.finish()

@dp.callback_query_handler(lambda c: c.data == "check_deposit")
async def check_deposit(call: types.CallbackQuery):
    user = users.get(call.from_user.id)
    if not user or "invoice_id" not in user:
        await call.answer("❌ Нет активного пополнения.")
        return

    ok = check_invoice(user["invoice_id"])
    if ok:
        add_balance(call.from_user.id, user["deposit_amount"])
        await call.message.edit_text(f"✅ Пополнение успешно!\n💳 Баланс: {get_balance(call.from_user.id)} USDT")
        users.pop(call.from_user.id, None)
    else:
        await call.answer("❌ Оплата не найдена.")

# -------------------------
# Вывод (через CryptoBot чек)
# -------------------------
@dp.callback_query_handler(lambda c: c.data == "withdraw")
async def withdraw_start(call: types.CallbackQuery):
    await call.message.edit_text("Введите сумму для вывода (от 5 до 1 000 000 USDT):", reply_markup=back_button())
    await WithdrawStates.waiting_amount.set()
@dp.message_handler(state=WithdrawStates.waiting_amount)
async def withdraw_process(msg: types.Message, state: FSMContext):
    try:
        amount = float(msg.text)
    except:
        await msg.answer("❌ Введите число.")
        await state.finish()
        return

    if amount < 5 or amount > 1000000:
        await msg.answer("❌ Сумма должна быть от 5 до 1 000 000 USDT")
        await state.finish()
        return

    # списываем полную сумму
    if not sub_balance(msg.from_user.id, amount):
        await msg.answer("❌ Недостаточно средств.")
        await state.finish()
        return

    fee = round(amount * FEE_PERCENT, 2)
    payout = round(amount - fee, 2)

    check_url = create_check(payout)
    if check_url:
        kb = InlineKeyboardMarkup().add(InlineKeyboardButton("💸 Забрать", url=check_url))
        new_balance = get_balance(msg.from_user.id)
        await msg.answer(
            "✅ Вывод успешно создан!\n"
            f"💲 Запрошено: {amount} USDT\n"
            f"💸 Комиссия: {fee} USDT (−{int(FEE_PERCENT*100)}%)\n"
            f"💎 К получению: {payout} USDT\n"
            f"💳 Баланс: {new_balance} USDT",
            reply_markup=kb
        )
        await send_log(
            f"📤 Вывод с комиссией\n"
            f"👤 Пользователь: <a href='tg://user?id={msg.from_user.id}'>{msg.from_user.full_name}</a>\n"
            f"💲 Запрошено: {amount} USDT\n"
            f"💸 Комиссия: {fee}\n"
            f"💰 К выдаче: {payout} USDT"
        )
    else:
        add_balance(msg.from_user.id, amount)  # вернуть если ошибка
        await msg.answer("❌ Ошибка при создании чека. Средства возвращены.")
    await state.finish()

# ===========================
# 🎮 ВЫБОР ИГРЫ
# ===========================
@dp.callback_query_handler(lambda c: c.data == "make_bet")
async def make_bet(call: types.CallbackQuery):
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("🎲 Кубы", callback_data="bet_dice"),
        InlineKeyboardButton("✂️ КНБ", callback_data="bet_rps"),
        InlineKeyboardButton("🎯 Дартс", callback_data="bet_darts"),
        InlineKeyboardButton("⚔️ PVP", callback_data="pvp_menu"),
    )
    kb.add(
        InlineKeyboardButton("⬅️ Назад", callback_data="back_main")
    )

    await call.message.edit_text(
        "Выберите игру:",
        reply_markup=kb
    )

@dp.callback_query_handler(lambda c: c.data == "bet_dice")
async def make_bet(call: types.CallbackQuery):
    users.setdefault(call.from_user.id, {})
    await call.message.edit_text("Введите сумму ставки (от 2 до 1 000 000 USDT):", reply_markup=back_button())
    await BetStates.waiting_amount.set()

@dp.callback_query_handler(lambda c: c.data == "bet_rps")
async def rps_start(call: types.CallbackQuery):
    await call.message.edit_text("Введите сумму для игры (от 2 до 1 000 000 USDT):", reply_markup=back_button())
    await RPSStates.waiting_amount.set()

@dp.message_handler(state=RPSStates.waiting_amount)
async def rps_amount(msg: types.Message, state: FSMContext):
    try:
        amount = float(msg.text)
    except:
        await msg.answer("❌ Введите число.")
        return
    if amount < 2 or amount > 1000000:
        await msg.answer("❌ Сумма должна быть от 2 до 1 000 000 USDT")
        return
    if not sub_balance(msg.from_user.id, amount):
        await msg.answer("❌ Недостаточно средств.")
        await state.finish()
        return

    users[msg.from_user.id] = {"rps_amount": amount}
    kb = InlineKeyboardMarkup(row_width=3)
    kb.add(
        InlineKeyboardButton("✊", callback_data="rps_rock"),
        InlineKeyboardButton("✌️", callback_data="rps_scissors"),
        InlineKeyboardButton("🖐️", callback_data="rps_paper"),
    )
    await msg.answer("Выберите Камень, Ножницы или Бумага:", reply_markup=kb)
    await state.finish()

@dp.callback_query_handler(lambda c: c.data == "bet_rps")
async def rps_start(call: types.CallbackQuery):
    await call.message.edit_text("Введите сумму для игры (от 2 до 1 000 000 USDT):", reply_markup=back_button())
    users[call.from_user.id] = {"waiting_rps_amount": True}

@dp.message_handler(lambda message: users.get(message.from_user.id, {}).get("waiting_rps_amount"))
async def rps_amount(msg: types.Message):
    try:
        amount = float(msg.text)
    except:
        await msg.answer("❌ Введите число.")
        return
    
    if amount < 2 or amount > 1000000:
        await msg.answer("❌ Сумма должна быть от 2 до 1 000 000 USDT")
        return
    
    if not sub_balance(msg.from_user.id, amount):
        await msg.answer("❌ Недостаточно средств.")
        users.pop(msg.from_user.id, None)
        return

    users[msg.from_user.id] = {"rps_amount": amount}
    
    kb = InlineKeyboardMarkup(row_width=3)
    kb.add(
        InlineKeyboardButton("✊", callback_data="rps_rock"),
        InlineKeyboardButton("✌️", callback_data="rps_scissors"),
        InlineKeyboardButton("🖐️", callback_data="rps_paper"),
    )
    await msg.answer("Выберите Камень, Ножницы или Бумага:", reply_markup=kb)

@dp.callback_query_handler(lambda c: c.data.startswith("rps_"))
async def rps_play(call: types.CallbackQuery):
    user_id = call.from_user.id

    # Быстрая отсылка, чтобы убрать крутилку в клиенте
    await call.answer()

    # Защита от повторных/параллельных нажатий
    if user_id in active_games:
        await call.message.answer("⏳ Обработка вашей предыдущей ставки... подождите.")
        return

    user = users.get(user_id)
    if not user or "rps_amount" not in user:
        await call.answer("❌ Ставка не найдена.")
        return

    # помечаем, что пользователь в игре
    active_games.add(user_id)
    try:
        amount = user["rps_amount"]
        player_choice = call.data.split("_")[1]
        choice_map = {"rock": "✊", "scissors": "✌️", "paper": "🖐️"}

        nickname = call.from_user.first_name or "Игрок"
        if call.from_user.last_name:
            nickname += f" {call.from_user.last_name}"
        user_link = f'<a href="tg://user?id={user_id}">{nickname}</a>'

        # случайный исход
        win_roll = random.random()
        if win_roll < 0.4: outcome = "player"
        elif win_roll < 0.8: outcome = "bot"
        else: outcome = "draw"

        beats = {"rock": "scissors", "scissors": "paper", "paper": "rock"}
        loses = {v: k for k, v in beats.items()}
        bot_choice = beats[player_choice] if outcome == "player" else loses[player_choice] if outcome == "bot" else player_choice

        coef = 2.0 if has_bot_tag(call.from_user) else 1.7
        prize = round(amount * coef, 2)

        # 📝 сообщение о ставке (теперь с возможным выигрышем)
        bet_msg = await bot.send_message(
            CHANNEL_ID,
            f"<b>✂️ Новая ставка!\nИгрок: {user_link}\nСумма: {amount} USDT\n✊ Коэффициент: {coef}\n💎 Возможный выигрыш: {prize} USDT</b>",
            parse_mode="HTML",
            reply_markup=get_channel_button()
        )

        # показываем выборы в канале
        await bot.send_message(CHANNEL_ID, choice_map[player_choice], reply_to_message_id=bet_msg.message_id)
        await bot.send_message(CHANNEL_ID, choice_map[bot_choice], reply_to_message_id=bet_msg.message_id)

        # игроку подтверждение
        kb = InlineKeyboardMarkup(row_width=2)
        kb.add(
            InlineKeyboardButton("📢 Перейти в канал", url=CHANNEL_LINK),
            InlineKeyboardButton("⬅️ Назад", callback_data="back_main")
        )
        await call.message.edit_text("✅ Ваша ставка опубликована в канал", reply_markup=kb)

        await asyncio.sleep(4)

        # результат
        if outcome == "player":
            add_balance(user_id, prize)
            await call.message.answer(f"🎉 Победа! +{prize} USDT")
            await send_log(
                f"✅ Новый выигрыш\n"
                f"👤 Пользователь: {user_link}\n"
                f"🎰 Тип игры: КНБ\n"
                f"💲 Сумма: {amount} USDT\n"
                f"✊ Коэффициент: {coef}\n"
                f"🍯 Выигрыш: {prize} USDT"
            )
            result_text = f"<b>💸 Победа!\nИгрок: {user_link}\nВыигрыш: {prize} USDT</b>"
        elif outcome == "bot":
            await call.message.answer(f"😢 Поражение! Ставка {amount} USDT проиграна")
            await send_log(
                f"❗ Новый проигрыш\n"
                f"👤 Пользователь: {user_link}\n"
                f"🎰 Тип игры: КНБ\n"
                f"💲 Сумма: {amount} USDT\n"
                f"✊ Коэффициент: {coef}\n"
                f"💎 При выигрыше было бы: {prize} USDT"
            )
            result_text = f"<b>😢 Поражение!\nИгрок: {user_link}\nПроиграл: {amount} USDT</b>"
        else:
            add_balance(user_id, amount)
            await call.message.answer(f"🤝 Ничья! Ставка {amount} USDT возвращена")
            result_text = f"<b>🤝 Ничья!\nИгрок: {user_link}\nВозврат: {amount} USDT</b>"

        # результат в канал отдельным сообщением
        await bot.send_message(
            CHANNEL_ID,
            result_text,
            parse_mode="HTML",
            reply_to_message_id=bet_msg.message_id,
            reply_markup=get_channel_button()
        )
    finally:
        users.pop(user_id, None)
        # снимаем защиту — делаем это в finally чтобы точно снять флаг
        active_games.discard(user_id)

@dp.callback_query_handler(lambda c: c.data.startswith("darts_"))
async def darts_play(call: types.CallbackQuery):
    user_id = call.from_user.id

    await call.answer()

    if user_id in active_games:
        await call.message.answer("⏳ Обработка предыдущей ставки... подождите.")
        return

    user = users.get(user_id)
    if not user or "darts_amount" not in user:
        await call.answer("❌ Ставка не найдена.")
        return

    active_games.add(user_id)
    try:
        amount = user["darts_amount"]
        choice = call.data.split("_")[1]  # red / white / center

        # 🎯 Коэффициенты (по приписке)
        if choice == "center":
            coef = 4.0 if has_bot_tag(call.from_user) else 3.8
        else:
            coef = 2.0 if has_bot_tag(call.from_user) else 1.7

        prize = round(amount * coef, 2)

        choice_map = {
            "red": "🔴 Красное",
            "white": "⚪ Белое",
            "center": "🎯 Центр"
        }

        nickname = call.from_user.first_name or "Игрок"
        if call.from_user.last_name:
            nickname += f" {call.from_user.last_name}"
        user_link = f'<a href="tg://user?id={user_id}">{nickname}</a>'

        # 📢 Сообщение о ставке в канал
        bet_msg = await bot.send_message(
            CHANNEL_ID,
            f"<b>🎯 Новая ставка!\n"
            f"Игрок: {user_link}\n"
            f"💲 Сумма: {amount} USDT\n"
            f"Выбор: {choice_map[choice]}\n"
            f"✊ Коэффициент: {coef}\n"
            f"💎 Возможный выигрыш: {prize} USDT</b>",
            parse_mode="HTML",
            reply_markup=get_channel_button()
        )

        # ✅ Подтверждение игроку
        kb = InlineKeyboardMarkup(row_width=2)
        kb.add(
            InlineKeyboardButton("📢 Перейти в канал", url=CHANNEL_LINK),
            InlineKeyboardButton("⬅️ Назад", callback_data="back_main")
        )
        await call.message.edit_text("✅ Ваша ставка опубликована в канал", reply_markup=kb)

        # 🎯 Бросаем дартс
        darts_msg = await bot.send_dice(CHANNEL_ID, emoji="🎯", reply_to_message_id=bet_msg.message_id)
        await asyncio.sleep(3)
        darts_value = darts_msg.dice.value  # от 1 до 6

        # 🧠 Определяем сектор
        if darts_value == 1:
            result = "miss"
        elif darts_value in [2, 4]:
            result = "red"
        elif darts_value in [3, 5]:
            result = "white"
        elif darts_value == 6:
            result = "center"
        else:
            result = "miss"

        # Проверка выигрыша с учетом новых правил
        win = False
        if choice == "red" and result in ["red", "center"]:  # Красное выигрывает и на красном, и на центре
            win = True
        elif choice == "white" and result == "white":  # Белое выигрывает только на белом
            win = True
        elif choice == "center" and result == "center":  # Центр выигрывает только на центре
            win = True

        miss = (result == "miss")

        # Обновляем статистику
        update_user(user_id, call.from_user.username, win, amount)

        # 💬 Формируем сообщение
        if win:
            add_balance(user_id, prize)
            result_text = (
                f"<b>💸 Победа!\n"
                f"Игрок: {user_link}\n"
                f"Выбор: {choice_map[choice]}\n"
                f"🎯 Выпало: {choice_map.get(result, 'мимо')}\n"
                f"Выигрыш: {prize} USDT</b>"
            )
            await call.message.answer(f"🎉 Победа! +{prize} USDT")
            await send_log(
                f"✅ Выигрыш (Дартс)\n"
                f"👤 {user_link}\n"
                f"💲 {amount} USDT → {prize} USDT\n"
                f"✊ Коэффициент: {coef}"
            )

        elif miss:
            refund = round(amount * 0.8, 2)  # 80% возврат
            add_balance(user_id, refund)
            result_text = (
                f"<b>💸 Мимо!\n"
                f"Игрок: {user_link}\n"
                f"🎯 Выпало: мимо\n"
                f"💰 Возврат: {refund} USDT (−20% комиссия)</b>"
            )
            await call.message.answer(f"💸 Мимо! Возврат 80% ({refund} USDT)")
            await send_log(
                f"ℹ️ Возврат при промахе (Дартс)\n"
                f"👤 {user_link}\n"
                f"💲 Ставка: {amount} USDT\n"
                f"💰 Возврат: {refund} USDT (−20%)"
            )

        else:
            result_text = (
                f"<b>😢 Поражение!\n"
                f"Игрок: {user_link}\n"
                f"Выбор: {choice_map[choice]}\n"
                f"🎯 Выпало: {choice_map.get(result, 'мимо')}\n"
                f"Проиграл: {amount} USDT</b>"
            )
            await call.message.answer("😢 Ты проиграл.")
            await send_log(
                f"❗ Проигрыш (Дартс)\n"
                f"👤 {user_link}\n"
                f"💲 Ставка: {amount} USDT\n"
                f"✊ Коэффициент: {coef}"
            )

        # 📤 Отправляем результат в канал
        await bot.send_message(
            CHANNEL_ID,
            result_text,
            parse_mode="HTML",
            reply_to_message_id=bet_msg.message_id,
            reply_markup=get_channel_button()
        )
    finally:
        users.pop(user_id, None)
        active_games.discard(user_id)

@dp.callback_query_handler(lambda c: c.data == "bet_darts")
async def darts_start(call: types.CallbackQuery):
    await call.message.edit_text("Введите сумму для игры в дартс (от 2 до 1 000 000 USDT):", reply_markup=back_button())
    users[call.from_user.id] = {"waiting_darts_amount": True}

@dp.message_handler(lambda message: users.get(message.from_user.id, {}).get("waiting_darts_amount"))
async def darts_amount(msg: types.Message):
    try:
        amount = float(msg.text)
    except:
        await msg.answer("❌ Введите число.")
        return
    
    if amount < 2 or amount > 1000000:
        await msg.answer("❌ Сумма должна быть от 2 до 1 000 000 USDT")
        return
    
    if not sub_balance(msg.from_user.id, amount):
        await msg.answer("❌ Недостаточно средств.")
        users.pop(msg.from_user.id, None)
        return

    users[msg.from_user.id] = {"darts_amount": amount}
    
    kb = InlineKeyboardMarkup(row_width=3)
    kb.add(
        InlineKeyboardButton("🔴 Красное", callback_data="darts_red"),
        InlineKeyboardButton("⚪ Белое", callback_data="darts_white"),
        InlineKeyboardButton("🎯 Центр", callback_data="darts_center")
    )
    await msg.answer("Выберите сектор:", reply_markup=kb)

@dp.message_handler(state=BetStates.waiting_amount)
async def process_amount(msg: types.Message, state: FSMContext):
    try:
        amount = float(msg.text)
    except:
        await msg.answer("❌ Введите число.")
        return
    if amount < 2 or amount > 1000000:
        await msg.answer("❌ Сумма должна быть от 2 до 1 000 000 USDT")
        return
    if not sub_balance(msg.from_user.id, amount):
        await msg.answer("❌ Недостаточно средств.")
        await state.finish()
        return

    users[msg.from_user.id] = {"amount": amount}
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("Чёт", callback_data="even"),
        InlineKeyboardButton("Нечёт", callback_data="odd"),
        InlineKeyboardButton("Больше (4-6)", callback_data="more"),
        InlineKeyboardButton("Меньше (1-3)", callback_data="less"),
    )
    await msg.answer(f"💰 Ставка {amount} USDT. Выберите исход:", reply_markup=kb)
    await state.finish()

@dp.callback_query_handler(lambda c: c.data in ["even", "odd", "more", "less"])
async def play(call: types.CallbackQuery):
    user_id = call.from_user.id

    await call.answer()

    if user_id in active_games:
        await call.message.answer("⏳ Уже обрабатывается ваша ставка — подождите.")
        return

    user = users.get(user_id)
    if not user:
        await call.answer("❌ Ставка не найдена.")
        return

    active_games.add(user_id)
    try:
        choice = call.data
        coef = 2.0 if has_bot_tag(call.from_user) else 1.7
        prize = round(user["amount"] * coef, 2)
        choice_map = {"even": "Чёт", "odd": "Нечёт", "more": "Больше (4-6)", "less": "Меньше (1-3)"}

        nickname = call.from_user.first_name or "Игрок"
        if call.from_user.last_name:
            nickname += f" {call.from_user.last_name}"
        user_link = f'<a href="tg://user?id={user_id}">{nickname}</a>'

        # 📝 сообщение о ставке (с коэффициентом и возможным выигрышем)
        bet_msg = await bot.send_message(
            CHANNEL_ID,
            f"<b>🎲 Новая ставка!\n"
            f"Игрок: {user_link}\n"
            f"💲 Сумма: {user['amount']} USDT\n"
            f"Выбор: {choice_map[choice]}\n"
            f"✊ Коэффициент: {coef}\n"
            f"💎 Возможный выигрыш: {prize} USDT</b>",
            parse_mode="HTML",
            reply_markup=get_channel_button()
        )

        # игроку подтверждение
        kb = InlineKeyboardMarkup(row_width=2)
        kb.add(
            InlineKeyboardButton("📢 Перейти в канал", url=CHANNEL_LINK),
            InlineKeyboardButton("⬅️ Назад", callback_data="back_main")
        )
        await call.message.edit_text("✅ Ваша ставка опубликована в канал", reply_markup=kb)

        # бросаем кубик
        dice_msg = await bot.send_dice(CHANNEL_ID, emoji="🎲", reply_to_message_id=bet_msg.message_id)
        await asyncio.sleep(3)
        dice_value = dice_msg.dice.value

        win = False
        if choice == "even" and dice_value % 2 == 0: win = True
        elif choice == "odd" and dice_value % 2 != 0: win = True
        elif choice == "more" and dice_value >= 4: win = True
        elif choice == "less" and dice_value <= 3: win = True

        update_user(user_id, call.from_user.username, win, user["amount"])

        if win:
            add_balance(user_id, prize)
            result_text = f"<b>💸 Победа!\nИгрок: {user_link}\nВыигрыш: {prize} USDT</b>"
            await call.message.answer(f"🎉 Победа! +{prize} USDT")
            await send_log(
                f"✅ Новый выигрыш\n"
                f"👤 Пользователь: {user_link}\n"
                f"🎰 Тип игры: Кубы\n"
                f"💲 Сумма: {user['amount']} USDT\n"
                f"✊ Коэффициент: {coef}\n"
                f"🍯 Выигрыш: {prize} USDT"
            )
        else:
            result_text = f"<b>😢 Поражение!\nИгрок: {user_link}\nПроиграл: {user['amount']} USDT</b>"
            await call.message.answer("😢 Ты проиграл.")
            await send_log(
                f"❗ Новый проигрыш\n"
                f"👤 Пользователь: {user_link}\n"
                f"🎰 Тип игры: Кубы\n"
                f"💲 Сумма: {user['amount']} USDT\n"
                f"✊ Коэффициент: {coef}\n"
                f"💎 При выигрыше было бы: {prize} USDT"
            )

        # результат в канал как цитата к ставке
        await bot.send_message(
            CHANNEL_ID,
            result_text,
            parse_mode="HTML",
            reply_to_message_id=bet_msg.message_id,
            reply_markup=get_channel_button()
        )
    finally:
        users.pop(user_id, None)
        active_games.discard(user_id)

# ===========================
# ⚔️ PVP-ИГРЫ (кубики)
# ===========================

# лимиты
user_lobby_history = {}
user_active_lobby = set()

@dp.callback_query_handler(lambda c:c.data=="pvp_menu")
async def pvp_intro(call:types.CallbackQuery):
    txt = (
        "⚔️ <b>Что представляет из себя игра PVP</b>\n\n"
        "Если уже есть созданная трибуна — заходите в неё, и автоматически бросаются 2 куба.\n"
        "У кого результат выше — тот получает свою ставку и ставку соперника.\n\n"
        "Если трибуны нет — создайте свою, укажите ставку и тип (публичная или приватная).\n"
        "Если трибуна неактивна 5 минут — она удаляется."
    )
    kb = InlineKeyboardMarkup().add(InlineKeyboardButton("➡️ Далее", callback_data="pvp_next"))
    await call.message.edit_text(txt, parse_mode="HTML", reply_markup=kb)


# автоочистка
async def _clean_expired_lobbies():
    now = datetime.now()
    expired = [lid for lid, l in pvp_lobbies.items() if (now - l["created"]).seconds > 300]
    for lid in expired:
        pvp_lobbies.pop(lid, None)
        if l["creator"] in user_active_lobby:
            user_active_lobby.discard(l["creator"])


# список трибун
@dp.callback_query_handler(lambda c:c.data=="pvp_next")
async def pvp_list(call:types.CallbackQuery):
    await _clean_expired_lobbies()
    kb = InlineKeyboardMarkup(row_width=1)
    if not pvp_lobbies:
        kb.add(InlineKeyboardButton("➕ Создать трибуну", callback_data="pvp_create"))
        kb.add(InlineKeyboardButton("🔑 Войти по коду", callback_data="pvp_enter_code"))
        await call.message.edit_text("📭 Активных трибун нет.\nСоздайте или войдите по коду:", reply_markup=kb)
        return

    for lid, lobby in pvp_lobbies.items():
        icon = "🔒" if lobby["private"] else "🌐"
        kb.add(InlineKeyboardButton(f"{icon} Трибуна №{lid}", callback_data=f"pvp_join_{lid}"))

    kb.add(InlineKeyboardButton("➕ Создать свою", callback_data="pvp_create"))
    kb.add(InlineKeyboardButton("🔑 Войти по коду", callback_data="pvp_enter_code"))
    await call.message.edit_text("📡 Активные трибуны:", reply_markup=kb)


# создание
@dp.callback_query_handler(lambda c:c.data=="pvp_create")
async def pvp_create_start(call:types.CallbackQuery):
    await call.message.edit_text("💰 Введите сумму ставки:", reply_markup=back_button())
    await PvpStates.waiting_bet.set()


@dp.message_handler(state=PvpStates.waiting_bet)
async def pvp_enter_bet(msg:types.Message,state:FSMContext):
    try:
        bet = float(msg.text)
    except:
        await msg.answer("❌ Введите число.")
        return

    if not sub_balance(msg.from_user.id, bet):
        await msg.answer("❌ Недостаточно средств.")
        await state.finish()
        return

    await state.update_data(bet=bet)
    kb = InlineKeyboardMarkup(row_width=2)
    kb.add(
        InlineKeyboardButton("🌐 Публичная", callback_data="pvp_public"),
        InlineKeyboardButton("🔒 Приватная", callback_data="pvp_private")
    )
    await msg.answer("Выберите тип трибуны:", reply_markup=kb)
    await PvpStates.waiting_privacy.set()


# выбор типа
@dp.callback_query_handler(lambda c: c.data in ["pvp_public", "pvp_private"], state=PvpStates.waiting_privacy)
async def pvp_set_privacy(call: types.CallbackQuery, state: FSMContext):
    user_id = call.from_user.id

    # нельзя создать больше 1 активной
    if user_id in user_active_lobby:
        await call.answer("⚠️ Создана только 1 трибуна!", show_alert=True)
        return

    # не больше 5 за минуту
    now = datetime.now()
    history = user_lobby_history.get(user_id, [])
    history = [t for t in history if (now - t).seconds < 60]
    if len(history) >= 5:
        await call.answer("🚫 Можно создать не более 5 трибун в минуту!", show_alert=True)
        return
    history.append(now)
    user_lobby_history[user_id] = history

    private = call.data == "pvp_private"
    await state.update_data(private=private)

    if private:
        await call.message.edit_text("🔑 Введите пароль для приватной трибуны:", reply_markup=back_button())
        await PvpStates.waiting_password.set()
    else:
        await create_lobby(call, state, None)


# создание лобби
async def create_lobby(call: types.CallbackQuery, state: FSMContext, password):
    user = call.from_user
    user_id = user.id

    data = await state.get_data()
    bet = data["bet"]
    private = data["private"]

    lid = random.randint(1000, 9999)
    pvp_lobbies[lid] = {
        "creator": user_id,
        "bet": bet,
        "private": private,
        "password": password,
        "opponent": None,
        "created": datetime.now()
    }

    user_active_lobby.add(user_id)

    async def auto_cleanup():
        await asyncio.sleep(300)
        if lid in pvp_lobbies:
            pvp_lobbies.pop(lid, None)
        user_active_lobby.discard(user_id)
    asyncio.create_task(auto_cleanup())

    privacy = "🔒 Приватная" if private else "🌐 Публичная"
    txt = (
        f"✅ Трибуна ({'прив' if private else 'публ'}) создана!\n"
        f"Тип: {privacy}\n"
        f"Ставка: {bet} USDT\n"
        f"Код: <code>{lid}</code>\n"
        f"{'Пароль: ' + password if password else ''}\n\n"
        "Другой игрок может присоединиться через этот код."
    )

    try:
        await call.message.edit_text(txt, parse_mode="HTML", reply_markup=back_button())
    except Exception:
        await bot.send_message(user_id, txt, parse_mode="HTML", reply_markup=back_button())

    await state.finish()


# вход по коду
@dp.callback_query_handler(lambda c:c.data=="pvp_enter_code")
async def pvp_enter_code_start(call:types.CallbackQuery):
    await call.message.edit_text("🔢 Введите код трибуны:", reply_markup=back_button())
    await PvpStates.waiting_code.set()


@dp.message_handler(state=PvpStates.waiting_code)
async def pvp_code_entered(msg:types.Message,state:FSMContext):
    code_txt = msg.text.strip()
    if not code_txt.isdigit():
        await msg.answer("❌ Некорректный код.")
        await state.finish()
        return

    code = int(code_txt)
    lobby = pvp_lobbies.get(code)
    if not lobby:
        await msg.answer("❌ Трибуна не найдена.")
        await state.finish()
        return

    if lobby["private"]:
        await state.update_data(code=code)
        await msg.answer("🔒 Эта трибуна приватная. Введите пароль:", reply_markup=back_button())
        await PvpStates.waiting_password.set()
        return

    await join_lobby(msg.from_user, code)
    await state.finish()


# вход по кнопке из списка
@dp.callback_query_handler(lambda c:c.data.startswith("pvp_join_"))
async def pvp_join_button(call:types.CallbackQuery,state:FSMContext):
    lid = int(call.data.split("_")[2])
    lobby = pvp_lobbies.get(lid)
    if not lobby:
        await call.answer("❌ Трибуна устарела.")
        return
    if lobby["opponent"]:
        await call.answer("❌ Уже занята.")
        return
    if lobby["private"]:
        await state.update_data(code=lid)
        await bot.send_message(call.from_user.id, "🔒 Эта трибуна приватная. Введите пароль:", reply_markup=back_button())
        await PvpStates.waiting_password.set()
        return
    await join_lobby(call.from_user, lid)
    await call.answer()


# вход в лобби
async def join_lobby(user, lid: int):
    lobby = pvp_lobbies.get(lid)
    if not lobby or lobby["opponent"]:
        return
    if not sub_balance(user.id, lobby["bet"]):
        await bot.send_message(user.id, "❌ Недостаточно средств.")
        return

    lobby["opponent"] = user.id
    kb = InlineKeyboardMarkup().add(InlineKeyboardButton("📢 Перейти в канал", url=CHANNEL_LINK))

    await bot.send_message(
        lobby["creator"],
        f"⚔️ К вашей трибуне присоединился игрок:\n👤 <a href='tg://user?id={user.id}'>{user.full_name}</a>",
        parse_mode="HTML",
        reply_markup=kb
    )
    await bot.send_message(user.id, f"✅ Вы подключились к трибуне № {lid}", reply_markup=kb)

    await play_pvp_dice(lid)


# сама игра (кубики)
async def play_pvp_dice(lid: int):
    lobby = pvp_lobbies.get(lid)
    if not lobby:
        return

    bet = lobby["bet"]
    p1, p2 = lobby["creator"], lobby["opponent"]

    # получаем имена игроков
    u1 = await bot.get_chat(p1)
    u2 = await bot.get_chat(p2)
    name1 = u1.first_name or "Игрок 1"
    name2 = u2.first_name or "Игрок 2"

    await bot.send_message(
    CHANNEL_ID,
    (f"⚔️ <b>Новая ставка (PVP)</b>\nТип игры: 🎲 Кубы\n"
     f"Игрок №1: <a href='tg://user?id={p1}'>{name1}</a>\n"
     f"Игрок №2: <a href='tg://user?id={p2}'>{name2}</a>\n"
     f"Ставка: {bet} USDT"),
    parse_mode="HTML",
    reply_markup=get_channel_button()  # ✅ кнопка "💰 Сделать ставку"
)

    d1 = await bot.send_dice(CHANNEL_ID, emoji="🎲")
    await asyncio.sleep(3)
    d2 = await bot.send_dice(CHANNEL_ID, emoji="🎲")

    v1, v2 = d1.dice.value, d2.dice.value
    winner = p1 if v1 > v2 else p2 if v2 > v1 else None

    if winner:
        prize = round(bet * 2, 2)
        add_balance(winner, prize)
        win_name = name1 if winner == p1 else name2
        await bot.send_message(
    CHANNEL_ID,
    f"🏆 Победил <a href='tg://user?id={winner}'>{win_name}</a>!\n💰 Выдано: {prize} USDT",
    parse_mode="HTML",
    reply_markup=get_channel_button()  # ✅ та же кнопка
)
    else:
        add_balance(p1, bet)
        add_balance(p2, bet)
        await bot.send_message(CHANNEL_ID, "🤝 Ничья! Ставки возвращены.")

    pvp_lobbies.pop(lid, None)

# -------------------------
# Ежедневный бонус
# -------------------------
def get_daily():
    return load_json(DAILY_FILE)

def update_daily(user_id):
    data = get_daily()
    data[str(user_id)] = datetime.now().isoformat()
    save_json(DAILY_FILE, data)

@dp.callback_query_handler(lambda c: c.data == "daily_bonus")
async def daily_bonus(call: types.CallbackQuery):
    data = get_daily()
    last = data.get(str(call.from_user.id))
    if last:
        last_time = datetime.fromisoformat(last)
        if (datetime.now() - last_time).total_seconds() < 86400:
            await call.message.edit_text("🚫 Бонус можно получить раз в 24 часа.")
            return
    add_balance(call.from_user.id, 2)
    update_daily(call.from_user.id)
    await call.message.edit_text("💎 Ежедневный бонус: +2 USDT зачислено!")
    await send_log(
        f"❗Новый сбор ежедневного бонуса\n"
        f"👤 Пользователь: <a href='tg://user?id={call.from_user.id}'>{call.from_user.full_name}</a>\n"
        f"💲 Сумма: 2 USDT\n"
        f"🕰️ Статус: ✅ Выдано"
    )

# -------------------------
# Промокод
# -------------------------
def get_promo():
    return load_json(PROMO_FILE)

def save_promo(data):
    save_json(PROMO_FILE, data)

def activate_promo(user_id: int, code: str):
    data = get_promo()
    if code not in data:
        return False, "❌ Промокод не найден."
    promo = data[code]
    if user_id in promo.get("activated_by", []):
        return False, "🚫 Уже использован."
    if promo["uses_left"] <= 0:
        return False, "❌ Закончился."
    promo["uses_left"] -= 1
    promo.setdefault("activated_by", []).append(user_id)
    amount = promo["amount"]
    if promo["uses_left"] <= 0:
        data.pop(code)
    else:
        data[code] = promo
    save_promo(data)
    add_balance(user_id, amount)
    return True, amount

@dp.callback_query_handler(lambda c: c.data == "promo")
async def promo_start(call: types.CallbackQuery):
    await call.message.edit_text("🎫 Введите промокод:", reply_markup=back_button())
    await PromoStates.waiting_code.set()

@dp.message_handler(state=PromoStates.waiting_code)
async def promo_code_entered(msg: types.Message, state: FSMContext):
    ok, result = activate_promo(msg.from_user.id, msg.text.strip())
    if ok:
        await msg.answer(
            f"✅ Промокод активирован!\n"
            f"🖨️ Название: <b>{msg.text.strip()}</b>\n"
            f"💸 Начислено на баланс: <b>{result}</b>"
        )
        await send_log(
            f"📰 Новая активация промокода!\n"
            f"👤 Пользователь: <a href='tg://user?id={msg.from_user.id}'>{msg.from_user.full_name}</a>\n"
            f"🖨️ Промокод: {msg.text.strip()}\n"
            f"💲 Сумма: {result}\n"
            f"🕰️ Статус: ✅"
        )
    else:
        await msg.answer(result)
        await send_log(
            f"📰 Новая активация промокода!\n"
            f"👤 Пользователь: <a href='tg://user?id={msg.from_user.id}'>{msg.from_user.full_name}</a>\n"
            f"🖨️ Промокод: {msg.text.strip()}\n"
            f"🕰️ Статус: ❗ Неуспешная"
        )
    await state.finish()

# -------------------------
# Админ панель
# -------------------------
@dp.callback_query_handler(lambda c: c.data == "admin_panel")
async def admin_panel(call: types.CallbackQuery):
    if call.from_user.id not in ADMINS_ID: return
    await call.message.edit_text("⚙️ Админ панель:", reply_markup=admin_buttons())

@dp.callback_query_handler(lambda c: c.data == "ban")
async def ban_start(call: types.CallbackQuery):
    if call.from_user.id not in ADMINS_ID: return
    await call.message.edit_text("Введите ID пользователя для бана:", reply_markup=back_button())
    await BanStates.waiting_user_id.set()

@dp.message_handler(state=BanStates.waiting_user_id)
async def ban_get_id(msg: types.Message, state: FSMContext):
    await state.update_data(user_id=msg.text.strip())
    await msg.answer("На сколько часов забанить?")
    await BanStates.waiting_time.set()

@dp.message_handler(state=BanStates.waiting_time)
async def ban_get_time(msg: types.Message, state: FSMContext):
    data = await state.get_data()
    try:
        ban_user(int(data["user_id"]), int(msg.text.strip()))
        await msg.answer("✅ Пользователь забанен.")
    except:
        await msg.answer("❌ Ошибка.")
    await state.finish()

@dp.callback_query_handler(lambda c: c.data == "logs_on")
async def logs_on(call: types.CallbackQuery):
    global LOGS_ENABLED
    LOGS_ENABLED = True
    await call.message.edit_text("✅ Логи включены", reply_markup=admin_buttons())

@dp.callback_query_handler(lambda c: c.data == "logs_off")
async def logs_off(call: types.CallbackQuery):
    global LOGS_ENABLED
    LOGS_ENABLED = False
    await call.message.edit_text("❌ Логи отключены", reply_markup=admin_buttons())

@dp.callback_query_handler(lambda c: c.data == "unban")
async def unban_menu(call: types.CallbackQuery):
    if call.from_user.id not in ADMINS_ID: return
    banlist = load_json(BANLIST_FILE)
    if not banlist:
        await call.message.edit_text("Нет забаненных.", reply_markup=back_button())
        return
    kb = InlineKeyboardMarkup(row_width=1)
    for uid in banlist.keys():
        kb.add(InlineKeyboardButton(f"Разбанить {uid}", callback_data=f"unban_{uid}"))
    kb.add(InlineKeyboardButton("⬅️ Назад", callback_data="back_main"))
    await call.message.edit_text("Выберите:", reply_markup=kb)

@dp.callback_query_handler(lambda c: c.data.startswith("unban_"))
async def unban_user_handler(call: types.CallbackQuery):
    if call.from_user.id not in ADMINS_ID: return
    uid = int(call.data.split("_", 1)[1])
    unban_user(uid)
    await call.message.edit_text(f"✅ Пользователь {uid} разбанен.", reply_markup=back_button())

@dp.callback_query_handler(lambda c: c.data == "stats")
async def stats(call: types.CallbackQuery):
    if call.from_user.id not in ADMINS_ID:
        return

    total_users, wins, losses, bets, win_rate, loss_rate, turnover = get_stats()
    balances = get_cryptopay_balances()

    # функция для форматирования чисел с разделителями
    def fmt(num):
        return "{:,.2f}".format(num).replace(",", " ")

    txt = (
        f"📊 <b>Статистика</b>\n\n"
        f"👥 Пользователей: <b>{fmt(total_users)}</b>\n"
        f"✅ Выигрышей: <b>{fmt(wins)}</b>\n"
        f"❌ Проигрышей: <b>{fmt(losses)}</b>\n"
        f"🎮 Ставок: <b>{fmt(bets)}</b>\n"
        f"📈 WinRate: <b>{win_rate:.2f}%</b>\n"
        f"💰 Оборот: <b>{fmt(turnover)} USDT</b>\n\n"
        f"🎲 <b>Казна:</b>\n"
    )

    txt += f"🟢 USDT: <b>{fmt(balances.get('USDT', 0))}</b>\n"
    txt += f"🔵 TON: <b>{fmt(balances.get('TON', 0))}</b>\n"

    await call.message.edit_text(txt, reply_markup=back_button(), parse_mode="HTML")

@dp.callback_query_handler(lambda c: c.data == "broadcast")
async def broadcast_start(call: types.CallbackQuery):
    if call.from_user.id not in ADMINS_ID: return
    await call.message.edit_text("💬 Введите текст рассылки:", reply_markup=back_button())
    await BroadcastStates.waiting_text.set()


@dp.message_handler(state=BroadcastStates.waiting_text)
async def broadcast_text(msg: types.Message, state: FSMContext):
    await state.update_data(text=msg.text)
    kb = InlineKeyboardMarkup().add(
        InlineKeyboardButton("✅", callback_data="broadcast_with_buttons"),
        InlineKeyboardButton("❌", callback_data="broadcast_without_buttons")
    )
    await msg.answer("Добавить URL-кнопки?", reply_markup=kb)

@dp.callback_query_handler(lambda c: c.data == "broadcast_without_buttons", state=BroadcastStates.waiting_text)
async def broadcast_no_btns(call: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    text = data["text"]
    users_data = load_json(USERS_FILE)
    for uid in users_data.keys():
        try:
            await bot.send_message(int(uid), text)
        except: pass
    await call.message.edit_text(f"✅ Рассылка отправлена {sent} пользователям")
    await state.finish()

@dp.callback_query_handler(lambda c: c.data == "broadcast_with_buttons", state=BroadcastStates.waiting_text)
async def broadcast_with_btns(call: types.CallbackQuery, state: FSMContext):
    await call.message.edit_text(
        "Введите кнопки в формате:\n\n"
        "Название | ссылка\n"
        "Название2 | ссылка2\n\n"
        "(максимум 10)"
    )
    await BroadcastStates.waiting_links.set()


@dp.message_handler(state=BroadcastStates.waiting_links)
async def broadcast_links(msg: types.Message, state: FSMContext):
    data = await state.get_data()
    text = data["text"]

    kb = InlineKeyboardMarkup()
    lines = msg.text.strip().split("\n")
    for line in lines[:10]:
        try:
            name, link = line.split("|")
            kb.add(InlineKeyboardButton(name.strip(), url=link.strip()))
        except:
            continue

    users_data = load_json(USERS_FILE)
    sent = 0
    for uid in users_data.keys():
        try:
            await bot.send_message(int(uid), text, reply_markup=kb)
            sent += 1
        except:
            pass

    await msg.answer(f"✅ Рассылка отправлена {sent} пользователям")
    await state.finish()
# -------------------------
# Назад
# -------------------------
@dp.callback_query_handler(lambda c: c.data == "back_main", state="*")
async def back_main(call: types.CallbackQuery, state: FSMContext):
    await state.finish()
    is_admin = call.from_user.id in ADMINS_ID
    await call.message.edit_text("🎲 Добро пожаловать в MR.dice!", reply_markup=main_buttons(is_admin))

# -------------------------
# Автопост
# -------------------------
async def promo_task():
    emojis = ["💸","💝","📌","❤️","🎁","💢","⚡","🎲","🎰","💎","💰"]
    while True:
        try:
            emoji = random.choice(emojis)
            message = f"{emoji} Ставь в ник приписку @MRdice_robot и забирай выйгрыш с коофицентом ×2 а не ×1.7 !"
            await bot.send_message(
                CHANNEL_ID, 
                message, 
                reply_markup=get_channel_button()
            )
        except Exception as e:
            print(f"[ERROR promo_task]: {e}")
        await asyncio.sleep(1800)

# -------------------------
# GIVEAWAYS (in-memory, no giveaways.json)
# -------------------------
from uuid import uuid4

class GiveawayStates(StatesGroup):
    name = State()
    description = State()
    prize = State()
    winners_count = State()
    hours = State()
    need_subs = State()
    channels = State()

# хранилище активных розыгрышей (теряется при перезапуске)
giveaway_store = {}

def format_total(prize, winners):
    try:
        p = float(prize)
    except:
        p = 0.0
    return round(p * int(winners), 2)

def build_giveaway_message(g):
    total = format_total(g["prize"], g["winners_count"])
    subs_text = "розыгрыш без обязательных подписок!" if not g["channels"] else "чтобы участвовать нужно подписаться на каналы ниже."
    lines = [
        f"🎉 <b>{g['name']}</b>",
        f"{g['description']}",
        "",
        f"💲 Сумма на 1 победителя: <b>{g['prize']}</b> USDT",
        f"👥 Победителей: <b>{g['winners_count']}</b>",
        f"🧾 Всего на призы: <b>{total}</b> USDT",
        f"⏳ Розыгрыш автоматический закончится через <b>{g['hours']}</b> часов, успейте участвовать!",
        f"🏆 Выигрыш будет выдан автоматически на баланс.",
        f"{subs_text}"
    ]
    return "\n".join(lines)

def make_participation_keyboard(gid, channels):
    kb = InlineKeyboardMarkup()
    kb.add(InlineKeyboardButton("🎉 Участвовать", callback_data=f"enter_giveaway|{gid}"))
    if channels:
        for ch in channels:
            name = ch.get("name", "Канал")
            url = ch.get("url")
            if url:
                kb.add(InlineKeyboardButton(name, url=url))
    return kb

@dp.callback_query_handler(lambda c: c.data == "create_giveaway")
async def create_giveaway_start(call: types.CallbackQuery):
    if call.from_user.id not in ADMINS_ID:
        return
    await call.message.edit_text("Введите название розыгрыша:", reply_markup=back_button())
    await GiveawayStates.name.set()

@dp.message_handler(state=GiveawayStates.name)
async def giveaway_name(msg: types.Message, state: FSMContext):
    await state.update_data(name=msg.text.strip())
    await msg.answer("Введите описание розыгрыша:")
    await GiveawayStates.description.set()

@dp.message_handler(state=GiveawayStates.description)
async def giveaway_desc(msg: types.Message, state: FSMContext):
    await state.update_data(description=msg.text.strip())
    await msg.answer("Введите сумму USDT на 1 победителя (например: 1.5):")
    await GiveawayStates.prize.set()

@dp.message_handler(state=GiveawayStates.prize)
async def giveaway_prize(msg: types.Message, state: FSMContext):
    try:
        p = float(msg.text.strip())
        if p <= 0:
            raise ValueError()
    except:
        await msg.answer("❌ Введите корректное число (пример: 1 или 1.5).")
        return
    await state.update_data(prize=round(p, 4))
    await msg.answer("Введите количество победителей (например: 3):")
    await GiveawayStates.winners_count.set()

@dp.message_handler(state=GiveawayStates.winners_count)
async def giveaway_winners(msg: types.Message, state: FSMContext):
    try:
        cnt = int(msg.text.strip())
        if cnt <= 0:
            raise ValueError()
    except:
        await msg.answer("❌ Введите целое число > 0.")
        return
    await state.update_data(winners_count=cnt)
    await msg.answer("Через сколько часов закончить розыгрыш? (можно дробное, например: 1.5)")
    await GiveawayStates.hours.set()

@dp.message_handler(state=GiveawayStates.hours)
async def giveaway_hours(msg: types.Message, state: FSMContext):
    try:
        hrs = float(msg.text.strip())
        if hrs <= 0:
            raise ValueError()
    except:
        await msg.answer("❌ Введите число часов > 0.")
        return
    await state.update_data(hours=hrs)
    kb = InlineKeyboardMarkup().add(
        InlineKeyboardButton("❌ Без подписок", callback_data="need_subs_no"),
        InlineKeyboardButton("✅ С подписками", callback_data="need_subs_yes")
    )
    await msg.answer("Розыгрыш с обязательными подписками?", reply_markup=kb)
    await GiveawayStates.need_subs.set()

@dp.callback_query_handler(lambda c: c.data in ["need_subs_no", "need_subs_yes"], state=GiveawayStates.need_subs)
async def giveaway_need_subs(call: types.CallbackQuery, state: FSMContext):
    need = (call.data == "need_subs_yes")
    await state.update_data(need_subs=need)
    if not need:
        data = await state.get_data()
        gid = str(uuid4())[:8]
        g = {
            "id": gid,
            "name": data["name"],
            "description": data["description"],
            "prize": data["prize"],
            "winners_count": data["winners_count"],
            "hours": data["hours"],
            "channels": [],
            "participants": set(),
            "created_by": call.from_user.id,
            "start_ts": datetime.now().timestamp()
        }
        giveaway_store[gid] = g
        msg_text = build_giveaway_message(g)
        kb = make_participation_keyboard(gid, [])
        await bot.send_message(CHANNEL_ID, msg_text, parse_mode="HTML", reply_markup=kb)
        await call.message.edit_text("✅ Розыгрыш опубликован в канале (без подписок).", reply_markup=admin_buttons())
        asyncio.create_task(_schedule_end(gid, data["hours"]))
        await state.finish()
    else:
        await call.message.edit_text(
            "Вставьте до 10 каналов (каждый в новой строке) в формате:\nИмя канала | https://t.me/channelname\n\n"
            "❗ ТАКЖЕ ОБЯЗАТЕЛЬНО ДОБАВЬТЕ ЭТОГО БОТА В КАЧЕСТВЕ АДМИНИСТРАТОРА В КАЖДОМ ИЗ КАНАЛОВ ❗",
            reply_markup=back_button()
        )
        await GiveawayStates.channels.set()

@dp.message_handler(state=GiveawayStates.channels)
async def giveaway_channels(msg: types.Message, state: FSMContext):
    lines = [l.strip() for l in msg.text.strip().splitlines() if l.strip()]
    channels = []
    for line in lines[:10]:
        try:
            name, url = line.split("|", 1)
            name = name.strip()
            url = url.strip()
            if url.endswith("/"):
                url = url[:-1]
            part = url.split("/")[-1]
            channels.append({"name": name or part, "url": url, "username": part})
        except:
            continue
    if not channels:
        await msg.answer("❌ Не удалось распознать каналы. Попробуй ещё раз (Имя | https://t.me/...).")
        return

    data = await state.get_data()
    gid = str(uuid4())[:8]
    g = {
        "id": gid,
        "name": data["name"],
        "description": data["description"],
        "prize": data["prize"],
        "winners_count": data["winners_count"],
        "hours": data["hours"],
        "channels": channels,
        "participants": set(),
        "created_by": msg.from_user.id,
        "start_ts": datetime.now().timestamp()
    }
    giveaway_store[gid] = g
    msg_text = build_giveaway_message(g)
    kb = make_participation_keyboard(gid, channels)
    await bot.send_message(CHANNEL_ID, msg_text, parse_mode="HTML", reply_markup=kb)
    await msg.answer("✅ Розыгрыш с подписками опубликован в канал.", reply_markup=admin_buttons())
    asyncio.create_task(_schedule_end(gid, g["hours"]))
    await state.finish()

@dp.callback_query_handler(lambda c: c.data and c.data.startswith("enter_giveaway|"))
async def enter_giveaway(call: types.CallbackQuery):
    _, gid = call.data.split("|", 1)
    g = giveaway_store.get(gid)
    if not g:
        await call.answer("❌ Розыгрыш не найден или уже завершён.")
        return
    user_id = call.from_user.id
    if g["channels"]:
        not_subbed = []
        for ch in g["channels"]:
            uname = ch.get("username")
            try:
                target = uname if uname.startswith("@") else f"@{uname}"
                mem = await bot.get_chat_member(target, user_id)
                if mem.status in ["left", "kicked"]:
                    not_subbed.append(ch["name"])
            except:
                not_subbed.append(ch["name"])
        if not_subbed:
            await call.answer(f"❌ Не подписан на: {', '.join(not_subbed)}", show_alert=True)
            return
    participants = g.get("participants", set())
    participants.add(user_id)
    g["participants"] = participants
    giveaway_store[gid] = g
    await call.answer("✅ Вы участвуете в розыгрыше! Удачи!", show_alert=True)

async def _schedule_end(gid: str, hours: float):
    await asyncio.sleep(max(0.1, hours * 3600))
    g = giveaway_store.get(gid)
    if not g:
        return
    participants = list(g.get("participants", []))
    winners = []
    if participants:
        random.shuffle(participants)
        cnt = min(len(participants), int(g["winners_count"]))
        winners = participants[:cnt]
        for uid in winners:
            try:
                add_balance(uid, float(g["prize"]))
            except:
                pass
    total_paid = format_total(g["prize"], len(winners))
    if winners:
        winners_text = "\n".join([f"- <a href='tg://user?id={w}'>Пользователь</a>" for w in winners])
    else:
        winners_text = "Победителей нет — участников не было."
    res_text = (
        f"🏁 Розыгрыш <b>{g['name']}</b> завершён.\n\n"
        f"Победители:\n{winners_text}\n\n"
        f"На баланс выдано: <b>{total_paid} USDT</b>"
    )
    try:
        await bot.send_message(CHANNEL_ID, res_text, parse_mode="HTML")
    except:
        pass
    giveaway_store.pop(gid, None)

# ============================================================
# 🎲 1 РАЗ В 24 ЧАСА — КИДАНИЕ 2 КУБОВ
# ============================================================

DICE_FILE = "daily_dice.json"  # {"user_id": "last_time_iso"}
dice_anti_spam = set()

def get_dice_data():
    return load_json(DICE_FILE)

def save_dice_data(data):
    save_json(DICE_FILE, data)


@dp.callback_query_handler(lambda c: c.data == "daily_dice")
async def daily_dice_menu(call: types.CallbackQuery):
    user_id = call.from_user.id
    data = get_dice_data()
    last_time = data.get(str(user_id))
    now = datetime.now()

    # Проверка — 24ч прошло?
    if last_time:
        last = datetime.fromisoformat(last_time)
        diff = (now - last).total_seconds()
        if diff < 86400:
            h = int((86400 - diff) // 3600)
            m = int(((86400 - diff) % 3600) // 60)
            await call.message.edit_text(
                f"⏳ Уже играли сегодня!\nСледующая попытка через {h}ч {m}мин.",
                reply_markup=back_button()
            )
            return

    txt = (
        "🎲 <b>Инфо —</b>\n\n"
        "Бот бросит 2 куба.\n"
        "Если на обоих выпадет одно и то же число — вы получите 💎 <b>777 USDT</b>!\n\n"
        "Доступно 1 раз в 24 часа."
    )

    kb = InlineKeyboardMarkup().add(
        InlineKeyboardButton("🎲 Бросить кубы", callback_data="dice_roll"),
        InlineKeyboardButton("⬅️ Назад", callback_data="back_main")
    )
    await call.message.edit_text(txt, parse_mode="HTML", reply_markup=kb)


@dp.callback_query_handler(lambda c: c.data == "dice_roll")
async def dice_roll(call: types.CallbackQuery):
    user_id = call.from_user.id

    # Антидюп
    if user_id in dice_anti_spam:
        await call.answer("❌ Не дюпай.❌", show_alert=True)
        return
    dice_anti_spam.add(user_id)

    # Проверка кулдауна
    data = get_dice_data()
    now = datetime.now()
    last_time = data.get(str(user_id))
    if last_time:
        last = datetime.fromisoformat(last_time)
        if (now - last).total_seconds() < 86400:
            await call.answer("⏳ Ещё не прошло 24 часа.", show_alert=True)
            dice_anti_spam.discard(user_id)
            return

    await call.message.answer("🎲 Бросаем кубы...")

    # Кидаем 2 куба
    d1 = await bot.send_dice(call.message.chat.id, emoji="🎲")
    await asyncio.sleep(4)
    d2 = await bot.send_dice(call.message.chat.id, emoji="🎲")
    await asyncio.sleep(4)

    v1, v2 = d1.dice.value, d2.dice.value

    # Проверяем результат
    if v1 == v2:
        reward = 777
        add_balance(user_id, reward)
        await call.message.answer(f"🎉 Выпало {v1} и {v2} — совпадение!\n💎 На баланс зачислено {reward} USDT.")
        await send_log(
            f"🎲 Ежедневные кубы!\n👤 <a href='tg://user?id={user_id}'>{call.from_user.full_name}</a>\n🎯 Выпало: {v1} и {v2}\n💰 Приз: {reward} USDT"
        )
    else:
        await call.message.answer(f"😢 Выпало {v1} и {v2} — не совпало.\nПопробуйте снова через 24 часа!")

    # Сохраняем время игры
    data[str(user_id)] = now.isoformat()
    save_dice_data(data)

    # Снимаем антидюп
    await asyncio.sleep(2)
    dice_anti_spam.discard(user_id)

# ===========================
# 🔒 Ban Middleware (глобальная проверка бана)
# ===========================
class BanMiddleware(BaseMiddleware):
    async def on_pre_process_update(self, update, data):
        user_id = None
        if update.message:
            user_id = update.message.from_user.id
        elif update.callback_query:
            user_id = update.callback_query.from_user.id

        if user_id and is_banned(user_id):
            if update.callback_query:
                await update.callback_query.answer("🚫 Вы забанены.", show_alert=True)
            elif update.message:
                await update.message.answer("🚫 Вы забанены.")
            raise CancelHandler()

# -------------------------
# RUN
# -------------------------
async def on_startup(_):
    asyncio.create_task(promo_task())


if __name__ == "__main__":
    executor.start_polling(dp, skip_updates=True, on_startup=on_startup)