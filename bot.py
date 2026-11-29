import json
import os
import re
from datetime import datetime, time, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.constants import ChatMemberStatus
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

EAT = ZoneInfo("Africa/Addis_Ababa")
DATA_FILE = Path("prompts.json")
STATE_FILE = Path("state.json")

# REPLACE THESE TWO IDs WITH YOUR REAL GROUP CHAT IDs
GROUPS = {
    -1001111111111: {
        "name": "Gelan Math Club",
        "track": "math",
        "hour": 17,
        "minute": 0,
    },
    -1002222222222: {
        "name": "Cyber & AI Boys",
        "track": "cyber_ai",
        "hour": 18,
        "minute": 30,
    },
}

# Basic suspicious URL filter for non-admins (blocks IP links & common URL shorteners)
BLOCKED_URL_PATTERN = re.compile(
    r"(https?://\d{1,3}(?:\.\d{1,3}){3}|bit\.ly/|tinyurl\.com/|t\.me/\+)",
    re.IGNORECASE,
)


def load_json(path: Path, default: dict) -> dict:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def get_state() -> dict:
    return load_json(
        STATE_FILE,
        {
            "index": {"math": 0, "cyber_ai": 0},
            "active": {},
            "last_msg_ts": {},
        },
    )


async def is_group_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    chat = update.effective_chat
    msg = update.effective_message
    user = update.effective_user
    if not chat:
        return False
    # Anonymous admins or messages sent as the group/linked channel have sender_chat
    if msg and msg.sender_chat and msg.sender_chat.id == chat.id:
        return True
    if not user or user.is_bot:
        return False
    # Telegram's built-in GroupAnonymousBot (1087968824) represents anonymous admins
    if user.id == 1087968824:
        return True
    member = await context.bot.get_chat_member(chat.id, user.id)
    return member.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)


async def post_next_prompt(chat_id: int, context: ContextTypes.DEFAULT_TYPE) -> None:
    cfg = GROUPS.get(chat_id)
    if not cfg:
        return

    track = cfg["track"]
    prompts = load_json(DATA_FILE, {"math": [], "cyber_ai": []}).get(track, [])
    if not prompts:
        return

    state = get_state()
    idx = state["index"].get(track, 0) % len(prompts)
    item = prompts[idx]

    state["index"][track] = (idx + 1) % len(prompts)
    state["active"][str(chat_id)] = item
    save_json(STATE_FILE, state)

    badge = "📐 DAILY MATH CHALLENGE" if track == "math" else "🛡️ CYBER & AI BRIEFING"
    text = (
        f"*{badge}*\n"
        f"*{item['title']}*\n\n"
        f"{item['question']}\n\n"
        f"💬 Reply with your answer | 💡 /hint | ✅ /reveal (admins)"
    )
    await context.bot.send_message(chat_id=chat_id, text=text, parse_mode="Markdown")


async def scheduled_post(context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = context.job.data["chat_id"]
    await post_next_prompt(chat_id, context)


async def inactivity_check(context: ContextTypes.DEFAULT_TYPE) -> None:
    state = get_state()
    now_ts = datetime.now(timezone.utc).timestamp()
    for chat_id, cfg in GROUPS.items():
        last_ts = state["last_msg_ts"].get(str(chat_id), now_ts)
        # If quiet for more than 18 hours, send a single discussion nudge
        if now_ts - last_ts > 18 * 3600:
            state["last_msg_ts"][str(chat_id)] = now_ts
            save_json(STATE_FILE, state)
            nudge = (
                "Quiet in here today—who has a tough math problem or shortcut to share?"
                if cfg["track"] == "math"
                else "Quiet in here today—what CTF box, CVE, or AI tool are you testing this week?"
            )
            await context.bot.send_message(chat_id=chat_id, text=nudge)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Club Manager Bot online.\n"
        "Commands:\n"
        "/hint - Get a hint for today's active prompt\n"
        "/reveal - Reveal the solution (Admins only)\n"
        "/postnow - Post the next scheduled prompt immediately (Admins only)"
    )


async def cmd_hint(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = str(update.effective_chat.id)
    active = get_state().get("active", {}).get(chat_id)
    if not active:
        await update.message.reply_text("No active challenge yet. Ask an admin to run /postnow.")
        return
    await update.message.reply_text(f"💡 *Hint:* {active['hint']}", parse_mode="Markdown")


async def cmd_reveal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await is_group_admin(update, context):
        await update.message.reply_text("Only group admins can reveal the solution.")
        return
    chat_id = str(update.effective_chat.id)
    active = get_state().get("active", {}).get(chat_id)
    if not active:
        await update.message.reply_text("No active challenge to reveal.")
        return
    await update.message.reply_text(
        f"✅ *Solution ({active['title']}):*\n{active['solution']}",
        parse_mode="Markdown",
    )


async def cmd_postnow(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.effective_chat:
        return
    if not await is_group_admin(update, context):
        await update.message.reply_text("Only group admins can trigger /postnow.")
        return
    chat_id = update.effective_chat.id
    if chat_id not in GROUPS:
        await update.message.reply_text(f"This chat ID (`{chat_id}`) is not configured in GROUPS.", parse_mode="Markdown")
        return
    await post_next_prompt(chat_id, context)


async def welcome_member(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    cfg = GROUPS.get(chat_id)
    if not cfg or not update.message.new_chat_members:
        return
    for member in update.message.new_chat_members:
        if member.is_bot:
            continue
        await update.message.reply_text(
            f"Welcome to *{cfg['name']}*, {member.first_name}! Introduce what you're currently working on.",
            parse_mode="Markdown",
        )


async def monitor_messages(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.effective_chat or not update.message:
        return
    chat_id = update.effective_chat.id
    if chat_id not in GROUPS:
        return

    # Record latest group activity timestamp
    state = get_state()
    state["last_msg_ts"][str(chat_id)] = datetime.now(timezone.utc).timestamp()
    save_json(STATE_FILE, state)

    # Filter suspicious links from non-admins
    text = update.message.text or update.message.caption or ""
    if text and BLOCKED_URL_PATTERN.search(text):
        if not await is_group_admin(update, context):
            try:
                await update.message.delete()
                await context.bot.send_message(
                    chat_id=chat_id,
                    text=f"⚠️ Removed an unverified link from {update.effective_user.first_name}. Ask an admin before sharing external invites or IP links.",
                )
            except Exception:
                pass


def main() -> None:
    token = os.environ.get("BOT_TOKEN")
    if not token:
        raise RuntimeError("Set BOT_TOKEN environment variable first.")

    app = Application.builder().token(token).build()

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("hint", cmd_hint))
    app.add_handler(CommandHandler("reveal", cmd_reveal))
    app.add_handler(CommandHandler("postnow", cmd_postnow))
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, welcome_member))
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND, monitor_messages))

    # Schedule daily posts in East Africa Time (Addis Ababa)
    for chat_id, cfg in GROUPS.items():
        app.job_queue.run_daily(
            scheduled_post,
            time=time(hour=cfg["hour"], minute=cfg["minute"], tzinfo=EAT),
            data={"chat_id": chat_id},
            name=f"daily_{chat_id}",
        )

    # Check every 6 hours if any group has been silent for 18+ hours
    app.job_queue.run_repeating(inactivity_check, interval=6 * 3600, first=3600)

    print("Bot is running...")
    app.run_polling()


if __name__ == "__main__":
    main()
