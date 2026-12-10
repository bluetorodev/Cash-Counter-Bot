import html
import os
from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

SAMPLE_INPUT = "10 100 15\n20 100 10\n50 100 1\n100 100 1"

# Shown in the "What can this bot do?" box BEFORE the user taps Start (max 512 chars)
BOT_DESCRIPTION = (
    "Calculate total cash from packet counts and denominations.\n\n"
    "Send one line per entry:\n"
    "<denomination> <pieces_per_packet> <packets>\n\n"
    "Example:\n"
    "10 100 15\n"
    "20 100 10\n"
    "50 100 1\n"
    "100 100 1"
)

# Shown on the bot's profile page / share preview (max 120 chars)
BOT_SHORT_DESCRIPTION = (
    "Cash packet & denomination calculator. Send '<denom> <pieces> <packets>' per line."
)


def format_inr(amount: int) -> str:
    """Format an integer using Indian comma placement (e.g., 1,50,000)."""
    sign = "-" if amount < 0 else ""
    digits = str(abs(amount))
    if len(digits) <= 3:
        return f"{sign}{digits}"
    last_three = digits[-3:]
    rest = digits[:-3]
    groups = []
    while len(rest) > 2:
        groups.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        groups.append(rest)
    return f"{sign}{','.join(reversed(groups))},{last_three}"


def parse_line(line: str) -> tuple[int, int, int] | None:
    """Parse '<denomination> <pieces_per_packet> <packets>' from a line."""
    cleaned = line.strip()
    if not cleaned:
        return None

    parts = cleaned.split()
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise ValueError(cleaned)

    denom, pieces_per_packet, packets = map(int, parts)
    if denom <= 0 or pieces_per_packet <= 0 or packets <= 0:
        raise ValueError(cleaned)

    return denom, pieces_per_packet, packets


def build_receipt(raw_text: str) -> str | None:
    """Parse multi-line input and return the formatted HTML receipt."""
    entries: list[tuple[int, int, int, int]] = []
    invalid_lines: list[str] = []

    for raw_line in raw_text.splitlines():
        try:
            parsed = parse_line(raw_line)
            if parsed is not None:
                denom, pieces, packets = parsed
                amount = denom * pieces * packets
                entries.append((denom, pieces, packets, amount))
        except ValueError as err:
            invalid_lines.append(str(err))

    if not entries:
        return None

    # Sort highest denomination first
    entries.sort(key=lambda item: item[0], reverse=True)

    rows = [
        f"{'Denom':<7} {'Pcs':>4} {'Pkts':>4} {'Amount':>11}",
        "-" * 29,
    ]

    grand_total = 0
    for denom, pieces, packets, amount in entries:
        grand_total += amount
        amount_str = f"₹{format_inr(amount)}"
        rows.append(
            f"Rs.{denom:<4} {pieces:>4} {packets:>4} {amount_str:>11}"
        )

    rows.append("-" * 29)

    response = (
        f"<b>🧾 Cash Breakdown</b>\n"
        f"<pre>{html.escape(chr(10).join(rows))}</pre>\n"
        f"<b>Total: ₹{format_inr(grand_total)}</b>"
    )

    if invalid_lines:
        skipped = "\n".join(f"• {html.escape(line)}" for line in invalid_lines)
        response += (
            f"\n\n⚠️ <b>Skipped invalid line(s)</b> "
            f"(expected 3 numbers):\n{skipped}"
        )

    return response


