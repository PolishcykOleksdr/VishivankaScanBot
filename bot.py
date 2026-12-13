"""Telegram bot for the "Код Зерна" prototype."""

from __future__ import annotations

import json
import io
import hmac
import logging
import os
import random
import struct
import time
import urllib.error
import urllib.request
import zlib
from urllib.parse import quote

from flask import Flask, jsonify, request
from PIL import Image, UnidentifiedImageError


API_ROOT = "https://api.telegram.org/bot{}"
ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
WEBHOOK_PATH = "/telegram-webhook"
logger = logging.getLogger(__name__)
HELP_TEXT = (
    "Привіт! Надішли фото качана, і я створю орнамент."
)
HOW_IT_WORKS_TEXT = (
    "Візерунок будується в симетричній сітці, натхненній рядами зерен качана.\n"
    "Квадрати візерунка перемішують жовтий і коричневий кольори на теплому тлі.\n\n"
    "Після орнаменту я покажу коротке передбачення для настрою."
)
BUTTON_NEW_PHOTO = "📷 Нове фото"
BUTTON_HELP = "ℹ️ Як це працює"
MAIN_KEYBOARD = {
    "keyboard": [
        [{"text": BUTTON_NEW_PHOTO}],
        [{"text": BUTTON_HELP}],
    ],
    "resize_keyboard": True,
    "is_persistent": True,
}
MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_IMAGE_PIXELS = 30_000_000
SUPPORTED_IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}
FORTUNES = (
    "Незабаром на тебе чекає приємна зустріч.",
    "Скоро помітиш гарну нагоду для чогось нового.",
    "Цього тижня знайдеться привід для усмішки.",
    "Добра новина може прийти звідти, звідки не чекаєш.",
    "Твоя цікавість приведе до цікавої ідеї.",
    "Попереду день, який запам’ятається чимось хорошим.",
)
MAIZE_SQUARE_YELLOW = (244, 188, 43)
MAIZE_SQUARE_BROWN = (83, 50, 31)
MAIZE_PALETTES = (
    {
        "background": (255, 248, 202),
        "green": (255, 233, 145),
        "red": (255, 218, 87),
        "gold": (244, 188, 43),
        "blue": (213, 151, 20),
    },
    {
        "background": (235, 211, 177),
        "green": (204, 165, 120),
        "red": (171, 122, 79),
        "gold": (128, 81, 47),
        "blue": (83, 50, 31),
    },
)


def load_env_file() -> None:
    """Load KEY=VALUE entries from the project .env without overwriting shell vars."""
    try:
        with open(ENV_FILE, encoding="utf-8") as env_file:
            for raw_line in env_file:
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key, value = key.strip(), value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                if key:
                    os.environ.setdefault(key, value)
    except FileNotFoundError:
        pass


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    body = kind + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)


class PhotoInputError(Exception):
    """A photo could not be used by the prototype."""


class PhotoTooLargeError(PhotoInputError):
    pass


class UnsupportedImageError(PhotoInputError):
    pass


def download_photo(token: str, message: dict) -> bytes:
    photo_sizes = message.get("photo") or []
    document = message.get("document")
    if photo_sizes:
        file_info = photo_sizes[-1]
    elif document:
        filename = (document.get("file_name") or "").lower()
        mime_type = (document.get("mime_type") or "").lower()
        if not mime_type.startswith("image/") and not filename.endswith((".jpg", ".jpeg", ".png", ".webp")):
            raise UnsupportedImageError
        file_info = document
    else:
        raise UnsupportedImageError

    if file_info.get("file_size", 0) > MAX_IMAGE_BYTES:
        raise PhotoTooLargeError
    file_data = api_call(token, "getFile", {"file_id": file_info["file_id"]})
    file_path = file_data.get("file_path")
    if not file_path:
        raise UnsupportedImageError
    file_url = f"https://api.telegram.org/file/bot{token}/{quote(file_path, safe='/')}"
    request = urllib.request.Request(file_url)
    with urllib.request.urlopen(request, timeout=30) as response:
        image_data = response.read(MAX_IMAGE_BYTES + 1)
    if len(image_data) > MAX_IMAGE_BYTES:
        raise PhotoTooLargeError
    return image_data


def validate_photo(image_data: bytes) -> None:
    try:
        with Image.open(io.BytesIO(image_data)) as source:
            if source.format not in SUPPORTED_IMAGE_FORMATS:
                raise UnsupportedImageError
            if source.width * source.height > MAX_IMAGE_PIXELS:
                raise PhotoTooLargeError
            source.verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError, SyntaxError, EOFError) as error:
        raise UnsupportedImageError from error

