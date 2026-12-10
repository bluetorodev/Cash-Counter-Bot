import html
import io
import os
from datetime import datetime, timedelta, timezone
from PIL import Image, ImageDraw, ImageFont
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
IST = timezone(timedelta(hours=5, minutes=30))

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


def load_font(
    size: int, bold: bool = False
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a TrueType font with ₹ support on Linux (Render/Koyeb), Windows, or macOS."""
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def fit_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    max_width: int,
    start_size: int,
    bold: bool = True,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Shrink font size if needed so wide text stays within max_width."""
    size = start_size
    while size > 14:
        font = load_font(size, bold=bold)
        bbox = draw.textbbox((0, 0), text, font=font)
        if (bbox[2] - bbox[0]) <= max_width:
            return font
        size -= 2
    return load_font(14, bold=bold)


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


def parse_entries(raw_text: str) -> tuple[list[dict], int, int, list[str]]:
    """Parse lines, merge duplicate denominations, and return structured rows."""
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

    rows_data: list[dict] = []
    for denom in sorted(merged.keys(), reverse=True):
        data = merged[denom]
        if len(data["pieces_set"]) == 1:
            pcs_val = next(iter(data["pieces_set"]))
            pkts_val = data["packets"]
            pcs_short = str(pcs_val)
            pkts_short = str(pkts_val)
            pcs_display = format_inr(pcs_val)
            pkts_display = format_inr(pkts_val)
        else:
            pcs_short = "mix"
            pkts_short = "-"
            pcs_display = "Mixed"
            pkts_display = "-"

        rows_data.append(
            {
                "denom": denom,
                "pcs_short": pcs_short,
                "pkts_short": pkts_short,
                "pcs_display": pcs_display,
                "pkts_display": pkts_display,
                "notes": data["notes"],
                "amount": data["amount"],
            }
        )

    total_notes = sum(item["notes"] for item in rows_data)
    grand_total = sum(item["amount"] for item in rows_data)
    return rows_data, total_notes, grand_total, invalid_lines


def build_text_receipt(
    rows_data: list[dict],
    total_notes: int,
    grand_total: int,
    invalid_lines: list[str],
    prefix_html: str = "",
) -> str:
    """Build the fast mobile-safe HTML text receipt."""
    response_parts: list[str] = []

    if rows_data:
        table_rows: list[str] = []
        fits_mobile = True
        for item in rows_data:
            amount_str = f"₹{format_inr(item['amount'])}"
            row = (
                f"Rs.{item['denom']:<4} "
                f"{item['pcs_short']:>4} "
                f"{item['pkts_short']:>4} "
                f"{amount_str:>11}"
            )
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
            for item in rows_data:
                if item["pcs_short"] != "mix":
                    detail = f"{item['pcs_display']} × {item['pkts_display']}"
                else:
                    detail = f"{format_inr(item['notes'])} notes"
                stacked_rows.append(f"Rs.{item['denom']} ({detail})")
                stacked_rows.append(f"{'= ₹' + format_inr(item['amount']):>28}")
            stacked_rows.append(sep)
            pre_body = "\n".join(stacked_rows)

        response_parts.append(
            f"{prefix_html}"
            f"<b>🧾 Cash Breakdown</b>\n"
            f"<pre>{html.escape(pre_body)}</pre>\n"
            f"<b>Total: ₹{format_inr(grand_total)}</b> "
            f"({format_inr(total_notes)} notes)\n"
            f"<i>Generated via Telegram Bot • build with ❤️ @bluetoro.dev</i>"
        )
    elif prefix_html:
        response_parts.append(prefix_html.strip())

    if invalid_lines:
        skipped = "\n".join(f"• {html.escape(line)}" for line in invalid_lines)
        response_parts.append(f"⚠️ <b>Skipped invalid line(s):</b>\n{skipped}")

    return "\n\n".join(response_parts)


def encode_receipt_callback(rows_data: list[dict]) -> str:
    """
    Encode receipt rows into a stateless callback_data string (<= 64 bytes)
    so the button still works even after a server restart. Falls back to 'img:cache'
    if the payload exceeds 64 bytes.
    """
    chunks = []
    for item in rows_data:
        if item["pcs_short"] == "mix":
            chunks.append(f"{item['denom']}.M.{item['notes']}")
        else:
            chunks.append(
                f"{item['denom']}.{item['pcs_short']}.{item['pkts_short']}"
            )
    payload = "img:" + ";".join(chunks)
    if len(payload.encode("utf-8")) <= 64:
        return payload
    return "img:cache"


def decode_receipt_callback(payload: str) -> tuple[list[dict], int, int]:
    """Decode stateless callback_data back into rows_data, total_notes, grand_total."""
    raw = payload.removeprefix("img:")
    rows_data: list[dict] = []
    for chunk in raw.split(";"):
        parts = chunk.split(".")
        denom = int(parts[0])
        if parts[1] == "M":
            notes = int(parts[2])
            pcs_display = "Mixed"
            pkts_display = "-"
        else:
            pcs = int(parts[1])
            pkts = int(parts[2])
            notes = pcs * pkts
            pcs_display = format_inr(pcs)
            pkts_display = format_inr(pkts)

        rows_data.append(
            {
                "denom": denom,
                "pcs_display": pcs_display,
                "pkts_display": pkts_display,
                "notes": notes,
                "amount": denom * notes,
            }
        )

    total_notes = sum(item["notes"] for item in rows_data)
    grand_total = sum(item["amount"] for item in rows_data)
    return rows_data, total_notes, grand_total


def generate_receipt_image(
    rows_data: list[dict], total_notes: int, grand_total: int
) -> io.BytesIO:
    """Render a dark-themed cash breakdown receipt PNG with non-overlapping columns."""
    width = 960
    outer_pad = 36
    card_pad = 34
    header_h = 135
    meta_h = 48
    table_head_h = 52
    row_h = 62
    row_gap = 12
    summary_h = 128
    footer_h = 56

    num_rows = len(rows_data)
    rows_block_h = num_rows * row_h + max(0, num_rows - 1) * row_gap
    height = (
        outer_pad * 2
        + card_pad
        + header_h
        + 18
        + meta_h
        + table_head_h
        + rows_block_h
        + 36
        + summary_h
        + 24
        + footer_h
    )

    bg_dark = (12, 23, 38)
    card_bg = (19, 34, 56)
    card_border = (42, 65, 98)
    banner_bg = (24, 44, 74)
    row_even_bg = (31, 49, 77)
    row_odd_bg = (22, 38, 63)
    summary_bg = (27, 46, 75)
    gold = (245, 194, 66)
    white = (244, 247, 252)
    muted = (158, 176, 201)
    green = (46, 204, 113)
    heart_red = (239, 68, 68)
    divider = (44, 66, 98)

    img = Image.new("RGB", (width, height), bg_dark)
    draw = ImageDraw.Draw(img)

    f_title = load_font(30, bold=True)
    f_sub = load_font(16, bold=False)
    f_meta = load_font(16, bold=False)
    f_th = load_font(17, bold=True)
    f_row_bold = load_font(20, bold=True)
    f_row = load_font(19, bold=False)
    f_sum_label = load_font(15, bold=True)
    f_footer = load_font(15, bold=False)

    card_x0, card_y0 = outer_pad, outer_pad
    card_x1, card_y1 = width - outer_pad, height - outer_pad
    draw.rounded_rectangle(
        [card_x0, card_y0, card_x1, card_y1],
        radius=24,
        fill=card_bg,
        outline=card_border,
        width=2,
    )

    inner_x0 = card_x0 + card_pad
    inner_x1 = card_x1 - card_pad
    inner_w = inner_x1 - inner_x0
    y = card_y0 + card_pad

    # Header banner
    draw.rounded_rectangle(
        [inner_x0, y, inner_x1, y + header_h],
        radius=16,
        fill=banner_bg,
    )
    draw.text(
        ((inner_x0 + inner_x1) // 2, y + 48),
        "CASH PACKET CALCULATOR",
        font=f_title,
        fill=gold,
        anchor="mm",
    )
    draw.text(
        ((inner_x0 + inner_x1) // 2, y + 92),
        "AUTOMATED CASH BREAKDOWN RECEIPT",
        font=f_sub,
        fill=muted,
        anchor="mm",
    )
    y += header_h + 18

    # Timestamp & status row
    now_str = datetime.now(IST).strftime("%d-%b-%Y  •  %I:%M %p IST")
    draw.text(
        (inner_x0 + 6, y + 10),
        f"Date: {now_str}",
        font=f_meta,
        fill=muted,
        anchor="lm",
    )
    draw.text(
        (inner_x1 - 6, y + 10),
        "● Status: Verified",
        font=f_meta,
        fill=green,
        anchor="rm",
    )
    y += 30
    draw.line([(inner_x0, y), (inner_x1, y)], fill=divider, width=2)
    y += 18

    # Right-aligned numeric columns with ample spacing for multi-crore figures
    col_denom = inner_x0 + 24        # Left-aligned
    col_pcs = inner_x0 + 225         # Right-aligned
    col_pkts = inner_x0 + 375        # Right-aligned
    col_notes = inner_x0 + 565       # Right-aligned
    col_amt = inner_x1 - 24          # Right-aligned

    draw.text((col_denom, y + 14), "Denom", font=f_th, fill=muted, anchor="lm")
    draw.text((col_pcs, y + 14), "Pcs/Pkt", font=f_th, fill=muted, anchor="rm")
    draw.text((col_pkts, y + 14), "Packets", font=f_th, fill=muted, anchor="rm")
    draw.text((col_notes, y + 14), "Total Notes", font=f_th, fill=muted, anchor="rm")
    draw.text((col_amt, y + 14), "Amount", font=f_th, fill=muted, anchor="rm")
    y += table_head_h

    for idx, item in enumerate(rows_data):
        row_bg = row_even_bg if idx % 2 == 0 else row_odd_bg
        draw.rounded_rectangle(
            [inner_x0, y, inner_x1, y + row_h],
            radius=12,
            fill=row_bg,
        )
        cy = y + row_h // 2
        draw.text(
            (col_denom, cy),
            f"Rs. {item['denom']}",
            font=f_row_bold,
            fill=white,
            anchor="lm",
        )
        draw.text(
            (col_pcs, cy), item["pcs_display"], font=f_row, fill=white, anchor="rm"
        )
        draw.text(
            (col_pkts, cy), item["pkts_display"], font=f_row, fill=white, anchor="rm"
        )
        draw.text(
            (col_notes, cy),
            format_inr(item["notes"]),
            font=f_row,
            fill=white,
            anchor="rm",
        )
        draw.text(
            (col_amt, cy),
            f"₹{format_inr(item['amount'])}",
            font=f_row_bold,
            fill=white,
            anchor="rm",
        )
        y += row_h + row_gap

    y += 14
    draw.line([(inner_x0, y), (inner_x1, y)], fill=divider, width=2)
    y += 22

    # Summary card with auto-fitting fonts so Total Notes and Grand Total never overlap
    draw.rounded_rectangle(
        [inner_x0, y, inner_x1, y + summary_h],
        radius=16,
        fill=summary_bg,
        outline=card_border,
        width=1,
    )
    notes_text = f"{format_inr(total_notes)} Notes"
    total_text = f"₹{format_inr(grand_total)}"
    f_sum_notes = fit_font(
        draw, notes_text, int(inner_w * 0.42), start_size=26, bold=True
    )
    f_sum_total = fit_font(
        draw, total_text, int(inner_w * 0.48), start_size=34, bold=True
    )

    draw.text(
        (inner_x0 + 26, y + 36), "TOTAL NOTES", font=f_sum_label, fill=muted, anchor="lm"
    )
    draw.text(
        (inner_x0 + 26, y + 82),
        notes_text,
        font=f_sum_notes,
        fill=white,
        anchor="lm",
    )
    draw.text(
        (inner_x1 - 26, y + 36), "GRAND TOTAL", font=f_sum_label, fill=gold, anchor="rm"
    )
    draw.text(
        (inner_x1 - 26, y + 80),
        total_text,
        font=f_sum_total,
        fill=gold,
        anchor="rm",
    )
    y += summary_h + 24

    # Footer with red heart
    draw.line([(inner_x0, y), (inner_x1, y)], fill=divider, width=1)
    footer_left = (
        "Verified Cash Calculation Slip  •  Generated via Telegram Bot  •  build with "
    )
    footer_heart = "❤️"
    footer_right = " @bluetoro.dev"

    w_left = draw.textlength(footer_left, font=f_footer)
    w_heart = draw.textlength(footer_heart, font=f_footer)
    w_right = draw.textlength(footer_right, font=f_footer)
    footer_x = ((inner_x0 + inner_x1) - (w_left + w_heart + w_right)) / 2
    footer_y = y + 26

    draw.text((footer_x, footer_y), footer_left, font=f_footer, fill=muted, anchor="lm")
    draw.text(
        (footer_x + w_left, footer_y),
        footer_heart,
        font=f_footer,
        fill=heart_red,
        anchor="lm",
    )
    draw.text(
        (footer_x + w_left + w_heart, footer_y),
        footer_right,
        font=f_footer,
        fill=muted,
        anchor="lm",
    )

    buffer = io.BytesIO()
    buffer.name = "cash_receipt.png"
    img.save(buffer, format="PNG", optimize=True)
    buffer.seek(0)
    return buffer


async def send_text_with_image_button(
    target_message,
    context: ContextTypes.DEFAULT_TYPE,
    raw_text: str,
    prefix_html: str = "",
) -> None:
    """Send the fast text receipt first with an inline button to generate the image."""
    rows_data, total_notes, grand_total, invalid_lines = parse_entries(raw_text)

    if not rows_data and not invalid_lines:
        await target_message.reply_text(
            "Invalid format. Send 3 numbers per line:\n"
            "<code>&lt;denomination&gt; &lt;pieces_per_packet&gt; &lt;packets&gt;</code>\n\n"
            "Tap /help for rules or /sample to see a working example.",
            parse_mode=ParseMode.HTML,
        )
        return

    text_body = build_text_receipt(
        rows_data, total_notes, grand_total, invalid_lines, prefix_html=prefix_html
    )

    reply_markup = None
    callback_payload = None
    if rows_data:
        callback_payload = encode_receipt_callback(rows_data)
        reply_markup = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        "🖼️ Generate Receipt Image",
                        callback_data=callback_payload,
                    )
                ]
            ]
        )

    sent_msg = await target_message.reply_text(
        text_body,
        parse_mode=ParseMode.HTML,
        reply_markup=reply_markup,
    )

    if rows_data and callback_payload == "img:cache":
        cache = context.user_data.setdefault("receipt_cache", {})
        cache[sent_msg.message_id] = (rows_data, total_notes, grand_total)


