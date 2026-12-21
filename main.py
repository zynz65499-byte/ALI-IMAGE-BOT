
# -*- coding: utf-8 -*-

import os
import io
import sqlite3
import asyncio
import logging
from datetime import datetime, timezone

from google import genai
from google.genai import types

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
)

from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    PreCheckoutQueryHandler,
    ContextTypes,
    filters,
)

# =====================================
# SETTINGS
# =====================================

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

ADMIN_IDS = [9028652069]

GEMINI_MODEL = "gemini-2.5-flash-image"

DB_NAME = "database.db"

DAILY_FREE_IMAGES = 3

PACKAGES = {
    "10": {"images": 10, "stars": 80},
    "30": {"images": 30, "stars": 100},
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger(__name__)


# =====================================
# DATABASE
# =====================================

def connect_db():
    return sqlite3.connect(DB_NAME, timeout=30)


def init_db():

    with connect_db() as con:

        con.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                free_used INTEGER DEFAULT 0,
                credits INTEGER DEFAULT 0,
                daily_date TEXT
            )
        """)

        # دعم قواعد البيانات القديمة
        columns = [
            row[1]
            for row in con.execute(
                "PRAGMA table_info(users)"
            ).fetchall()
        ]

        if "daily_date" not in columns:
            con.execute(
                "ALTER TABLE users ADD COLUMN daily_date TEXT"
            )

        con.execute("""
            CREATE TABLE IF NOT EXISTS payments (
                charge_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                images INTEGER NOT NULL,
                stars INTEGER NOT NULL
            )
        """)


def is_admin(user_id):
    return user_id in ADMIN_IDS


def register_user(user_id):

    with connect_db() as con:

        con.execute("""
            INSERT OR IGNORE INTO users (user_id)
            VALUES (?)
        """, (user_id,))


def get_user(user_id):

    register_user(user_id)

    today = datetime.now(timezone.utc).date().isoformat()

    with connect_db() as con:

        row = con.execute("""
            SELECT free_used, credits, daily_date
            FROM users
            WHERE user_id = ?
        """, (user_id,)).fetchone()

        free_used, credits, daily_date = row

        if daily_date != today:

            free_used = 0

            con.execute("""
                UPDATE users
                SET free_used = 0, daily_date = ?
                WHERE user_id = ?
            """, (today, user_id))

        return free_used, credits


# =====================================
# RESERVE GENERATION
# =====================================

def reserve_generation(user_id):

    if is_admin(user_id):
        return "admin"

    today = datetime.now(timezone.utc).date().isoformat()

    con = connect_db()

    try:

        con.execute("BEGIN IMMEDIATE")

        con.execute("""
            INSERT OR IGNORE INTO users (user_id)
            VALUES (?)
        """, (user_id,))

        row = con.execute("""
            SELECT free_used, credits, daily_date
            FROM users
            WHERE user_id = ?
        """, (user_id,)).fetchone()

        free_used, credits, daily_date = row

        if daily_date != today:
            free_used = 0

        if free_used < DAILY_FREE_IMAGES:

            con.execute("""
                UPDATE users
                SET free_used = ?, daily_date = ?
                WHERE user_id = ?
            """, (free_used + 1, today, user_id))

            con.commit()

            return "free"

        if credits > 0:

            con.execute("""
                UPDATE users
                SET credits = credits - 1
                WHERE user_id = ?
            """, (user_id,))

            con.commit()

            return "credit"

        con.commit()

        return None

    except Exception:

        con.rollback()
        raise

    finally:

        con.close()


# =====================================
# RESTORE GENERATION
# =====================================

def restore_generation(user_id, source):

    if source == "admin":
        return

    today = datetime.now(timezone.utc).date().isoformat()

    with connect_db() as con:

        if source == "free":

            con.execute("""
                UPDATE users
                SET free_used = CASE
                    WHEN daily_date = ?
                    THEN MAX(0, free_used - 1)
                    ELSE free_used
                END
                WHERE user_id = ?
            """, (today, user_id))

        elif source == "credit":

            con.execute("""
                UPDATE users
                SET credits = credits + 1
                WHERE user_id = ?
            """, (user_id,))


# =====================================
# ADD CREDITS
# =====================================

def add_credits(user_id, amount):

    register_user(user_id)

    with connect_db() as con:

        con.execute("""
            UPDATE users
            SET credits = credits + ?
            WHERE user_id = ?
        """, (amount, user_id))


# =====================================
# PAYMENTS
# =====================================

def add_payment(user_id, charge_id, images, stars):

    with connect_db() as con:

        cur = con.execute("""
            INSERT OR IGNORE INTO payments
            (charge_id, user_id, images, stars)
            VALUES (?, ?, ?, ?)
        """, (charge_id, user_id, images, stars))

        if cur.rowcount == 1:

            con.execute("""
                UPDATE users
                SET credits = credits + ?
                WHERE user_id = ?
            """, (images, user_id))

            return True

        return False


# =====================================
# KEYBOARDS
# =====================================

def main_keyboard():

    return InlineKeyboardMarkup([

        [
            InlineKeyboardButton(
                "🎨 توليد صورة",
                callback_data="generate"
            )
        ],

        [
            InlineKeyboardButton(
                "⭐ شراء صور",
                callback_data="buy"
            )
        ],

        [
            InlineKeyboardButton(
                "👤 حسابي",
                callback_data="account"
            )
        ],

    ])


def buy_keyboard():

    return InlineKeyboardMarkup([

        [
            InlineKeyboardButton(
                "🎁 10 صور - 80 ⭐",
                callback_data="buy_10"
            )
        ],

        [
            InlineKeyboardButton(
                "💎 30 صورة - 100 ⭐",
                callback_data="buy_30"
            )
        ],

        [
            InlineKeyboardButton(
                "🔙 رجوع",
                callback_data="home"
            )
        ],

    ])


def admin_keyboard():

    return InlineKeyboardMarkup([

        [
            InlineKeyboardButton(
                "📊 الإحصائيات",
                callback_data="admin_stats"
            )
        ],

        [
            InlineKeyboardButton(
                "➕ إضافة صور لمستخدم",
                callback_data="admin_add"
            )
        ],

        [
            InlineKeyboardButton(
                "🔙 الرئيسية",
                callback_data="home"
            )
        ],

    ])


# =====================================
# START
# =====================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):

    user = update.effective_user

    register_user(user.id)

    if is_admin(user.id):

        welcome = f"""