def make_ornament_png() -> bytes:
    """Draw a random ornament with yellow and brown squares on its warm background."""
    rng = random.SystemRandom()
    palette = rng.choice(MAIZE_PALETTES)
    width = height = 600
    pixels = bytearray(bytes(palette["background"]) * (width * height))

    def rect(x: int, y: int, w: int, h: int, color: tuple[int, int, int]) -> None:
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(width, x + w), min(height, y + h)
        if x0 >= x1 or y0 >= y1:
            return
        row = bytes(color) * (x1 - x0)
        for py in range(y0, y1):
            start = (py * width + x0) * 3
            pixels[start : start + len(row)] = row

    # Woven border and small corner details.
    border_color = palette["green"]
    rect(30, 30, width - 60, 5, border_color)
    rect(30, height - 35, width - 60, 5, border_color)
    rect(30, 30, 5, height - 60, border_color)
    rect(width - 35, 30, 5, height - 60, border_color)
    cell, cols, rows = 18, 21, 21
    left, top = (width - cols * cell) // 2, (height - rows * cell) // 2
    grid: dict[tuple[int, int], str] = {}

    def put(x: int, y: int, color: str) -> None:
        if 0 <= y < rows and 0 <= x < cols:
            grid[(min(x, cols - 1 - x), y)] = color

    # Repeating diamond flowers above and below the central tree.
    flower_radius = rng.choice((2, 3))
    flower_centers = (rng.randint(3, 5), rng.randint(15, 17))
    for cy in flower_centers:
        for dy in range(-flower_radius, flower_radius + 1):
            span = flower_radius - abs(dy)
            for dx in range(-span, span + 1):
                put(cols // 2 + dx, cy + dy, rng.choice(("brown", "yellow", "brown")))
        put(cols // 2, cy, rng.choice(("yellow", "brown", "yellow")))
        for side in (-1, 1):
            for distance in range(1, 4):
                put(cols // 2 + side * (4 + distance), cy, "brown")

    # Pick a new central composition for each photo.
    center = cols // 2
    motif = rng.choice(("tree", "diamond", "cross", "zigzag"))
    if motif == "tree":
        tree_top = rng.randint(6, 8)
        tree_bottom = rng.randint(15, 18)
        for y in range(tree_top, tree_bottom):
            put(center, y, rng.choice(("yellow", "yellow", "yellow")))
            if y >= 12:
                put(center - 1, y, rng.choice(("yellow", "yellow")))
        branch_levels = (tree_top + 2, tree_top + 4, tree_top + 6, tree_top + 8)
        branch_spreads = sorted((2, rng.randint(3, 5), rng.randint(6, 8), rng.randint(8, 9)))
        for branch_y, spread in zip(branch_levels, branch_spreads):
            for offset in range(spread + 1):
                branch_color = rng.choice(("yellow", "yellow", "brown", "brown"))
                put(center - offset, branch_y - offset // 2, branch_color)
                put(center + offset, branch_y - offset // 2, branch_color)
                if offset % 2 == 0:
                    put(center - offset, branch_y - offset // 2 - 1, "yellow")
                    put(center + offset, branch_y - offset // 2 - 1, "yellow")
        for y in range(tree_top, tree_bottom, rng.choice((2, 3))):
            put(center, y, rng.choice(("brown", "yellow", "brown")))
    elif motif == "diamond":
        peak = rng.randint(9, 11)
        radius = rng.randint(5, 7)
        for y in range(peak - radius, peak + radius + 1):
            span = radius - abs(peak - y)
            for offset in range(span + 1):
                color = "brown" if (offset + y) % 3 == 0 else rng.choice(("yellow", "yellow", "brown"))
                put(center - offset, y, color)
                put(center + offset, y, color)
        for y in range(6, 18, 3):
            put(center, y, "yellow")
    elif motif == "cross":
        arm_row = rng.randint(9, 12)
        arm_width = rng.randint(4, 7)
        for y in range(5, 18):
            put(center, y, rng.choice(("yellow", "yellow", "yellow")))
        for offset in range(-arm_width, arm_width + 1):
            put(center + offset, arm_row, "brown" if offset % 2 else "yellow")
            if abs(offset) > 2:
                put(center + offset, arm_row - 1, "yellow")
        for y in (arm_row - 3, arm_row + 3):
            put(center, y, "brown")
    else:
        for y in range(6, 18, 2):
            direction = 1 if (y // 3) % 2 else -1
            for x in range(1, center + 1):
                offset = (x * direction) % 5
                if offset < 3:
                    zigzag_color = rng.choice(("yellow", "brown", "yellow", "brown"))
                    put(center - x, y + offset - 1, zigzag_color)
                    put(center + x, y + offset - 1, zigzag_color)

    # Add a few mirrored seed stitches so no two layouts look quite alike.
    for y in range(5, 18):
        for x in range(1, center - 4):
            if rng.random() < 0.13:
                put(x, y, rng.choice(("yellow", "brown", "yellow", "brown")))

    # A small stitched wave joins the motifs.
    wave_row = rng.randint(5, 7)
    wave_height = rng.choice((1, 2))
    for x in range(cols // 2 + 1):
        y = wave_row + round(wave_height * (1 if x % 4 < 2 else -1))
        put(x, y, "brown")

    for (half_x, y), color_name in grid.items():
        color = MAIZE_SQUARE_YELLOW if color_name == "yellow" else MAIZE_SQUARE_BROWN
        for x in {half_x, cols - 1 - half_x}:
            px, py = left + x * cell, top + y * cell
            rect(px + 2, py + 2, cell - 4, cell - 4, color)

    scanlines = b"".join(b"\x00" + pixels[y * width * 3 : (y + 1) * width * 3] for y in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + _png_chunk(b"IDAT", zlib.compress(scanlines, level=7))
        + _png_chunk(b"IEND", b"")
    )


def api_call(token: str, method: str, data: dict | None = None, photo: bytes | None = None) -> dict:
    url = API_ROOT.format(token) + "/" + method
    if photo is None:
        body = json.dumps(data or {}).encode("utf-8")
        request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    else:
        boundary = "----KodZernaPrototypeBoundary"
        fields = []
        for key, value in (data or {}).items():
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False)
            fields.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode()
            )
        fields.append(
            (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"ornament.png\"\r\n"
                "Content-Type: image/png\r\n\r\n"
            ).encode()
            + photo
            + f"\r\n--{boundary}--\r\n".encode()
        )
        request = urllib.request.Request(
            url,
            data=b"".join(fields),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
    with urllib.request.urlopen(request, timeout=40) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError(result.get("description", "Telegram API request failed"))
    return result["result"]


def handle_update(token: str, update: dict) -> None:
    message = update.get("message") or update.get("edited_message")
    if not message:
        return
    chat_id = message["chat"]["id"]
    text = (message.get("text") or "").strip()

    if text.startswith("/start") or text.startswith("/help"):
        api_call(
            token,
            "sendMessage",
            {"chat_id": chat_id, "text": HELP_TEXT, "reply_markup": MAIN_KEYBOARD},
        )
        return

    if text == BUTTON_HELP:
        api_call(
            token,
            "sendMessage",
            {"chat_id": chat_id, "text": HOW_IT_WORKS_TEXT, "reply_markup": MAIN_KEYBOARD},
        )
        return

    if text == BUTTON_NEW_PHOTO:
        api_call(
            token,
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": "Прикріпи фото качана до повідомлення, і я зроблю орнамент.",
                "reply_markup": MAIN_KEYBOARD,
            },
        )
        return

    if any(message.get(kind) for kind in ("video", "animation", "audio", "voice", "video_note", "sticker")):
        api_call(
            token,
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": "Цей формат не підходить. Надішли фото у форматі JPG, PNG або WEBP.",
                "reply_markup": MAIN_KEYBOARD,
            },
        )
        return

    if message.get("photo") or message.get("document"):
        try:
            image_data = download_photo(token, message)
            validate_photo(image_data)
        except PhotoTooLargeError:
            error_text = "Фото завелике. Надішли зображення розміром до 15 МБ."
        except UnsupportedImageError:
            error_text = "Не вдалося прочитати це зображення. Надішли фото у форматі JPG, PNG або WEBP."
        except (urllib.error.URLError, TimeoutError, RuntimeError):
            error_text = "Не вдалося отримати фото. Спробуй надіслати його ще раз."
        else:
            error_text = None

        if error_text:
            api_call(
                token,
                "sendMessage",
                {"chat_id": chat_id, "text": error_text, "reply_markup": MAIN_KEYBOARD},
            )
            return

        status_message = api_call(
            token,
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": "Генерую генетичний код вашої кукурудзи",
            },
        )
        status_message_id = status_message["message_id"]
        progress_text = "Генерую генетичний код вашої кукурудзи"
        for dots in range(1, 4):
            time.sleep(1)
            try:
                api_call(
                    token,
                    "editMessageText",
                    {
                        "chat_id": chat_id,
                        "message_id": status_message_id,
                        "text": progress_text + "." * dots,
                    },
                )
            except Exception as error:
                # A failed animation edit must not abort generation or trigger Telegram retries.
                logger.warning("Could not update generation status (%s)", type(error).__name__)

        fortune = random.choice(FORTUNES)
        try:
            api_call(
                token,
                "sendPhoto",
                {
                    "chat_id": chat_id,
                    "caption": f"Ось твій новий орнамент.\n\n🔮 Передбачення для настрою: {fortune}",
                },
                photo=make_ornament_png(),
            )
        except Exception as error:
            logger.error("Could not deliver generated ornament (%s)", type(error).__name__)
            try:
                api_call(
                    token,
                    "editMessageText",
                    {
                        "chat_id": chat_id,
                        "message_id": status_message_id,
                        "text": "Не вдалося надіслати орнамент. Спробуй надіслати фото ще раз.",
                    },
                )
            except Exception as status_error:
                logger.warning("Could not update failed generation status (%s)", type(status_error).__name__)
            return
        try:
            api_call(
                token,
                "deleteMessage",
                {"chat_id": chat_id, "message_id": status_message_id},
            )
        except Exception as error:
            # The result was delivered; a cleanup failure should not trigger a duplicate webhook retry.
            logger.warning("Could not remove generation status (%s)", type(error).__name__)
        return

    api_call(
        token,
        "sendMessage",
        {"chat_id": chat_id, "text": "Надішли фото качана або скористайся кнопками нижче.", "reply_markup": MAIN_KEYBOARD},
    )


def main() -> None:
    load_env_file()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit(
            "Не задано TELEGRAM_BOT_TOKEN. Додай токен у файл .env за прикладом у README.md."
        )
    # Telegram does not allow getUpdates while a webhook is configured.
    api_call(token, "deleteWebhook", {"drop_pending_updates": False})
    print("Бот Код Зерна запущений. Зупинка: Ctrl+C")
    offset = None
    while True:
        try:
            params = {"timeout": 30}
            if offset is not None:
                params["offset"] = offset
            updates = api_call(token, "getUpdates", params)
            for update in updates:
                offset = update["update_id"] + 1
                try:
                    handle_update(token, update)
                except (urllib.error.URLError, TimeoutError, RuntimeError) as error:
                    print(f"Не вдалося обробити повідомлення: {error}")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            print(f"Зв’язок із Telegram перервався: {error}. Повторюю за 3 секунди…")
            time.sleep(3)


load_env_file()
app = Flask(__name__)


@app.get("/health")
def health_check():
    return jsonify(status="ok")


@app.post(WEBHOOK_PATH)
def telegram_webhook():
    secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
    supplied_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not secret or not hmac.compare_digest(supplied_secret, secret):
        return jsonify(error="unauthorized"), 403

    update = request.get_json(silent=True)
    if not isinstance(update, dict):
        return jsonify(error="invalid update"), 400

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        logger.error("TELEGRAM_BOT_TOKEN is not configured")
        return jsonify(error="bot is not configured"), 500
    try:
        handle_update(token, update)
    except Exception as error:  # Keep Telegram's webhook response safe and retryable.
        logger.error("Webhook update failed (%s)", type(error).__name__)
        return jsonify(error="update failed"), 500
    return jsonify(ok=True)


def configure_render_webhook() -> None:
    """Register Telegram's webhook when this app starts on Render."""
    external_url = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
    if not external_url:
        return

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
    if not token or not secret:
        raise RuntimeError(
            "Set TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET in Render environment variables."
        )
    if not (1 <= len(secret) <= 256) or not all(
        char.isascii() and (char.isalnum() or char in "_-") for char in secret
    ):
        raise RuntimeError("TELEGRAM_WEBHOOK_SECRET must use 1–256 letters, digits, '_' or '-'.")

    try:
        api_call(
            token,
            "setWebhook",
            {
                "url": external_url + WEBHOOK_PATH,
                "secret_token": secret,
                "allowed_updates": ["message"],
            },
        )
    except Exception:
        # Avoid logging urllib's request URL, which contains the bot token.
        raise RuntimeError("Could not register Telegram webhook; check the bot token and network settings.") from None
    logger.info("Telegram webhook registered at %s", external_url + WEBHOOK_PATH)


configure_render_webhook()


if __name__ == "__main__":
    main()
