import asyncio
import io
import json
import math
import os
import random
import re
import time

import aiohttp
import discord
from discord.ext import commands
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageSequence

ADMIN_ROLE_ID = 1584356336353673236
MAX_SIZE = 8 * 1024 * 1024  # 8 ميجا
ALLOWED = ("image/png", "image/jpeg", "image/gif")
ZOOM_CHANNEL_ID = 1584356029981007927
ZOOM_SIZE = 512  # حجم الصورة بعد التكبير
EMOJI_RE = re.compile(r"<(a?):(\w+):(\d+)>")
ADMIN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "admin.png")
MENU_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "menu.png")
E = {}  # الإيموجيات المخصصة
EMOJI_NAMES = ("yes", "no", "trash", "edit", "on", "off", "up", "down", "left", "right")
GAMES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "games.png")
TYPES = {"افتار": "avatar", "أفتار": "avatar", "بنر": "banner"}

intents = discord.Intents.default()
intents.message_content = True  # لازم تفعّله من موقع المطورين أيضاً



# ===== الحفظ في Upstash =====
UPSTASH_URL = os.getenv("UPSTASH_REDIS_REST_URL")
UPSTASH_TOKEN = os.getenv("UPSTASH_REDIS_REST_TOKEN")
STATE = {"note": "", "zoom": "off"}
FARMS = {}
farm_lock = asyncio.Lock()
DB_ERRORS = (aiohttp.ClientError, asyncio.TimeoutError)


async def db(*command):
    timeout = aiohttp.ClientTimeout(total=10)
    headers = {"Authorization": f"Bearer {UPSTASH_TOKEN}"}
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(UPSTASH_URL, json=list(command), headers=headers) as response:
            response.raise_for_status()
            return (await response.json())["result"]


async def load_data():
    # إذا فشل التحميل يوقف البوت، عشان ما يكتب بيانات فاضية فوق المحفوظة
    STATE["note"] = await db("GET", "bot:note") or ""
    STATE["zoom"] = await db("GET", "bot:zoom") or "off"
    saved = await db("GET", "bot:farms")
    if saved:
        FARMS.update(json.loads(saved))
    elif os.path.exists(FARM_FILE):  # نقل المزارع القديمة مرة وحدة
        with open(FARM_FILE, encoding="utf-8") as f:
            FARMS.update(json.load(f))
        await save_farms()
    bot.activity = note_activity(STATE["note"])


def load_note():
    return STATE["note"]


def note_activity(text):
    return discord.CustomActivity(name=text) if text else None


bot = commands.Bot(
    command_prefix="..",
    intents=intents,
    help_command=None,
)


def ico(name):
    return str(E.get(name, ""))


@bot.event
async def setup_hook():
    await load_data()
    # يرفع الإيموجيات على تطبيق البوت مرة وحدة، وبعدها يستخدمها مباشرة
    try:
        existing = {x.name: x for x in await bot.fetch_application_emojis()}
        base = os.path.dirname(os.path.abspath(__file__))
        for name in EMOJI_NAMES:
            full = f"neon_{name}"
            if full not in existing:
                with open(os.path.join(base, "emojis", f"{full}.png"), "rb") as f:
                    existing[full] = await bot.create_application_emoji(name=full, image=f.read())
            E[name] = existing[full]
    except (discord.HTTPException, OSError) as error:
        print(f"تعذر تحميل الإيموجيات: {error}")


async def reply(ctx, text=None, **kwargs):
    # رد صامت: بدون منشن وبدون إشعار
    return await ctx.reply(text, mention_author=False, silent=True, **kwargs)


@bot.event
async def on_ready():
    print(f"البوت شغال: {bot.user}")


@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, (commands.MissingRole, commands.NoPrivateMessage)):
        return  # غير الأدمن: البوت ما يرد
    raise error


@bot.command(name="تغيير")
@commands.has_role(ADMIN_ROLE_ID)
async def change(ctx, kind: str = None):
    field = TYPES.get(kind)
    if field is None or not ctx.message.attachments:
        await reply(
            ctx,
            "الاستخدام (مع إرفاق صورة):\n"
            "`..تغيير افتار`\n"
            "`..تغيير بنر`"
        )
        return

    image = ctx.message.attachments[0]
    if image.content_type not in ALLOWED:
        await reply(ctx, f"{ico('no')} الصيغ المقبولة: PNG أو JPG أو GIF.")
        return
    if image.size > MAX_SIZE:
        await reply(ctx, f"{ico('no')} حجم الصورة أكبر من 8 ميجا.")
        return

    try:
        data = await image.read()
        await bot.user.edit(**{field: data})
    except (discord.HTTPException, ValueError) as e:
        await reply(ctx, f"{ico('no')} فشل التغيير (ممكن غيّرت كثير، انتظر شوي):\n{e}")
        return

    await reply(ctx, f"{ico('yes')} تم تغيير ال{kind}.")