👑 أهلاً بك أيها المدير {user.first_name}

🎨 توليد مجاني بلا حدود من رصيد البوت.
⭐ لا تحتاج إلى شراء نجوم.
💎 جميع الباقات متاحة لك.
🔐 صلاحيات الإدارة كاملة.
"""

        keyboard = main_keyboard()

    else:

        free_used, credits = get_user(user.id)

        remaining = max(0, DAILY_FREE_IMAGES - free_used)

        welcome = f"""
👋 أهلاً بك {user.first_name}

🎨 مرحباً بك في ALI IMAGE BOT

أنشئ صوراً احترافية بالذكاء الاصطناعي.

🎁 المجاني اليومي: 3 صور
🆓 المتبقي اليوم: {remaining}
⭐ رصيدك المدفوع: {credits}

اختر من القائمة:
"""

        keyboard = main_keyboard()

    await update.message.reply_text(
        welcome,
        reply_markup=keyboard
    )


# =====================================
# ADMIN PANEL
# =====================================

async def admin_command(update, context):

    if not is_admin(update.effective_user.id):

        await update.message.reply_text(
            "❌ ليس لديك صلاحية."
        )

        return

    await update.message.reply_text(
        "👑 لوحة إدارة ALI IMAGE BOT",
        reply_markup=admin_keyboard()
    )


async def admin_stats(query):

    with connect_db() as con:

        users = con.execute(
            "SELECT COUNT(*) FROM users"
        ).fetchone()[0]

        credits = con.execute(
            "SELECT COALESCE(SUM(credits), 0) FROM users"
        ).fetchone()[0]

        payments = con.execute(
            "SELECT COUNT(*) FROM payments"
        ).fetchone()[0]

    await query.edit_message_text(
        f"""
📊 إحصائيات البوت

👥 المستخدمون: {users}
⭐ مجموع أرصدة الصور: {credits}
💳 عمليات الدفع: {payments}
""",
        reply_markup=admin_keyboard()
    )


async def admin_add(update, context):

    query = update.callback_query

    if not is_admin(query.from_user.id):

        await query.answer(
            "غير مسموح",
            show_alert=True
        )

        return

    await query.answer()

    context.user_data["admin_waiting"] = "add"

    await query.message.reply_text(
        """
➕ إضافة صور لمستخدم

أرسل:

USER_ID AMOUNT

مثال:

