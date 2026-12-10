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

# Strict Indian currency denominations (notes and coins)
VALID_DENOMINATIONS = (1, 2, 5, 10, 20, 50, 100, 200, 500)

# Guardrails against accidental extra zeros or spam inputs
MAX_PIECES = 1000       # Max notes/coins per packet
MAX_PACKETS = 100000    # Max packets per line
MOBILE_MAX_COLS = 31    # Safe character width for Telegram mobile <pre> blocks

# Shown in the "What can this bot do?" box BEFORE a user taps Start (max 512 chars)
BOT_DESCRIPTION = (
    "Calculate total Indian currency from packet counts and denominations.\n\n"
    "Format (one entry per line):\n"
    "<denomination> <pieces_per_packet> <packets>\n\n"
    "Example:\n"
    "10 100 15\n"
    "20 100 10\n"
    "50 100 1\n"
    "100 100 1\n\n"
    "• Valid notes/coins: ₹1, ₹2, ₹5, ₹10, ₹20, ₹50, ₹100, ₹200, ₹500\n"
    "• Use 1 for loose notes (e.g., 20 1 15)\n"
    "• Duplicate denominations merge automatically"
)

# Shown on the bot's profile page / share preview (max 120 chars)
BOT_SHORT_DESCRIPTION = (
    "Indian cash packet & note calculator. Send '<denom> <pieces> <packets>' per line."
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
    """Parse and validate '<denomination> <pieces_per_packet> <packets>'."""
    cleaned = line.strip()
    if not cleaned:
        return None

    parts = cleaned.split()
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise ValueError(f"{cleaned} (expected 3 positive numbers)")

    denom, pieces_per_packet, packets = map(int, parts)
    if denom <= 0 or pieces_per_packet <= 0 or packets <= 0:
        raise ValueError(f"{cleaned} (values must be greater than 0)")

    if denom not in VALID_DENOMINATIONS:
        valid_str = ", ".join(map(str, VALID_DENOMINATIONS))
        raise ValueError(f"{cleaned} (valid denominations: {valid_str})")
    if pieces_per_packet > MAX_PIECES:
        raise ValueError(f"{cleaned} (max {MAX_PIECES:,} pieces per packet)")
    if packets > MAX_PACKETS:
        raise ValueError(f"{cleaned} (max {format_inr(MAX_PACKETS)} packets)")

    return denom, pieces_per_packet, packets


def build_receipt(raw_text: str) -> str | None:
    """Parse lines, merge duplicate denominations, and build a mobile-safe receipt."""
    merged: dict[int, dict] = {}
    invalid_lines: list[str] = []

    for raw_line in raw_text.splitlines():
        try:
            parsed = parse_line(raw_line)
            if parsed is not None:
                denom, pieces, packets = parsed
                notes = pieces * packets
                amount = denom * notes
                if denom not in merged:
                    merged[denom] = {
                        "pieces_set": {pieces},
                        "packets": packets,
                        "notes": notes,
                        "amount": amount,
                    }
                else:
                    merged[denom]["pieces_set"].add(pieces)
                    merged[denom]["packets"] += packets
                    merged[denom]["notes"] += notes
                    merged[denom]["amount"] += amount
        except ValueError as err:
            invalid_lines.append(str(err))

    if not merged and not invalid_lines:
        return None

    response_parts: list[str] = []

    if merged:
        sorted_denoms = sorted(merged.keys(), reverse=True)
        grand_total = sum(data["amount"] for data in merged.values())

        table_rows: list[str] = []
        fits_mobile = True
        for denom in sorted_denoms:
            data = merged[denom]
            if len(data["pieces_set"]) == 1:
                pcs_str = str(next(iter(data["pieces_set"])))
                pkts_str = str(data["packets"])
            else:
                pcs_str = "mix"
                pkts_str = "-"

            amount_str = f"₹{format_inr(data['amount'])}"
            row = f"Rs.{denom:<4} {pcs_str:>4} {pkts_str:>4} {amount_str:>11}"
            if len(row) > MOBILE_MAX_COLS:
                fits_mobile = False
            table_rows.append(row)

        if fits_mobile:
            header = f"{'Denom':<7} {'Pcs':>4} {'Pkts':>4} {'Amount':>11}"
            sep = "-" * 29
            pre_body = "\n".join([header, sep, *table_rows, sep])
        else:
            sep = "-" * 28
            stacked_rows = [sep]
            for denom in sorted_denoms:
                data = merged[denom]
                if len(data["pieces_set"]) == 1:
                    pcs = next(iter(data["pieces_set"]))
                    detail = f"{format_inr(pcs)} × {format_inr(data['packets'])}"
                else:
                    detail = f"{format_inr(data['notes'])} notes"
                stacked_rows.append(f"Rs.{denom} ({detail})")
                stacked_rows.append(f"{'= ₹' + format_inr(data['amount']):>28}")
            stacked_rows.append(sep)
            pre_body = "\n".join(stacked_rows)

        response_parts.append(
            f"<b>🧾 Cash Breakdown</b>\n"
            f"<pre>{html.escape(pre_body)}</pre>\n"
            f"<b>Total: ₹{format_inr(grand_total)}</b>"
        )

    if invalid_lines:
        skipped = "\n".join(f"• {html.escape(line)}" for line in invalid_lines)
        response_parts.append(f"⚠️ <b>Skipped invalid line(s):</b>\n{skipped}")

    return "\n\n".join(response_parts)


async def setup_bot_profile(application: Application) -> None:
    """Automatically configure pre-start description and menu commands."""
    await application.bot.set_my_description(description=BOT_DESCRIPTION)
    await application.bot.set_my_short_description(
        short_description=BOT_SHORT_DESCRIPTION
    )
    await application.bot.set_my_commands(
        [
            BotCommand("start", "Welcome guide & quick example"),
            BotCommand("help", "Input format, rules & limits"),
            BotCommand("sample", "Run a sample calculation"),
        ]
    )


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Triggered automatically when a first-time user taps Start."""
    valid_list = ", ".join(f"₹{d}" for d in VALID_DENOMINATIONS)
    welcome_text = (
        "👋 <b>Welcome to Cash Packet Calculator!</b>\n\n"
        "Send one line per denomination with <b>3 numbers</b>:\n"
        "<code>&lt;denomination&gt; &lt;pieces_per_packet&gt; &lt;packets&gt;</code>\n\n"
        "<b>Example:</b>\n"
        f"<pre>{SAMPLE_INPUT}</pre>\n"
        "<b>How It Works:</b>\n"
        f"• <b>Allowed currency:</b> {valid_list}\n"
        "• <b>Loose notes/coins:</b> Use <code>1</code> as the 2nd number (e.g., <code>20 1 15</code>)\n"
        "• <b>Auto-merge:</b> Repeated denominations across lines are summed together\n"
        f"• <b>Limits:</b> Up to {MAX_PIECES:,} pcs/packet and {format_inr(MAX_PACKETS)} packets/line\n\n"
        "Tap the button below to see a sample receipt, or send your numbers now:"
    )
    keyboard = InlineKeyboardMarkup(
        [[InlineKeyboardButton("▶ Run Sample Calculation", callback_data="run_sample")]]
    )
    await update.message.reply_text(
        welcome_text, parse_mode=ParseMode.HTML, reply_markup=keyboard
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    valid_list = ", ".join(f"₹{d}" for d in VALID_DENOMINATIONS)
    help_text = (
        "<b>Input Format & Rules</b>\n\n"
        "Each line requires 3 space-separated positive integers:\n"
        f"1. <b>Denomination:</b> {valid_list}\n"
        f"2. <b>Pieces per packet:</b> <code>1</code> for loose notes (max {MAX_PIECES:,})\n"
        f"3. <b>Number of packets:</b> max {format_inr(MAX_PACKETS)}\n\n"
        "<i>Duplicate denominations on separate lines are merged automatically.</i>\n\n"
        "<b>Sample Message:</b>\n"
        f"<pre>{SAMPLE_INPUT}</pre>"
    )
    await update.message.reply_text(help_text, parse_mode=ParseMode.HTML)


async def sample_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    receipt = build_receipt(SAMPLE_INPUT)
    await update.message.reply_text(
        f"<b>Sample Input:</b>\n<pre>{SAMPLE_INPUT}</pre>\n\n{receipt}",
        parse_mode=ParseMode.HTML,
    )


async def handle_sample_button(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    receipt = build_receipt(SAMPLE_INPUT)
    await query.message.reply_text(
        f"<b>Sample Input:</b>\n<pre>{SAMPLE_INPUT}</pre>\n\n{receipt}",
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
            "Tap /help for rules or /sample to see a working example.",
            parse_mode=ParseMode.HTML,
        )
        return

    await update.message.reply_text(receipt, parse_mode=ParseMode.HTML)


def get_public_url() -> str:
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