async def set_note(text):
    activity = note_activity(text)
    await bot.change_presence(activity=activity)
    bot.activity = activity  # يبقى بعد إعادة الاتصال
    STATE["note"] = text
    await db("SET", "bot:note", text)


async def get_bio():
    return (await bot.application_info()).description


async def set_bio(text):
    app = await bot.application_info()
    await app.edit(description=text)


class TextModal(discord.ui.Modal):
    def __init__(self, name, current, max_length, save):
        super().__init__(title=f"{name} البوت")
        self.name = name
        self.save = save
        self.field = discord.ui.TextInput(
            label=name,
            style=discord.TextStyle.paragraph,
            default=current[:max_length],
            max_length=max_length,
        )
        self.add_item(self.field)

    async def on_submit(self, interaction):
        await apply(interaction, self.save, self.field.value.strip(), f"{ico('yes')} تم حفظ {self.name}.")


async def apply(interaction, save, value, success):
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        await save(value)
    except (discord.HTTPException, OSError, *DB_ERRORS) as e:
        await interaction.followup.send(f"{ico('no')} صار خطأ:\n{e}", ephemeral=True)
        return
    await interaction.followup.send(success, ephemeral=True)


class EditView(discord.ui.View):
    def __init__(self, name, max_length, load, save):
        super().__init__(timeout=180)
        self.name = name
        self.max_length = max_length
        self.load = load
        self.save = save
        self.edit_button.emoji = E.get("edit")
        self.delete_button.emoji = E.get("trash")

    async def interaction_check(self, interaction):
        if any(r.id == ADMIN_ROLE_ID for r in getattr(interaction.user, "roles", [])):
            return True
        await interaction.response.defer()  # تجاهل بدون رد
        return False

    @discord.ui.button(label="كتابة / تعديل", style=discord.ButtonStyle.primary)
    async def edit_button(self, interaction, button):
        current = await self.load()
        await interaction.response.send_modal(
            TextModal(self.name, current, self.max_length, self.save)
        )

    @discord.ui.button(label="حذف", style=discord.ButtonStyle.danger)
    async def delete_button(self, interaction, button):
        await apply(interaction, self.save, "", f"{ico('trash')} تم حذف {self.name}.")


async def send_panel(ctx, name, max_length, load, save):
    current = await load()
    embed = discord.Embed(
        title=f"{name} البوت",
        description=current or "لا يوجد حالياً.",
        color=discord.Color.blurple(),
    )
    await reply(ctx, embed=embed, view=EditView(name, max_length, load, save))


async def get_note():
    return load_note()


@bot.command(name="نوت")
@commands.has_role(ADMIN_ROLE_ID)
async def note(ctx, target: str = None):
    if target != "بوت":
        await reply(ctx, "الاستخدام: `..نوت بوت`")
        return
    await send_panel(ctx, "النوت", 128, get_note, set_note)


@bot.command(name="بايو")
@commands.has_role(ADMIN_ROLE_ID)
async def bio(ctx, target: str = None):
    if target != "بوت":
        await reply(ctx, "الاستخدام: `..بايو بوت`")
        return
    await send_panel(ctx, "البايو", 400, get_bio, set_bio)


def zoom_enabled():
    return STATE["zoom"] == "on"


def enlarge(data, size):
    """يرجّع (بيانات الصورة، الامتداد). المتحرك يصير GIF والثابت PNG."""
    image = Image.open(io.BytesIO(data))
    scale = size / max(image.size)
    new_size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    output = io.BytesIO()

    if getattr(image, "is_animated", False):
        frames, durations = [], []
        for frame in ImageSequence.Iterator(image):
            frames.append(frame.convert("RGBA").resize(new_size, Image.LANCZOS))
            durations.append(frame.info.get("duration", image.info.get("duration", 100)))
        frames[0].save(
            output, "GIF", save_all=True, append_images=frames[1:],
            duration=durations, loop=0, disposal=2,
        )
        return output.getvalue(), "gif"

    image.convert("RGBA").resize(new_size, Image.LANCZOS).save(output, "PNG")
    return output.getvalue(), "png"