async def setup_bot_profile(application: Application) -> None:
    """Automatically configure pre-start description and menu commands."""
    await application.bot.set_my_description(description=BOT_DESCRIPTION)
    await application.bot.set_my_short_description(
        short_description=BOT_SHORT_DESCRIPTION
    )
    await application.bot.set_my_commands(
        [
            BotCommand("start", "Welcome guide & quick example"),
            BotCommand("help", "Input format instructions"),
            BotCommand("sample", "Run a sample calculation"),
        ]
    )


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Triggered automatically when a first-time user taps Start."""
    welcome_text = (
        "👋 <b>Welcome to Cash Packet Calculator!</b>\n\n"
        "Send one line per denomination using <b>3 numbers</b>:\n"
        "<code>&lt;denomination&gt; &lt;pieces_per_packet&gt; &lt;packets&gt;</code>\n\n"
        "<b>Example:</b>\n"
        f"<pre>{SAMPLE_INPUT}</pre>\n"
        "• <code>10 100 15</code> → Rs. 10 × 100 pcs × 15 pkts\n"
        "• <code>20 1 15</code> → 15 loose notes of Rs. 20\n\n"
        "Tap the button below to test it right away, or type your numbers:"
    )
    keyboard = InlineKeyboardMarkup(
        [[InlineKeyboardButton("▶ Run Sample Calculation", callback_data="run_sample")]]
    )
    await update.message.reply_text(
        welcome_text, parse_mode=ParseMode.HTML, reply_markup=keyboard
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    help_text = (
        "<b>Input Format Guide</b>\n\n"
        "Each line requires 3 space-separated positive integers:\n"
        "1. <b>Denomination</b> (e.g., <code>10</code>, <code>20</code>, <code>50</code>, <code>100</code>)\n"
        "2. <b>Pieces per packet</b> (use <code>1</code> for loose notes)\n"
        "3. <b>Number of packets</b>\n\n"
        "<b>Sample Message:</b>\n"
        f"<pre>{SAMPLE_INPUT}</pre>"
    )
    await update.message.reply_text(help_text, parse_mode=ParseMode.HTML)


async def sample_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    receipt = build_receipt(SAMPLE_INPUT)
    await update.message.reply_text(
        f"<b>Sample Input:</b>\n<pre>{SAMPLE_INPUT}</pre>\n{receipt}",
        parse_mode=ParseMode.HTML,
    )


async def handle_sample_button(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    receipt = build_receipt(SAMPLE_INPUT)
    await query.message.reply_text(
        f"<b>Sample Input:</b>\n<pre>{SAMPLE_INPUT}</pre>\n{receipt}",
        parse_mode=ParseMode.HTML,
    )


async def calculate_cash(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return

    receipt = build_receipt(update.message.text)
    if receipt is None:
        await update.message.reply_text(
            "Invalid format. Send 3 numbers per line:\n"
            "<code>&lt;denomination&gt; &lt;pieces_per_packet&gt; &lt;packets&gt;</code>\n\n"
            "Tap /help for instructions or /sample to see a working example.",
            parse_mode=ParseMode.HTML,
        )
        return

    await update.message.reply_text(receipt, parse_mode=ParseMode.HTML)


def get_public_url() -> str:
    """Resolve the public HTTPS base URL across Render, Koyeb, or custom hosts."""
    if os.getenv("PUBLIC_URL"):
        return os.environ["PUBLIC_URL"].rstrip("/")
    if os.getenv("RENDER_EXTERNAL_URL"):
        return os.environ["RENDER_EXTERNAL_URL"].rstrip("/")
    if os.getenv("KOYEB_PUBLIC_DOMAIN"):
        return f"https://{os.environ['KOYEB_PUBLIC_DOMAIN'].rstrip('/')}"
    raise RuntimeError(
        "Set PUBLIC_URL (e.g., https://your-service.onrender.com) before running."
    )


def main() -> None:
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("Set the BOT_TOKEN environment variable before running.")

    port = int(os.getenv("PORT", "8080"))
    public_url = get_public_url()
    secret_token = os.getenv("WEBHOOK_SECRET")
    url_path = "telegram"

    app = Application.builder().token(token).post_init(setup_bot_profile).build()

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("sample", sample_command))
    app.add_handler(CallbackQueryHandler(handle_sample_button, pattern="^run_sample$"))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, calculate_cash))

    print(f"Starting webhook on 0.0.0.0:{port} -> {public_url}/{url_path}")
    app.run_webhook(
        listen="0.0.0.0",
        port=port,
        url_path=url_path,
        webhook_url=f"{public_url}/{url_path}",
        secret_token=secret_token,
    )


if __name__ == "__main__":
    main()