123456789 50
"""
    )


async def admin_text_handler(update, context):

    if not is_admin(update.effective_user.id):
        return

    if context.user_data.get("admin_waiting") != "add":
        return

    parts = update.message.text.strip().split()

    if len(parts) != 2:

        await update.message.reply_text(
            "❌ الصيغة: USER_ID AMOUNT"
        )

        return

    try:

        user_id = int(parts[0])
        amount = int(parts[1])

        if user_id <= 0 or amount <= 0 or amount > 100000:
            raise ValueError

    except ValueError:

        await update.message.reply_text(
            "❌ بيانات غير صحيحة."
        )

        return

    add_credits(user_id, amount)

    context.user_data.pop("admin_waiting", None)

    await update.message.reply_text(
        f"✅ تمت إضافة {amount} صورة للمستخدم {user_id}."
    )


# =====================================
# ACCOUNT
# =====================================

async def account(query):

    user_id = query.from_user.id

    if is_admin(user_id):

        await query.edit_message_text(
            """
👑 حساب الأدمن

🎨 التوليد: مجاني بلا حدود.
⭐ الدفع: غير مطلوب.
💎 الباقات: مفتوحة.
""",
            reply_markup=main_keyboard()
        )

        return

    free_used, credits = get_user(user_id)

    remaining = max(0, DAILY_FREE_IMAGES - free_used)

    await query.edit_message_text(
        f"""
👤 حسابك

🎁 الصور المجانية المستخدمة اليوم: {free_used}/3
🆓 المتبقي اليوم: {remaining}
⭐ الصور المدفوعة: {credits}
""",
        reply_markup=main_keyboard()
    )


# =====================================
# BUY
# =====================================

async def buy_menu(query):

    if is_admin(query.from_user.id):

        await query.edit_message_text(
            "👑 جميع الباقات مجانية لك."
        )

        return

    await query.edit_message_text(
        """
⭐ متجر الصور

🎁 10 صور مقابل 80 نجمة.
💎 30 صورة مقابل 100 نجمة.

اختر الباقة:
""",
        reply_markup=buy_keyboard()
    )


async def create_invoice(query, context):

    user_id = query.from_user.id

    if is_admin(user_id):

        await query.answer(
            "👑 الباقات مجانية لك.",
            show_alert=True
        )

        return

    package_id = query.data.replace("buy_", "")

    package = PACKAGES.get(package_id)

    if not package:
        await query.answer("باقة غير صالحة.")
        return

    await query.answer()

    await context.bot.send_invoice(
        chat_id=query.message.chat_id,
        title=f"{package['images']} AI Images",
        description=f"باقة تحتوي على {package['images']} صورة.",
        payload=f"pack:{package_id}",
        provider_token="",
        currency="XTR",
        prices=[
            LabeledPrice(
                f"{package['images']} صور",
                package["stars"]
            )
        ]
    )


async def precheckout(update, context):

    query = update.pre_checkout_query

    payload = query.invoice_payload

    valid = False

    if payload.startswith("pack:"):

        package_id = payload.split(":", 1)[1]

        package = PACKAGES.get(package_id)

        if package:

            valid = (
                query.currency == "XTR"
                and query.total_amount == package["stars"]
                and not is_admin(query.from_user.id)
            )

    await query.answer(
        ok=valid,
        error_message=None if valid else "الفاتورة غير صالحة."
    )


async def successful_payment(update, context):

    payment = update.message.successful_payment

    payload = payment.invoice_payload

    if not payload.startswith("pack:"):
        return

    package_id = payload.split(":", 1)[1]

    package = PACKAGES.get(package_id)

    if not package:
        return

    user_id = update.effective_user.id

    if is_admin(user_id):
        return

    if (
        payment.currency != "XTR"
        or payment.total_amount != package["stars"]
    ):
        return

    register_user(user_id)

    added = add_payment(
        user_id,
        payment.telegram_payment_charge_id,
        package["images"],
        package["stars"]
    )

    if added:

        await update.message.reply_text(
            f"""
🎉 تم الدفع بنجاح!

⭐ تمت إضافة {package['images']} صورة لرصيدك.

شكراً لاستخدام ALI IMAGE BOT 👑
""",
            reply_markup=main_keyboard()
        )

    else:

        await update.message.reply_text(
            "هذه العملية مسجلة مسبقاً."
        )


# =====================================
# GEMINI IMAGE GENERATION
# =====================================

def generate_image(prompt):

    client = genai.Client(
        api_key=GEMINI_API_KEY
    )

    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_modalities=["TEXT", "IMAGE"]
        )
    )

    for candidate in response.candidates or []:

        if not candidate.content:
            continue

        for part in candidate.content.parts or []:

            if part.inline_data and part.inline_data.data:

                return (
                    part.inline_data.data,
                    part.inline_data.mime_type or "image/png"
                )

    raise RuntimeError(
        "لم يتم العثور على صورة في استجابة Gemini."
    )


# =====================================
# GENERATE HANDLER
# =====================================

async def generate_handler(update, context):

    user_id = update.effective_user.id

    prompt = update.message.text.strip()

    if len(prompt) < 3:

        await update.message.reply_text(
            "اكتب وصفاً أطول للصورة."
        )

        return

    if len(prompt) > 2000:

        await update.message.reply_text(
            "الوصف طويل جداً. الحد الأقصى 2000 حرف."
        )

        return

    source = reserve_generation(user_id)

    if source is None:

        await update.message.reply_text(
            """