async def send_enlarged(message, asset, name):
    try:
        data = await asset.read()
        limit = message.guild.filesize_limit
        for size in (ZOOM_SIZE, 320, 160):  # يصغّر إذا الملف أكبر من حد الرفع
            result, ext = await asyncio.to_thread(enlarge, data, size)
            if len(result) <= limit:
                break
        else:
            await reply(message, f"{ico('no')} الملف كبير جداً.")
            return
        await reply(message, file=discord.File(io.BytesIO(result), f"{name}.{ext}"))
    except (discord.HTTPException, OSError, ValueError) as e:
        print(f"فشل التكبير: {e}")


@bot.listen("on_message")
async def zoom_listener(message):
    if message.author.bot or message.guild is None:
        return
    if message.channel.id != ZOOM_CHANNEL_ID or not zoom_enabled():
        return

    # إيموجيات السيرفرات (3 كحد أقصى بالرسالة، بدون تكرار)
    for animated, name, emoji_id in list(dict.fromkeys(EMOJI_RE.findall(message.content)))[:3]:
        emoji = discord.PartialEmoji.with_state(
            bot._connection, name=name, id=int(emoji_id), animated=bool(animated)
        )
        await send_enlarged(message, emoji, "emoji")

    for item in message.stickers:
        if item.format == discord.StickerFormatType.lottie:
            await reply(message, f"{ico('no')} هذا النوع من الستيكرات (Lottie) ما أقدر أحوله.")
            continue
        await send_enlarged(message, item, "sticker")


def zoom_embed():
    on = zoom_enabled()
    status = f"{ico('on')} مشغل" if on else f"{ico('off')} متوقف"
    return discord.Embed(
        title="تكبير الإيموجي والستيكر",
        description=f"الحالة: {status}\nالروم: <#{ZOOM_CHANNEL_ID}>",
        color=discord.Color.green() if on else discord.Color.red(),
    )


class ZoomView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)
        self.on_button.emoji = E.get("on")
        self.off_button.emoji = E.get("off")

    async def interaction_check(self, interaction):
        if any(r.id == ADMIN_ROLE_ID for r in getattr(interaction.user, "roles", [])):
            return True
        await interaction.response.defer()  # تجاهل بدون رد
        return False

    async def set_state(self, interaction, state):
        STATE["zoom"] = state
        await interaction.response.edit_message(embed=zoom_embed(), view=self)
        try:
            await db("SET", "bot:zoom", state)
        except DB_ERRORS as error:
            print(f"فشل الحفظ: {error!r}")

    @discord.ui.button(label="تشغيل", style=discord.ButtonStyle.success)
    async def on_button(self, interaction, button):
        await self.set_state(interaction, "on")

    @discord.ui.button(label="إيقاف", style=discord.ButtonStyle.danger)
    async def off_button(self, interaction, button):
        await self.set_state(interaction, "off")


@bot.command(name="تكبير")
@commands.has_role(ADMIN_ROLE_ID)
async def zoom(ctx):
    await reply(ctx, embed=zoom_embed(), view=ZoomView())


@bot.command(name="اوامر", aliases=["أوامر"])
async def commands_menu(ctx, section: str = None):
    if section in ("ادارية", "إدارية", "اداريه", "إداريه"):
        if any(r.id == ADMIN_ROLE_ID for r in getattr(ctx.author, "roles", [])):
            await reply(ctx, file=discord.File(ADMIN_FILE, "admin.png"))
        return
    await reply(ctx, file=discord.File(MENU_FILE, "menu.png"))


TILE_COLORS = [(60,45,110),(80,50,140),(110,55,170),(150,60,200),(190,70,220),(220,70,180),(255,80,130),(255,130,80),(220,180,50),(60,190,140),(40,170,220)]


def slide_left(row):
    values = [v for v in row if v]
    result, gained, i = [], 0, 0
    while i < len(values):
        if i + 1 < len(values) and values[i] == values[i + 1]:
            result.append(values[i] * 2)
            gained += values[i] * 2
            i += 2
        else:
            result.append(values[i])
            i += 1
    return result + [0] * (4 - len(result)), gained


