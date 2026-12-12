"""A dependency-free Telegram demo bot for the "Код Зерна" prototype."""

from __future__ import annotations

import json
import os
import random
import struct
import time
import urllib.error
import urllib.request
import zlib


API_ROOT = "https://api.telegram.org/bot{}"
ENV_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
HELP_TEXT = (
    "Надішли фото качана Вишиванки — я покажу, як із нього може прорости орнамент.\n\n"
    "Для кожного фото я створю окремий випадковий візерунок — фото не аналізується."
)
COLOR_SCHEMES = [
    {"background": (247, 242, 230), "green": (48, 77, 57), "red": (165, 65, 52), "gold": (198, 151, 58), "blue": (66, 105, 119)},
    {"background": (244, 237, 222), "green": (43, 85, 62), "red": (178, 76, 49), "gold": (210, 166, 73), "blue": (75, 102, 128)},
    {"background": (239, 239, 224), "green": (53, 82, 67), "red": (148, 56, 56), "gold": (190, 151, 71), "blue": (81, 119, 119)},
    {"background": (248, 237, 228), "green": (52, 78, 57), "red": (172, 65, 61), "gold": (205, 151, 57), "blue": (92, 102, 139)},
]
THREAD_LIGHT = (255, 255, 255)
THREAD_SHADOW = (34, 35, 28)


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


def make_ornament_png() -> bytes:
    """Draw a random symmetric, stitch-like ornament as PNG using stdlib only."""
    rng = random.SystemRandom()
    palette = rng.choice(COLOR_SCHEMES)
    width, height = 504, 672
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
    cell, cols, rows = 16, 25, 37
    left, top = (width - cols * cell) // 2, (height - rows * cell) // 2
    grid: dict[tuple[int, int], str] = {}

    def put(x: int, y: int, color: str) -> None:
        if 0 <= y < rows and 0 <= x < cols:
            grid[(min(x, cols - 1 - x), y)] = color

    # Repeating diamond flowers above and below the central tree.
    flower_radius = rng.choice((3, 4, 5))
    flower_centers = (rng.randint(5, 8), rng.randint(28, 32))
    for cy in flower_centers:
        for dy in range(-flower_radius, flower_radius + 1):
            span = flower_radius - abs(dy)
            for dx in range(-span, span + 1):
                put(cols // 2 + dx, cy + dy, rng.choice(("red", "gold", "blue")))
        put(cols // 2, cy, rng.choice(("green", "red", "gold")))
        for side in (-1, 1):
            for distance in range(1, 4):
                put(cols // 2 + side * (4 + distance), cy, "blue")

    # Pick a new central composition for each photo.
    center = cols // 2
    motif = rng.choice(("tree", "diamond", "cross", "zigzag"))
    if motif == "tree":
        tree_top = rng.randint(11, 14)
        tree_bottom = rng.randint(25, 28)
        for y in range(tree_top, tree_bottom):
            put(center, y, rng.choice(("green", "green", "gold")))
            if y >= 19:
                put(center - 1, y, rng.choice(("gold", "green")))
        branch_levels = (tree_top + 2, tree_top + 5, tree_top + 8, tree_top + 11)
        branch_spreads = sorted((3, rng.randint(4, 6), rng.randint(7, 9), rng.randint(9, 11)))
        for branch_y, spread in zip(branch_levels, branch_spreads):
            for offset in range(spread + 1):
                branch_color = rng.choice(("green", "green", "red", "blue"))
                put(center - offset, branch_y - offset // 2, branch_color)
                put(center + offset, branch_y - offset // 2, branch_color)
                if offset % 2 == 0:
                    put(center - offset, branch_y - offset // 2 - 1, "gold")
                    put(center + offset, branch_y - offset // 2 - 1, "gold")
        for y in range(tree_top, tree_bottom, rng.choice((3, 4))):
            put(center, y, rng.choice(("red", "gold", "blue")))
    elif motif == "diamond":
        peak = rng.randint(17, 20)
        radius = rng.randint(7, 10)
        for y in range(peak - radius, peak + radius + 1):
            span = radius - abs(peak - y)
            for offset in range(span + 1):
                color = "red" if (offset + y) % 3 == 0 else rng.choice(("green", "gold", "blue"))
                put(center - offset, y, color)
                put(center + offset, y, color)
        for y in range(12, 26, 4):
            put(center, y, "gold")
    elif motif == "cross":
        arm_row = rng.randint(17, 21)
        arm_width = rng.randint(5, 9)
        for y in range(11, 28):
            put(center, y, rng.choice(("green", "gold", "green")))
        for offset in range(-arm_width, arm_width + 1):
            put(center + offset, arm_row, "red" if offset % 2 else "gold")
            if abs(offset) > 2:
                put(center + offset, arm_row - 1, "green")
        for y in (arm_row - 5, arm_row + 5):
            put(center, y, "blue")
    else:
        for y in range(12, 27, 3):
            direction = 1 if (y // 3) % 2 else -1
            for x in range(1, center + 1):
                offset = (x * direction) % 5
                if offset < 3:
                    zigzag_color = rng.choice(("green", "red", "gold", "blue"))
                    put(center - x, y + offset - 1, zigzag_color)
                    put(center + x, y + offset - 1, zigzag_color)

    # Add a few mirrored seed stitches so no two layouts look quite alike.
    for y in range(10, 28):
        for x in range(1, center - 4):
            if rng.random() < 0.13:
                put(x, y, rng.choice(("green", "red", "gold", "blue")))

    # A small stitched wave joins the motifs.
    wave_row = rng.randint(9, 12)
    wave_height = rng.choice((1, 2, 3))
    for x in range(cols // 2 + 1):
        y = wave_row + round(wave_height * (1 if x % 4 < 2 else -1))
        put(x, y, "blue")

    for (half_x, y), color_name in grid.items():
        color = palette[color_name]
        for x in {half_x, cols - 1 - half_x}:
            px, py = left + x * cell, top + y * cell
            rect(px + 2, py + 2, cell - 4, cell - 4, color)
            # Tiny highlights and shadows make each tile read like a stitch.
            rect(px + 3, py + 3, cell - 6, 2, THREAD_LIGHT)
            rect(px + 3, py + cell - 5, cell - 6, 2, THREAD_SHADOW)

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
        api_call(token, "sendMessage", {"chat_id": chat_id, "text": HELP_TEXT})
        return

    if message.get("photo"):
        api_call(token, "sendMessage", {"chat_id": chat_id, "text": "Фото отримано! Створюю візерунок…"})
        api_call(token, "sendChatAction", {"chat_id": chat_id, "action": "upload_photo"})
        time.sleep(2)
        api_call(
            token,
            "sendPhoto",
            {
                "chat_id": chat_id,
                "caption": "Для цього фото створено новий візерунок ✳\n\nЦе демоорнамент у стилі вишивки. Саме фото не аналізується.",
            },
            photo=make_ornament_png(),
        )
        return

    api_call(token, "sendMessage", {"chat_id": chat_id, "text": "Надішли мені фото качана як зображення — і я покажу орнамент ✳"})


def main() -> None:
    load_env_file()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit(
            "Не задано TELEGRAM_BOT_TOKEN. Додай токен у файл .env за прикладом у README.md."
        )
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


if __name__ == "__main__":
    main()