❌ انتهت صورك المجانية اليومية ورصيدك.

🎁 تتجدد 3 صور مجانية يومياً.

⭐ أو اشترِ باقة صور للمتابعة.
""",
            reply_markup=buy_keyboard()
        )

        return

    status = await update.message.reply_text(
        "🎨 جارٍ إنشاء صورتك الاحترافية...\nيرجى الانتظار."
    )

    try:

        image_data, mime_type = await asyncio.to_thread(
            generate_image,
            prompt
        )

        extension = "jpg" if "jpeg" in mime_type else "png"

        photo = io.BytesIO(image_data)
        photo.name = f"ali_image.{extension}"

        await update.message.reply_photo(
            photo=photo,
            caption="✨ تم إنشاء صورتك بواسطة ALI IMAGE BOT"
        )

        if is_admin(user_id):

            balance_text = "👑 الأدمن: توليد مجاني بلا حدود."

        else:

            free_used, credits = get_user(user_id)

            remaining = max(0, DAILY_FREE_IMAGES - free_used)

            balance_text = (
                f"🎁 المجاني المتبقي اليوم: {remaining}\n"
                f"⭐ الرصيد المدفوع: {credits}"
            )

        await update.message.reply_text(
            f"🎉 تمت عملية التوليد!\n\n{balance_text}",
            reply_markup=main_keyboard()
        )

        await status.delete()

    except Exception:

        logger.exception("Image generation failed")

        restore_generation(user_id, source)

        await status.edit_text(
            "❌ حدث خطأ أثناء توليد الصورة.\n"
            "تم إرجاع رصيد الصورة، حاول مرة أخرى."
        )


# =====================================
# CALLBACKS
# =====================================

async def callbacks(update, context):

    query = update.callback_query

    if query.data == "generate":

        await query.answer()

        context.user_data["waiting_prompt"] = True

        await query.message.reply_text(
            "🎨 أرسل وصف الصورة التي تريد إنشاءها."
        )

    elif query.data == "buy":

        await query.answer()

        await buy_menu(query)

    elif query.data == "account":

        await query.answer()

        await account(query)

    elif query.data.startswith("buy_"):

        await create_invoice(query, context)

    elif query.data == "admin_stats":

        if not is_admin(query.from_user.id):

            await query.answer(
                "غير مسموح",
                show_alert=True
            )

            return

        await query.answer()

        await admin_stats(query)

    elif query.data == "admin_add":

        await admin_add(update, context)

    elif query.data == "home":

        await query.answer()

        context.user_data.pop("waiting_prompt", None)

        await query.edit_message_text(
            "👑 القائمة الرئيسية",
            reply_markup=main_keyboard()
        )


# =====================================
# TEXT ROUTER
# =====================================

async def text_router(update, context):

    if context.user_data.get("admin_waiting") == "add":

        await admin_text_handler(update, context)

        return

    if context.user_data.get("waiting_prompt"):

        context.user_data["waiting_prompt"] = False

        await generate_handler(update, context)

        return

    await update.message.reply_text(
        "اختر توليد صورة من القائمة أولاً.",
        reply_markup=main_keyboard()
    )


# =====================================
# MAIN
# =====================================

def main():

    if not BOT_TOKEN:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN غير موجود."
        )

    if not GEMINI_API_KEY:
        raise RuntimeError(
            "GEMINI_API_KEY غير موجود."
        )

    init_db()

    app = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .build()
    )

    app.add_handler(
        CommandHandler("start", start)
    )

    app.add_handler(
        CommandHandler("admin", admin_command)
    )

    app.add_handler(
        CallbackQueryHandler(callbacks)
    )

    app.add_handler(
        PreCheckoutQueryHandler(precheckout)
    )

    app.add_handler(
        MessageHandler(
            filters.SUCCESSFUL_PAYMENT,
            successful_payment
        )
    )

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            text_router
        )
    )

    logger.info("ALI IMAGE BOT IS RUNNING")

    app.run_polling()


if __name__ == "__main__":
    main()