def move(board, direction):
    vertical = direction in ("up", "down")
    reverse = direction in ("right", "down")
    rows = [list(r) for r in (zip(*board) if vertical else board)]
    total = 0
    for i, row in enumerate(rows):
        new, gained = slide_left(row[::-1] if reverse else row)
        rows[i] = new[::-1] if reverse else new
        total += gained
    if vertical:
        rows = [list(r) for r in zip(*rows)]
    return rows, total


def add_tile(board):
    empty = [(r, c) for r in range(4) for c in range(4) if not board[r][c]]
    if empty:
        r, c = random.choice(empty)
        board[r][c] = 4 if random.random() < 0.1 else 2


def can_move(board):
    return any(move(board, d)[0] != board for d in ("up", "down", "left", "right"))


def draw_board(board, score):
    image = Image.new("RGB", (500, 580), (10, 8, 26))
    draw = ImageDraw.Draw(image)
    draw.text((30, 48), "2048", font=ImageFont.load_default(56), fill=(230, 170, 255), anchor="lm")
    draw.text((470, 48), f"SCORE {score}", font=ImageFont.load_default(30), fill=(120, 230, 255), anchor="rm")
    draw.rounded_rectangle((15, 95, 485, 565), 24, fill=(20, 14, 45), outline=(190, 90, 255), width=4)
    for r in range(4):
        for c in range(4):
            x, y = 29 + c * 113, 109 + r * 113
            value = board[r][c]
            color = TILE_COLORS[min(value.bit_length() - 2, len(TILE_COLORS) - 1)] if value else (32, 24, 64)
            draw.rounded_rectangle((x, y, x + 103, y + 103), 16, fill=color)
            if value:
                size = 50 if value < 100 else 40 if value < 1000 else 32
                draw.text((x + 52, y + 52), str(value), font=ImageFont.load_default(size), fill="white", anchor="mm")
    output = io.BytesIO()
    image.quantize(64).save(output, "PNG", optimize=True)  # ملف أصغر = أسرع
    output.seek(0)
    return discord.File(output, "2048.png")


class Game2048(discord.ui.View):
    def __init__(self, player_id):
        super().__init__(timeout=600)
        self.player_id = player_id
        self.board = [[0] * 4 for _ in range(4)]
        self.score = 0
        self.message = None
        add_tile(self.board)
        add_tile(self.board)
        for button, name, text in (
            (self.up, "up", "فوق"), (self.down, "down", "تحت"), (self.left, "left", "يسار"),
            (self.right, "right", "يمين"), (self.stop_game, "off", "إنهاء"),
        ):
            button.emoji = E.get(name)
            button.label = None if name in E else text

    async def interaction_check(self, interaction):
        if interaction.user.id == self.player_id:
            return True
        await interaction.response.send_message("هذي مو لعبتك، اكتب `..2048`", ephemeral=True)
        return False

    async def update(self, interaction, note=""):
        await interaction.response.edit_message(
            content=note or None, attachments=[draw_board(self.board, self.score)], view=self
        )

    async def play(self, interaction, direction):
        board, gained = move(self.board, direction)
        if board == self.board:
            await interaction.response.defer()
            return
        reached = max(map(max, self.board)) < 2048 <= max(map(max, board))
        self.board = board
        self.score += gained
        add_tile(self.board)
        note = f"{ico('yes')} وصلت 2048!" if reached else ""
        if not can_move(self.board):
            note = f"{ico('no')} انتهت اللعبة! نقاطك: {self.score}"
            self.finish()
        await self.update(interaction, note)

    def finish(self):
        for item in self.children:
            item.disabled = True
        self.stop()

    async def on_timeout(self):
        self.finish()
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    @discord.ui.button(label="\u200b", disabled=True, row=0)
    async def gap1(self, interaction, button):
        pass

    @discord.ui.button(style=discord.ButtonStyle.primary, label="فوق", row=0)
    async def up(self, interaction, button):
        await self.play(interaction, "up")

    @discord.ui.button(label="\u200b", disabled=True, row=0)
    async def gap2(self, interaction, button):
        pass

    @discord.ui.button(style=discord.ButtonStyle.primary, label="يسار", row=1)
    async def left(self, interaction, button):
        await self.play(interaction, "left")

    @discord.ui.button(style=discord.ButtonStyle.primary, label="تحت", row=1)
    async def down(self, interaction, button):
        await self.play(interaction, "down")

    @discord.ui.button(style=discord.ButtonStyle.primary, label="يمين", row=1)
    async def right(self, interaction, button):
        await self.play(interaction, "right")

    @discord.ui.button(style=discord.ButtonStyle.danger, label="إنهاء", row=2)
    async def stop_game(self, interaction, button):
        self.finish()
        await self.update(interaction, f"انتهت اللعبة. نقاطك: {self.score}")