async def handle_generate_image_button(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Generate and send the receipt PNG when the user taps the inline button."""
    query = update.callback_query
    if not query or not query.data or not query.message:
        return

    await query.answer("Generating receipt image...")

    if query.data == "img:cache":
        cache = context.user_data.get("receipt_cache", {})
        cached = cache.get(query.message.message_id)
        if not cached:
            await query.message.reply_text(
                "This receipt expired after a server restart. "
                "Please re-send your numbers to generate a new receipt image."
            )
            return
        rows_data, total_notes, grand_total = cached
    else:
        rows_data, total_notes, grand_total = decode_receipt_callback(query.data)

    image_buf = generate_receipt_image(rows_data, total_notes, grand_total)
    caption = (
        f"<b>🧾 Total: ₹{format_inr(grand_total)}</b> "
        f"({format_inr(total_notes)} notes)\n"
        f"<i>Generated via Telegram Bot • build with ❤️ @bluetoro.dev</i>"
    )

    await query.message.reply_photo(
        photo=image_buf,
        caption=caption,
        parse_mode=ParseMode.HTML,
    )

    await query.edit_message_reply_markup(reply_markup=None)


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
        "Tap the button below to test it right away, or send your numbers now:"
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
    prefix = f"<b>Sample Input:</b>\n<pre>{SAMPLE_INPUT}</pre>\n\n"
    await send_text_with_image_button(
        update.message, context, SAMPLE_INPUT, prefix_html=prefix
    )


async def handle_sample_button(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    query = update.callback_query
    await query.answer()
    prefix = f"<b>Sample Input:</b>\n<pre>{SAMPLE_INPUT}</pre>\n\n"
    await send_text_with_image_button(
        query.message, context, SAMPLE_INPUT, prefix_html=prefix
    )


async def calculate_cash(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not update.message or not update.message.text:
        return
    await send_text_with_image_button(update.message, context, update.message.text)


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
    app.add_handler(
        CallbackQueryHandler(handle_generate_image_button, pattern="^img:")
    )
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