@bot.command(name="2048")
async def play_2048(ctx):
    view = Game2048(ctx.author.id)
    view.message = await reply(ctx, file=draw_board(view.board, view.score), view=view)


@bot.command(name="العاب", aliases=["ألعاب"])
async def games_menu(ctx):
    await reply(ctx, file=discord.File(GAMES_FILE, "games.png"))


# ===== لعبة المزرعة =====
FARM_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "farms.json")
CROPS = {  # الاسم، السعر، مدة النمو بالثواني، سعر البيع، اللون
    "wheat": ("قمح", 10, 120, 13, (245, 200, 70)),
    "carrot": ("جزر", 25, 600, 28, (255, 130, 50)),
    "berry": ("فراولة", 60, 1800, 63, (255, 60, 110)),
    "pumpkin": ("يقطين", 150, 7200, 153, (255, 160, 20)),
}


async def save_farms():
    async with farm_lock:
        try:
            await db("SET", "bot:farms", json.dumps(FARMS))
            return True
        except DB_ERRORS as error:
            print(f"فشل حفظ المزارع: {error!r}")
            return False


def get_farm(farms, user_id):
    return farms.setdefault(str(user_id), {"coins": 100, "size": 4, "plots": {}})


def plant(farm, key, now):
    """يزرع كل الأراضي الفاضية اللي يكفي رصيدها، ويرجّع عددها."""
    price, count = CROPS[key][1], 0
    for i in range(farm["size"]):
        if str(i) not in farm["plots"] and farm["coins"] >= price:
            farm["coins"] -= price
            farm["plots"][str(i)] = [key, now + CROPS[key][2]]
            count += 1
    return count


def harvest(farm, now):
    ready = [i for i, (_, end) in farm["plots"].items() if end <= now]
    gained = sum(CROPS[farm["plots"].pop(i)[0]][3] for i in ready)
    farm["coins"] += gained
    return len(ready), gained


def plot_price(farm):
    return 100 * (farm["size"] - 3) ** 2


TIMEZONE_OFFSET = 3  # توقيت اللعبة: UTC+3


FARM_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "farm")


def paste(image, name, x, y, scale=1.0):
    sprite = Image.open(os.path.join(FARM_DIR, f"{name}.png")).convert("RGBA")
    if scale != 1:
        sprite = sprite.resize((int(sprite.width * scale), int(sprite.height * scale)), Image.LANCZOS)
    image.paste(sprite, (int(x), int(y)), sprite)


def draw_farm(farm, hour=None):
    now = time.time()
    if hour is None:
        hour = (now / 3600 + TIMEZONE_OFFSET) % 24
    night = hour < 6 or hour >= 18
    dusk = 5 <= hour < 7 or 16.5 <= hour < 18.5
    background = "bg_dusk" if dusk else "bg_night" if night else "bg_day"
    image = Image.open(os.path.join(FARM_DIR, f"{background}.png")).convert("RGB")
    progress = ((hour - 6) % 12) / 12  # مكان الشمس أو القمر
    x, y = 70 + 660 * progress, 180 - 130 * math.sin(math.pi * progress)
    paste(image, "moon" if night else "sun", x - (50 if night else 65), y - (50 if night else 65))
    paste(image, "house", 8, 120)
    if night:  # الحيوانات نايمة في الحظيرة
        paste(image, "barn", 5, 400)
    else:
        for name, px, py in (("cow", 35, 405), ("sheep", 15, 545), ("chicken", 172, 590)):
            paste(image, name, px, py)
    for i in range(9):
        x, y = 295 + (i % 3) * 165, 215 + (i // 3) * 158
        if i >= farm["size"]:
            paste(image, "locked", x, y)
            continue
        paste(image, "plot", x, y)
        crop = farm["plots"].get(str(i))
        if not crop:
            continue
        key, end = crop
        left = max(0, int(end - now))
        grow = 1 if not left else 0.4 + 0.45 * (1 - left / CROPS[key][2])
        if not left:  # توهج تحت المحصول الجاهز
            glow = Image.new("RGBA", (160, 160))
            ImageDraw.Draw(glow).ellipse((18, 50, 142, 132), fill=(255, 240, 120, 170))
            glow = glow.filter(ImageFilter.GaussianBlur(12))
            image.paste(glow, (x, y), glow)
        paste(image, key, x + 80 - 65 * grow, y + 86 - 78 * grow, grow)
        draw = ImageDraw.Draw(image)
        if not left:
            for sx, sy in ((28, 40), (135, 52), (118, 24)):  # لمعات
                draw.line((x + sx - 8, y + sy, x + sx + 8, y + sy), fill=(255, 255, 190), width=3)
                draw.line((x + sx, y + sy - 8, x + sx, y + sy + 8), fill=(255, 255, 190), width=3)
        else:
            label = f"{left // 3600}:{left % 3600 // 60:02}:{left % 60:02}"
            draw.rounded_rectangle((x + 25, y + 112, x + 125, y + 142), 10, fill=(20, 14, 40))
            draw.text((x + 75, y + 127), label, font=ImageFont.load_default(21), fill="white", anchor="mm")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((14, 14, 170, 62), 16, fill=(20, 14, 40))
    draw.text((92, 38), f"$ {farm['coins']}", font=ImageFont.load_default(30), fill=(255, 215, 80), anchor="mm")
    output = io.BytesIO()
    image.save(output, "PNG")
    output.seek(0)
    return discord.File(output, "farm.png")


class FarmView(discord.ui.View):
    def __init__(self, player_id):
        super().__init__(timeout=600)
        self.player_id = player_id

    async def interaction_check(self, interaction):
        if interaction.user.id == self.player_id:
            return True
        await interaction.response.send_message("هذي مو مزرعتك، اكتب `..مزرعتي`", ephemeral=True)
        return False

    async def act(self, interaction, action):
        farm = get_farm(FARMS, self.player_id)
        note = action(farm)
        await interaction.response.edit_message(content=note, attachments=[draw_farm(farm)], view=self)
        if not await save_farms():
            await interaction.followup.send("تعذر الحفظ الآن، جرب بعد شوي.", ephemeral=True)

    @discord.ui.select(placeholder="ازرع في الأراضي الفاضية", options=[
        discord.SelectOption(label=f"{name} | سعره {cost}$", value=key,
                             description=f"ينضج بعد {secs // 60} دقيقة، ويبيع بـ {sell}$")
        for key, (name, cost, secs, sell, _) in CROPS.items()
    ])
    async def plant_menu(self, interaction, select):
        key = select.values[0]

        def action(farm):
            count = plant(farm, key, time.time())
            return f"زرعت {count} أرض {CROPS[key][0]}." if count else "ما في أرض فاضية أو رصيدك ما يكفي."

        await self.act(interaction, action)

    @discord.ui.button(label="حصاد", style=discord.ButtonStyle.success)
    async def harvest_button(self, interaction, button):
        def action(farm):
            count, gained = harvest(farm, time.time())
            return f"حصدت {count} وربحت {gained}$" if count else "ما في محصول جاهز."

        await self.act(interaction, action)

    @discord.ui.button(label="تحديث", style=discord.ButtonStyle.secondary)
    async def refresh_button(self, interaction, button):
        await self.act(interaction, lambda farm: None)

    @discord.ui.button(label="شراء أرض", style=discord.ButtonStyle.primary)
    async def buy_button(self, interaction, button):
        def action(farm):
            if farm["size"] >= 9:
                return "وصلت أكبر حجم للمزرعة."
            price = plot_price(farm)
            if farm["coins"] < price:
                return f"تحتاج {price}$ لشراء أرض جديدة."
            farm["coins"] -= price
            farm["size"] += 1
            return f"اشتريت أرض جديدة بـ {price}$"

        await self.act(interaction, action)


@bot.command(name="مزرعتي", aliases=["مزرعه", "مزرعة"])
async def my_farm(ctx):
    farm = get_farm(FARMS, ctx.author.id)
    if farm["coins"] < 10 and not farm["plots"]:
        farm["coins"] = 50  # إعانة للمفلس
    await save_farms()
    await reply(ctx, file=draw_farm(farm), view=FarmView(ctx.author.id))


token = os.getenv("DISCORD_TOKEN")
if not token:
    raise SystemExit("المتغير DISCORD_TOKEN غير موجود")

if not UPSTASH_URL or not UPSTASH_TOKEN:
    raise SystemExit("أضف متغيرات Upstash: UPSTASH_REDIS_REST_URL و UPSTASH_REDIS_REST_TOKEN")

bot.run(token)
