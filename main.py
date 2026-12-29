import asyncio
import io
import os
import random
import re

import aiohttp
import chess
import discord
from discord.ext import commands
from PIL import Image, ImageDraw, ImageFont, ImageSequence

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
ACTIVE = set()  # (العضو، اللعبة) للألعاب الشغالة
TYPES = {"افتار": "avatar", "أفتار": "avatar", "بنر": "banner"}

intents = discord.Intents.default()
intents.message_content = True  # لازم تفعّله من موقع المطورين أيضاً



# ===== الحفظ في Upstash =====
UPSTASH_URL = os.getenv("UPSTASH_REDIS_REST_URL")
UPSTASH_TOKEN = os.getenv("UPSTASH_REDIS_REST_TOKEN")
STATE = {"note": "", "zoom": "off"}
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
        ACTIVE.discard((self.player_id, "2048"))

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
    lock = (ctx.author.id, "2048")
    if lock in ACTIVE:
        await reply(ctx, f"{ico('no')} عندك لعبة شغالة، كملها أو اضغط إنهاء.")
        return
    ACTIVE.add(lock)
    try:
        view = Game2048(ctx.author.id)
        view.message = await reply(ctx, file=draw_board(view.board, view.score), view=view)
    except Exception:
        ACTIVE.discard(lock)
        raise


@bot.command(name="العاب", aliases=["ألعاب"])
async def games_menu(ctx):
    await reply(ctx, file=discord.File(GAMES_FILE, "games.png"))


# ===== المتاهة المظلمة =====
MAZE_SIZE = 15
STEPS = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}


def carve_maze():
    """متاهة ملتوية: تتجنب الخطوط المستقيمة وتكثر من التفرعات."""
    cells = {(1, 1)}
    active = [((1, 1), None)]
    while active:
        index = -1 if random.random() < 0.7 else random.randrange(len(active))
        (x, y), came = active[index]
        options = [(dx, dy) for dx, dy in STEPS.values()
                   if 0 < x + 2 * dx < MAZE_SIZE and 0 < y + 2 * dy < MAZE_SIZE
                   and (x + 2 * dx, y + 2 * dy) not in cells]
        if not options:
            active.pop(index)
            continue
        turns = [d for d in options if d != came]
        dx, dy = random.choice(turns if turns and random.random() < 0.85 else options)
        cells.update({(x + dx, y + dy), (x + 2 * dx, y + 2 * dy)})
        active.append(((x + 2 * dx, y + 2 * dy), (dx, dy)))
    return cells


def make_maze():
    """يجرب عدة متاهات ويختار أعقدها (أطول طريق للحل)."""
    def difficulty(cells):
        return max(distances(cells, (1, 1)).values())

    return max((carve_maze() for _ in range(40)), key=difficulty)


def distances(cells, start):
    seen, queue = {start: 0}, [start]
    for x, y in queue:
        for dx, dy in STEPS.values():
            nxt = (x + dx, y + dy)
            if nxt in cells and nxt not in seen:
                seen[nxt] = seen[(x, y)] + 1
                queue.append(nxt)
    return seen


class MazeView(discord.ui.View):
    def __init__(self, player_id):
        super().__init__(timeout=600)
        self.player_id = player_id
        self.message = None
        self.cells = make_maze()
        self.player = (1, 1)
        from_start = distances(self.cells, self.player)
        self.key = max(from_start, key=from_start.get)
        from_key = distances(self.cells, self.key)
        self.door = max(from_key, key=lambda c: min(from_key[c], from_start[c]))  # بعيد عن البداية والمفتاح
        free = [c for c in self.cells if c not in (self.player, self.key, self.door)]
        self.oil = set(random.sample(free, 4))
        self.fuel = int((from_start[self.key] + from_key[self.door]) * 1.2) + 6
        self.has_key = False
        for button, name, text in (
            (self.up, "up", "فوق"), (self.down, "down", "تحت"),
            (self.left, "left", "يسار"), (self.right, "right", "يمين"), (self.stop_game, "off", "إنهاء"),
        ):
            button.emoji = E.get(name)
            button.label = None if name in E else text

    def draw(self, reveal=False):
        cell = 36
        image = Image.new("RGB", (MAZE_SIZE * cell, MAZE_SIZE * cell + 50), (6, 4, 14))
        draw = ImageDraw.Draw(image)
        px, py = self.player
        radius = 2.2 if self.fuel > 10 else 1.5
        for y in range(MAZE_SIZE):
            for x in range(MAZE_SIZE):
                lit = reveal or (x - px) ** 2 + (y - py) ** 2 <= radius ** 2
                if not lit:  # خارج النور يختفي، حتى لو مريت فيه
                    continue
                color = (70, 48, 92) if (x, y) in self.cells else (150, 70, 220)
                left, top = x * cell, y * cell + 50
                draw.rounded_rectangle((left + 1, top + 1, left + cell - 1, top + cell - 1), 7, fill=color)
                cx, cy = left + cell // 2, top + cell // 2
                if (x, y) == self.door:
                    draw.rounded_rectangle((cx - 12, cy - 15, cx + 12, cy + 17), 9,
                                           fill=(90, 255, 170) if self.has_key else (255, 80, 120))
                elif (x, y) == self.key and not self.has_key:
                    draw.ellipse((cx - 14, cy - 8, cx + 2, cy + 8), outline=(255, 215, 60), width=5)
                    draw.line((cx + 2, cy, cx + 15, cy, cx + 15, cy + 9), fill=(255, 215, 60), width=5)
                elif (x, y) in self.oil:
                    draw.ellipse((cx - 9, cy - 5, cx + 9, cy + 13), fill=(255, 140, 40))
                    draw.polygon([(cx - 8, cy), (cx, cy - 15), (cx + 8, cy)], fill=(255, 190, 60))
        cx, cy = px * cell + cell // 2, py * cell + 50 + cell // 2
        draw.ellipse((cx - 13, cy - 13, cx + 13, cy + 13), fill=(120, 230, 255), outline="white", width=3)
        draw.text((14, 25), f"FIRE {self.fuel}", font=ImageFont.load_default(28), fill=(255, 170, 60), anchor="lm")
        draw.text((MAZE_SIZE * cell - 14, 25), f"KEY {int(self.has_key)}/1",
                  font=ImageFont.load_default(28), fill=(255, 215, 60), anchor="rm")
        output = io.BytesIO()
        image.save(output, "PNG")
        output.seek(0)
        return discord.File(output, "maze.png")

    def step(self, direction):
        """يحرك اللاعب ويرجّع (رسالة، انتهت اللعبة)."""
        dx, dy = STEPS[direction]
        target = (self.player[0] + dx, self.player[1] + dy)
        if target not in self.cells:
            return None
        self.player = target
        self.fuel -= 1
        note = ""
        if target in self.oil:
            self.oil.remove(target)
            self.fuel += 6
            note = "لقيت زيت للشعلة! +6"
        if target == self.key and not self.has_key:
            self.has_key = True
            note = "أخذت المفتاح، دور على الباب."
        if target == self.door:
            if self.has_key:
                return f"{ico('yes')} فزت! طلعت من المتاهة وباقي لك {self.fuel}.", True
            note = "الباب مقفل، تحتاج المفتاح."
        if self.fuel <= 0:
            return f"{ico('no')} انطفت الشعلة وضعت في الظلام.", True
        return note, False

    async def interaction_check(self, interaction):
        if interaction.user.id == self.player_id:
            return True
        await interaction.response.send_message("هذي مو لعبتك، اكتب `..متاهة`", ephemeral=True)
        return False

    def finish(self):
        for item in self.children:
            item.disabled = True
        self.stop()
        ACTIVE.discard((self.player_id, "maze"))

    async def play(self, interaction, direction):
        result = self.step(direction)
        if result is None:  # جدار
            await interaction.response.defer()
            return
        note, over = result
        if over:
            self.finish()
        await interaction.response.edit_message(
            content=note or None, attachments=[self.draw(reveal=over)], view=self)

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
        await interaction.response.edit_message(
            content="انتهت اللعبة.", attachments=[self.draw(reveal=True)], view=self)


@bot.command(name="متاهة", aliases=["متاهه"])
async def maze_game(ctx):
    lock = (ctx.author.id, "maze")
    if lock in ACTIVE:
        await reply(ctx, f"{ico('no')} عندك لعبة شغالة، كملها أو اضغط إنهاء.")
        return
    ACTIVE.add(lock)
    try:
        view = MazeView(ctx.author.id)
        view.message = await reply(ctx, file=view.draw(), view=view)
    except Exception:
        ACTIVE.discard(lock)
        raise


# ===== مصنع الأنابيب =====
PIPE_SIZE = 7
SIDES = "URDL"
SIDE_STEP = {"U": (0, -1), "R": (1, 0), "D": (0, 1), "L": (-1, 0)}


def rotate(pipe, turns=1):
    return frozenset(SIDES[(SIDES.index(c) + turns) % 4] for c in pipe)


def pipe_path(min_length=24):
    """طريق طويل ملتوي من العمود الأيسر إلى الأيمن."""
    while True:
        path = [(0, random.randrange(PIPE_SIZE))]
        while True:
            x, y = path[-1]
            if x == PIPE_SIZE - 1 and len(path) >= min_length:
                return path
            options = [(x + dx, y + dy) for dx, dy in SIDE_STEP.values()
                       if 0 <= x + dx < PIPE_SIZE and 0 <= y + dy < PIPE_SIZE
                       and (x + dx, y + dy) not in path]
            if not options:
                break
            path.append(random.choice(options))


class PipeView(discord.ui.View):
    def __init__(self, player_id):
        super().__init__(timeout=900)
        self.player_id = player_id
        self.message = None
        path = pipe_path()
        self.start_y, self.end_y = path[0][1], path[-1][1]
        full = [(-1, self.start_y)] + path + [(PIPE_SIZE, self.end_y)]

        def side(a, b):
            return next(k for k, (dx, dy) in SIDE_STEP.items() if (a[0] + dx, a[1] + dy) == b)

        solved = {c: frozenset((side(c, full[i]), side(c, full[i + 2]))) for i, c in enumerate(path)}
        self.tiles = {}
        need = 0
        for y in range(PIPE_SIZE):
            for x in range(PIPE_SIZE):
                pipe = solved.get((x, y)) or frozenset(random.choice(("UD", "UR")))
                self.tiles[x, y] = rotate(pipe, random.randrange(4))
                if (x, y) in solved:
                    need += next(t for t in range(4) if rotate(self.tiles[x, y], t) == solved[x, y])
        self.solution = solved
        self.moves = need + 5  # هامش خطأ صغير
        self.cursor = (0, self.start_y)
        for button, name, text in (
            (self.up, "up", "فوق"), (self.down, "down", "تحت"), (self.left, "left", "يسار"),
            (self.right, "right", "يمين"), (self.stop_game, "off", "إنهاء"),
        ):
            button.emoji = E.get(name)
            button.label = None if name in E else text

    def flow(self):
        """يرجّع (المربعات اللي وصلها الماء، هل وصل للنهاية)."""
        wet, cell, came = [], (0, self.start_y), "L"
        while cell in self.tiles and cell not in wet and came in self.tiles[cell]:
            wet.append(cell)
            out = next(iter(self.tiles[cell] - {came}))
            if cell == (PIPE_SIZE - 1, self.end_y) and out == "R":
                return wet, True
            dx, dy = SIDE_STEP[out]
            cell, came = (cell[0] + dx, cell[1] + dy), SIDES[(SIDES.index(out) + 2) % 4]
        return wet, False

    def draw(self, reveal=False):
        size = 76
        width = PIPE_SIZE * size + 60
        image = Image.new("RGB", (width, PIPE_SIZE * size + 90), (10, 8, 26))
        draw = ImageDraw.Draw(image)
        wet, won = self.flow()
        draw.text((30, 34), f"MOVES {self.moves}", font=ImageFont.load_default(32), fill=(120, 230, 255), anchor="lm")
        for (x, y), pipe in self.tiles.items():
            answer = reveal and (x, y) in self.solution
            if answer:  # القطعة بوضعها الصحيح
                pipe = self.solution[x, y]
            left, top = 30 + x * size, 70 + y * size
            cx, cy = left + size // 2, top + size // 2
            draw.rounded_rectangle((left + 2, top + 2, left + size - 2, top + size - 2), 12,
                                   fill=(28, 20, 56), outline=(80, 55, 130), width=2)
            if reveal:
                color = (90, 255, 170) if answer else (75, 62, 100)
            else:
                color = (60, 220, 255) if (x, y) in wet else (160, 135, 200)
            for letter in pipe:
                dx, dy = SIDE_STEP[letter]
                draw.line((cx, cy, cx + dx * size // 2, cy + dy * size // 2), fill=color, width=20)
            draw.ellipse((cx - 12, cy - 12, cx + 12, cy + 12), fill=color)
        for row, left, color in ((self.start_y, 4, (60, 220, 255)),
                                 (self.end_y, width - 28, (60, 220, 255) if won else (255, 80, 120))):
            cy = 70 + row * size + size // 2
            draw.rounded_rectangle((left, cy - 24, left + 24, cy + 24), 7, fill=color)
        if not reveal:
            x, y = self.cursor
            draw.rounded_rectangle((30 + x * size, 70 + y * size, 30 + (x + 1) * size, 70 + (y + 1) * size),
                                   14, outline=(255, 215, 60), width=5)
        output = io.BytesIO()
        image.save(output, "PNG")
        output.seek(0)
        return discord.File(output, "pipes.png")

    async def interaction_check(self, interaction):
        if interaction.user.id == self.player_id:
            return True
        await interaction.response.send_message("هذي مو لعبتك، اكتب `..انابيب`", ephemeral=True)
        return False

    def finish(self):
        for item in self.children:
            item.disabled = True
        self.stop()
        ACTIVE.discard((self.player_id, "pipes"))

    async def update(self, interaction, note=None, reveal=False):
        await interaction.response.edit_message(content=note, attachments=[self.draw(reveal)], view=self)

    async def on_timeout(self):
        self.finish()
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    async def go(self, interaction, direction):
        dx, dy = SIDE_STEP[direction]
        x, y = self.cursor
        self.cursor = ((x + dx) % PIPE_SIZE, (y + dy) % PIPE_SIZE)
        await self.update(interaction)

    @discord.ui.button(style=discord.ButtonStyle.success, label="تدوير", row=0)
    async def turn(self, interaction, button):
        self.tiles[self.cursor] = rotate(self.tiles[self.cursor])
        self.moves -= 1
        note, lost = None, False
        if self.flow()[1]:
            note = f"{ico('yes')} وصل الماء! فزت وباقي لك {self.moves} حركة."
            self.finish()
        elif self.moves <= 0:
            note, lost = f"{ico('no')} خلصت حركاتك. هذا الطريق الصحيح بالأخضر.", True
            self.finish()
        await self.update(interaction, note, lost)

    @discord.ui.button(style=discord.ButtonStyle.primary, label="فوق", row=0)
    async def up(self, interaction, button):
        await self.go(interaction, "U")

    @discord.ui.button(style=discord.ButtonStyle.danger, label="إنهاء", row=0)
    async def stop_game(self, interaction, button):
        self.finish()
        await self.update(interaction, "انتهت اللعبة. هذا الطريق الصحيح بالأخضر.", True)

    @discord.ui.button(label="مساعدة +10", row=2)
    async def help_button(self, interaction, button):
        self.moves += 10
        button.disabled = True  # مرة وحدة في كل لعبة
        await self.update(interaction)

    @discord.ui.button(style=discord.ButtonStyle.primary, label="يسار", row=1)
    async def left(self, interaction, button):
        await self.go(interaction, "L")

    @discord.ui.button(style=discord.ButtonStyle.primary, label="تحت", row=1)
    async def down(self, interaction, button):
        await self.go(interaction, "D")

    @discord.ui.button(style=discord.ButtonStyle.primary, label="يمين", row=1)
    async def right(self, interaction, button):
        await self.go(interaction, "R")


@bot.command(name="انابيب", aliases=["أنابيب"])
async def pipe_game(ctx):
    lock = (ctx.author.id, "pipes")
    if lock in ACTIVE:
        await reply(ctx, f"{ico('no')} عندك لعبة شغالة، كملها أو اضغط إنهاء.")
        return
    ACTIVE.add(lock)
    try:
        view = PipeView(ctx.author.id)
        view.message = await reply(ctx, file=view.draw(), view=view)
    except Exception:
        ACTIVE.discard(lock)
        raise


# ===== دفع الصناديق =====
# مراحل مولّدة ومتأكد إنها قابلة للحل
BOX_LEVELS = [
    [
        '#########',
        '##+.    #',
        '# # #   #',
        '#  #.$ ##',
        '#   ##  #',
        '## $ $ ##',
        '##      #',
        '## ##   #',
        '#########',
    ],
    [
        '#########',
        '##@##   #',
        '#   $ $##',
        '#  .# $ #',
        '# # #   #',
        '# # ##  #',
        '# #.   .#',
        '#   #   #',
        '#########',
    ],
    [
        '#########',
        '#@  .   #',
        '#   .#  #',
        '#   #   #',
        '##  #$###',
        '##. # $ #',
        '## $    #',
        '###.$   #',
        '#########',
    ],
    [
        '#########',
        '#   ##  #',
        '#      ##',
        '#.#.#  ##',
        '#   #$###',
        '#.  #@$ #',
        '###.#$$ #',
        '#       #',
        '#########',
    ],
    [
        '#########',
        '#    ##@#',
        '# $$  #.#',
        '# #. # .#',
        '#  $  # #',
        '###  #. #',
        '#   $   #',
        '## #    #',
        '#########',
    ],
    [
        '#########',
        '####.#  #',
        '#@$ $   #',
        '## $ .  #',
        '## $# # #',
        '#    ####',
        '# #.  # #',
        '#  .#   #',
        '#########',
    ],
    [
        '#########',
        '####+  ##',
        '#  # .  #',
        '#  # $###',
        '#   #  ##',
        '#.$   .##',
        '#  $ $  #',
        '#  # ## #',
        '#########',
    ],
    [
        '#########',
        '#+# . $ #',
        '#.  ### #',
        '#   ### #',
        '## $ #  #',
        '##  #   #',
        '## $$   #',
        '#   # . #',
        '#########',
    ],
    [
        '#########',
        '#       #',
        '# ##$   #',
        '###@ $ ##',
        '# .$##$ #',
        '#      .#',
        '#  ###  #',
        '#..##   #',
        '#########',
    ],
    [
        '#########',
        '# #    ##',
        '#  ##  ##',
        '# $@$   #',
        '#  # #  #',
        '#  # # $#',
        '##$ ##. #',
        '## ..  .#',
        '#########',
    ],
]


class BoxView(discord.ui.View):
    def __init__(self, player_id, level):
        super().__init__(timeout=1800)
        self.player_id = player_id
        self.message = None
        self.load(level)
        for button, name, text in (
            (self.up, "up", "فوق"), (self.down, "down", "تحت"), (self.left, "left", "يسار"),
            (self.right, "right", "يمين"), (self.stop_game, "off", "إنهاء"),
        ):
            button.emoji = E.get(name)
            button.label = None if name in E else text

    def load(self, level):
        self.level, self.moves = level, 0
        self.walls, self.goals, self.boxes = set(), set(), set()
        for y, row in enumerate(BOX_LEVELS[level]):
            for x, char in enumerate(row):
                if char == "#":
                    self.walls.add((x, y))
                if char in ".*+":
                    self.goals.add((x, y))
                if char in "$*":
                    self.boxes.add((x, y))
                if char in "@+":
                    self.player = (x, y)

    def move(self, dx, dy):
        x, y = self.player
        target, beyond = (x + dx, y + dy), (x + 2 * dx, y + 2 * dy)
        if target in self.walls or (target in self.boxes and (beyond in self.walls or beyond in self.boxes)):
            return False
        if target in self.boxes:
            self.boxes.remove(target)
            self.boxes.add(beyond)
        self.player = target
        self.moves += 1
        return True

    def draw(self):
        size = 56
        image = Image.new("RGB", (9 * size + 24, 9 * size + 70), (10, 8, 26))
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(28)
        draw.text((16, 28), f"LEVEL {self.level + 1}/{len(BOX_LEVELS)}", font=font, fill=(230, 170, 255), anchor="lm")
        draw.text((image.width - 16, 28), f"MOVES {self.moves}", font=font, fill=(120, 230, 255), anchor="rm")
        for y in range(9):
            for x in range(9):
                left, top = 12 + x * size, 56 + y * size
                cx, cy = left + size // 2, top + size // 2
                wall = (x, y) in self.walls
                draw.rounded_rectangle((left + 2, top + 2, left + size - 2, top + size - 2), 9,
                                       fill=(92, 44, 150) if wall else (28, 20, 54),
                                       outline=(190, 90, 255) if wall else None, width=2)
                if (x, y) in self.goals:
                    draw.polygon([(cx, cy - 13), (cx + 13, cy), (cx, cy + 13), (cx - 13, cy)],
                                 outline=(90, 255, 170), width=4)
                if (x, y) in self.boxes:
                    color = (90, 255, 170) if (x, y) in self.goals else (255, 170, 60)
                    a, b, c, d = left + 7, top + 7, left + size - 7, top + size - 7
                    draw.rounded_rectangle((a, b, c, d), 7, fill=(40, 26, 40), outline=color, width=5)
                    draw.line((a + 7, b + 7, c - 7, d - 7), fill=color, width=5)
                    draw.line((c - 7, b + 7, a + 7, d - 7), fill=color, width=5)
                if (x, y) == self.player:
                    draw.ellipse((cx - 18, cy - 18, cx + 18, cy + 18), fill=(120, 230, 255))
                    for ex in (-7, 7):
                        draw.ellipse((cx + ex - 3, cy - 7, cx + ex + 3, cy + 1), fill=(10, 8, 26))
        output = io.BytesIO()
        image.save(output, "PNG")
        output.seek(0)
        return discord.File(output, "boxes.png")

    async def interaction_check(self, interaction):
        if interaction.user.id == self.player_id:
            return True
        await interaction.response.send_message("هذي مو لعبتك، اكتب `..صناديق`", ephemeral=True)
        return False

    def finish(self):
        for item in self.children:
            item.disabled = True
        self.stop()
        ACTIVE.discard((self.player_id, "boxes"))

    async def update(self, interaction, note=None):
        await interaction.response.edit_message(content=note, attachments=[self.draw()], view=self)

    async def on_timeout(self):
        self.finish()
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    async def go(self, interaction, dx, dy):
        if not self.move(dx, dy):
            await interaction.response.defer()
            return
        if self.boxes != self.goals:
            await self.update(interaction)
            return
        following = (self.level + 1) % len(BOX_LEVELS)
        note = f"{ico('yes')} حليت المرحلة {self.level + 1} في {self.moves} حركة!"
        if following == 0:
            note += " خلصت كل المراحل."
            self.finish()
            await self.update(interaction, note)
        else:
            self.load(following)
            await self.update(interaction, note)
        try:  # يحفظ المرحلة اللي وصلها
            await db("HSET", "bot:boxes", str(self.player_id), str(following))
        except DB_ERRORS as error:
            print(f"فشل الحفظ: {error!r}")

    @discord.ui.button(label="\u200b", disabled=True, row=0)
    async def gap(self, interaction, button):
        pass

    @discord.ui.button(style=discord.ButtonStyle.primary, label="فوق", row=0)
    async def up(self, interaction, button):
        await self.go(interaction, 0, -1)

    @discord.ui.button(label="إعادة", row=0)
    async def retry(self, interaction, button):
        self.load(self.level)
        await self.update(interaction)

    @discord.ui.button(style=discord.ButtonStyle.primary, label="يسار", row=1)
    async def left(self, interaction, button):
        await self.go(interaction, -1, 0)

    @discord.ui.button(style=discord.ButtonStyle.primary, label="تحت", row=1)
    async def down(self, interaction, button):
        await self.go(interaction, 0, 1)

    @discord.ui.button(style=discord.ButtonStyle.primary, label="يمين", row=1)
    async def right(self, interaction, button):
        await self.go(interaction, 1, 0)

    @discord.ui.button(style=discord.ButtonStyle.danger, label="إنهاء", row=2)
    async def stop_game(self, interaction, button):
        self.finish()
        await self.update(interaction, "انتهت اللعبة، ومرحلتك محفوظة.")


@bot.command(name="صناديق")
async def box_game(ctx):
    lock = (ctx.author.id, "boxes")
    if lock in ACTIVE:
        await reply(ctx, f"{ico('no')} عندك لعبة شغالة، كملها أو اضغط إنهاء.")
        return
    ACTIVE.add(lock)
    try:
        try:
            level = int(await db("HGET", "bot:boxes", str(ctx.author.id)) or 0) % len(BOX_LEVELS)
        except DB_ERRORS:
            level = 0
        view = BoxView(ctx.author.id, level)
        view.message = await reply(ctx, file=view.draw(), view=view)
    except Exception:
        ACTIVE.discard(lock)
        raise


# ===== خلط الألوان =====
LAYERS = 4
# 10 مراحل متأكد إنها قابلة للحل، من 4 ألوان إلى 9
COLOR_LEVELS = [
    ['1131', '2122', '2003', '0303', '', ''],
    ['3124', '0243', '1130', '0240', '2143', '', ''],
    ['4453', '0523', '0543', '1011', '3421', '5022', '', ''],
    ['4613', '0535', '6100', '2506', '4454', '2116', '3223', '', ''],
    ['5406', '4116', '6203', '1505', '2203', '3263', '5144', '', ''],
    ['6043', '5714', '6212', '0523', '1416', '3700', '6377', '4525', '', ''],
    ['5767', '4050', '2306', '4322', '0541', '3751', '1126', '6473', '', ''],
    ['1307', '0884', '5157', '0848', '7626', '2425', '3531', '0124', '6736', '', ''],
    ['8443', '5703', '2276', '8527', '0507', '4663', '8081', '2134', '5161', '', ''],
    ['3577', '2035', '0431', '2564', '1315', '8462', '0287', '6817', '0648', '', ''],
]
LIQUIDS = [(255, 70, 90), (60, 160, 255), (80, 220, 110), (255, 205, 50), (180, 90, 255),
           (255, 135, 40), (70, 230, 230), (255, 120, 200), (170, 175, 190)]


def can_pour(source, target):
    if not source or len(target) >= LAYERS:
        return False
    return not target or target[-1] == source[-1]


def pour(source, target):
    color = source[-1]
    while source and source[-1] == color and len(target) < LAYERS:
        target.append(source.pop())


def sorted_all(tubes):
    return all(not t or (len(t) == LAYERS and len(set(t)) == 1) for t in tubes)


class TubeButton(discord.ui.Button):
    def __init__(self, index):
        super().__init__(label=str(index + 1), row=index // 4)
        self.index = index

    async def callback(self, interaction):
        await self.view.choose(interaction, self.index)


class ColorView(discord.ui.View):
    def __init__(self, player_id, level):
        super().__init__(timeout=1800)
        self.player_id = player_id
        self.message = None
        self.load(level)

    def load(self, level):
        self.level = level
        self.original = [[int(c) for c in tube] for tube in COLOR_LEVELS[level]]
        for item in [i for i in self.children if isinstance(i, TubeButton)]:
            self.remove_item(item)
        for index in range(len(self.original)):
            self.add_item(TubeButton(index))
        self.reset()

    def reset(self):
        self.tubes = [list(t) for t in self.original]
        self.selected, self.moves = None, 0

    def draw(self):
        image = Image.new("RGB", (600, 640), (10, 8, 26))
        draw = ImageDraw.Draw(image)
        draw.text((28, 32), f"MOVES {self.moves}", font=ImageFont.load_default(30), fill=(120, 230, 255), anchor="lm")
        draw.text((572, 32), f"LEVEL {self.level + 1}/{len(COLOR_LEVELS)}", font=ImageFont.load_default(30),
                  fill=(230, 170, 255), anchor="rm")
        upper = (len(self.tubes) + 1) // 2  # عدد الأنابيب في الصف الأول
        for i, tube in enumerate(self.tubes):
            row, col = (0, i) if i < upper else (1, i - upper)
            count = upper if row == 0 else len(self.tubes) - upper
            left = (600 - (count * 96 - 36)) // 2 + col * 96
            top = 100 + row * 270 - (20 if i == self.selected else 0)
            outline = (255, 215, 60) if i == self.selected else (190, 90, 255)
            draw.rounded_rectangle((left, top, left + 60, top + 200), 28, fill=(28, 20, 54))
            for level, color in enumerate(tube):
                bottom = top + 192 - level * 44
                draw.rounded_rectangle((left + 7, bottom - 41, left + 53, bottom),
                                       20 if level == 0 else 5, fill=LIQUIDS[color])
            draw.rounded_rectangle((left, top, left + 60, top + 200), 28, outline=outline, width=4)
            draw.text((left + 30, 328 + row * 270), str(i + 1), font=ImageFont.load_default(28),
                      fill="white", anchor="mm")
        output = io.BytesIO()
        image.save(output, "PNG")
        output.seek(0)
        return discord.File(output, "colors.png")

    async def interaction_check(self, interaction):
        if interaction.user.id == self.player_id:
            return True
        await interaction.response.send_message("هذي مو لعبتك، اكتب `..الوان`", ephemeral=True)
        return False

    def finish(self):
        for item in self.children:
            item.disabled = True
        self.stop()
        ACTIVE.discard((self.player_id, "colors"))

    async def update(self, interaction, note=None):
        await interaction.response.edit_message(content=note, attachments=[self.draw()], view=self)

    async def on_timeout(self):
        self.finish()
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    async def choose(self, interaction, index):
        note = None
        if self.selected is None:
            if not self.tubes[index]:
                await interaction.response.defer()
                return
            self.selected = index
        else:
            source, self.selected = self.selected, None
            if source != index:
                if can_pour(self.tubes[source], self.tubes[index]):
                    pour(self.tubes[source], self.tubes[index])
                    self.moves += 1
                else:
                    note = "ما يصير: لازم نفس اللون وفيه مكان."
        if not sorted_all(self.tubes):
            await self.update(interaction, note)
            return
        following = (self.level + 1) % len(COLOR_LEVELS)
        note = f"{ico('yes')} حليت المرحلة {self.level + 1} في {self.moves} حركة!"
        if following == 0:
            note += " خلصت كل المراحل."
            self.finish()
        else:
            self.load(following)
        await self.update(interaction, note)
        try:  # يحفظ المرحلة اللي وصلها
            await db("HSET", "bot:colors", str(self.player_id), str(following))
        except DB_ERRORS as error:
            print(f"فشل الحفظ: {error!r}")

    @discord.ui.button(label="إعادة", row=3)
    async def retry(self, interaction, button):
        self.reset()
        await self.update(interaction)

    @discord.ui.button(style=discord.ButtonStyle.danger, label="إنهاء", row=3)
    async def stop_game(self, interaction, button):
        self.finish()
        await self.update(interaction, "انتهت اللعبة، ومرحلتك محفوظة.")


@bot.command(name="الوان", aliases=["ألوان"])
async def color_game(ctx):
    lock = (ctx.author.id, "colors")
    if lock in ACTIVE:
        await reply(ctx, f"{ico('no')} عندك لعبة شغالة، كملها أو اضغط إنهاء.")
        return
    ACTIVE.add(lock)
    try:
        try:
            level = int(await db("HGET", "bot:colors", str(ctx.author.id)) or 0) % len(COLOR_LEVELS)
        except DB_ERRORS:
            level = 0
        view = ColorView(ctx.author.id, level)
        view.message = await reply(ctx, file=view.draw(), view=view)
    except Exception:
        ACTIVE.discard(lock)
        raise


# ===== الشطرنج =====
PIECE_VALUES = {chess.PAWN: 100, chess.KNIGHT: 320, chess.BISHOP: 330, chess.ROOK: 500, chess.QUEEN: 900, chess.KING: 0}
PIECE_NAMES = {chess.PAWN: "جندي", chess.KNIGHT: "حصان", chess.BISHOP: "فيل",
               chess.ROOK: "قلعة", chess.QUEEN: "وزير", chess.KING: "ملك"}


def evaluate(board):
    """تقييم من منظور صاحب الدور."""
    score = 0
    for square, piece in board.piece_map().items():
        center = 14 - 4 * (abs(chess.square_file(square) - 3.5) + abs(chess.square_rank(square) - 3.5))
        value = PIECE_VALUES[piece.piece_type] + (0 if piece.piece_type == chess.KING else center)
        score += value if piece.color == board.turn else -value
    return score


def search(board, depth, alpha, beta):
    if board.is_checkmate():
        return -100000 - depth
    if board.is_stalemate() or board.is_insufficient_material():
        return 0
    if depth == 0:
        return evaluate(board)
    for move in sorted(board.legal_moves, key=board.is_capture, reverse=True):
        board.push(move)
        score = -search(board, depth - 1, -beta, -alpha)
        board.pop()
        if score >= beta:
            return beta
        alpha = max(alpha, score)
    return alpha


def bot_move(board):
    board = board.copy()
    best, best_score = None, -10**9
    for move in board.legal_moves:
        board.push(move)
        score = -search(board, 2, -10**9, 10**9) + random.random()
        board.pop()
        if score > best_score:
            best, best_score = move, score
    return best


class PieceSelect(discord.ui.Select):
    def __init__(self, options, placeholder, row, handler):
        super().__init__(options=options, placeholder=placeholder, row=row)
        self.handler = handler

    async def callback(self, interaction):
        await self.handler(interaction, int(self.values[0]))


class ChessView(discord.ui.View):
    def __init__(self, white_id, black_id=None):
        super().__init__(timeout=1800)
        self.players = {chess.WHITE: white_id, chess.BLACK: black_id}  # None = البوت
        self.board = chess.Board()
        self.selected = None
        self.message = None
        self.rebuild()

    def rebuild(self):
        for item in [i for i in self.children if isinstance(i, PieceSelect)]:
            self.remove_item(item)
        moves = list(self.board.legal_moves)
        if not moves:
            return

        def label(square):
            return f"{PIECE_NAMES[self.board.piece_type_at(square)]} {chess.square_name(square)}"

        sources = sorted({m.from_square for m in moves})
        self.add_item(PieceSelect(
            [discord.SelectOption(label=label(s), value=str(s), default=s == self.selected) for s in sources],
            "١. اختر القطعة", 0, self.pick))
        if self.selected is not None:
            targets = sorted({m.to_square for m in moves if m.from_square == self.selected},
                             key=lambda t: self.board.piece_at(t) is None)[:25]
            self.add_item(PieceSelect(
                [discord.SelectOption(label=chess.square_name(t) + (" (أكل)" if self.board.piece_at(t) else ""),
                                      value=str(t)) for t in targets],
                "٢. إلى أين؟", 1, self.go))

    def draw(self):
        size = 68
        image = Image.new("RGB", (size * 8 + 60, size * 8 + 60), (10, 8, 26))
        draw = ImageDraw.Draw(image)
        flip = self.players[chess.BLACK] is not None and self.board.turn == chess.BLACK
        last = self.board.peek() if self.board.move_stack else None
        for row in range(8):
            for col in range(8):
                file, rank = (7 - col, row) if flip else (col, 7 - row)
                square = chess.square(file, rank)
                x, y = 30 + col * size, 30 + row * size
                color = (125, 95, 175) if (file + rank) % 2 == 0 else (200, 185, 230)
                if last and square in (last.from_square, last.to_square):
                    color = (220, 190, 90)
                if square == self.selected:
                    color = (90, 220, 160)
                draw.rectangle((x, y, x + size - 1, y + size - 1), fill=color)
                piece = self.board.piece_at(square)
                if piece:
                    fill, ink = ((250, 250, 255), (20, 14, 40)) if piece.color else ((25, 18, 45), (120, 230, 255))
                    draw.ellipse((x + 8, y + 8, x + size - 8, y + size - 8), fill=fill, outline=ink, width=3)
                    draw.text((x + size // 2, y + size // 2), piece.symbol().upper(),
                              font=ImageFont.load_default(34), fill=ink, anchor="mm")
        for i in range(8):
            file, rank = (7 - i, i) if flip else (i, 7 - i)
            draw.text((30 + i * size + size // 2, 45 + 8 * size), "abcdefgh"[file],
                      font=ImageFont.load_default(20), fill="white", anchor="mm")
            draw.text((15, 30 + i * size + size // 2), str(rank + 1),
                      font=ImageFont.load_default(20), fill="white", anchor="mm")
        output = io.BytesIO()
        image.save(output, "PNG")
        output.seek(0)
        return discord.File(output, "chess.png")

    def status(self):
        def name(color):
            return f"<@{self.players[color]}>" if self.players[color] else "البوت"

        outcome = self.board.outcome()
        if outcome:
            return "انتهت بالتعادل." if outcome.winner is None else f"كش مات! الفائز {name(outcome.winner)}"
        check = " (كش!)" if self.board.is_check() else ""
        return f"الأبيض {name(chess.WHITE)} ضد الأسود {name(chess.BLACK)}\nالدور: {name(self.board.turn)}{check}"

    async def interaction_check(self, interaction):
        if interaction.user.id not in self.players.values():
            await interaction.response.send_message("هذي مو لعبتك.", ephemeral=True)
            return False
        return True

    def finish(self):
        for item in self.children:
            item.disabled = True
        self.stop()
        for user_id in self.players.values():
            ACTIVE.discard((user_id, "chess"))

    async def show(self, interaction, note=None):
        await interaction.edit_original_response(
            content=note or self.status(), attachments=[self.draw()], view=self)

    async def pick(self, interaction, square):
        if interaction.user.id != self.players[self.board.turn]:
            await interaction.response.send_message("مو دورك.", ephemeral=True)
            return
        await interaction.response.defer()
        self.selected = square
        self.rebuild()
        await self.show(interaction)

    async def go(self, interaction, target):
        if interaction.user.id != self.players[self.board.turn] or self.selected is None:
            await interaction.response.send_message("مو دورك.", ephemeral=True)
            return
        await interaction.response.defer()
        move = next((m for m in self.board.legal_moves
                     if m.from_square == self.selected and m.to_square == target
                     and m.promotion in (None, chess.QUEEN)), None)
        if move is None:
            return
        self.board.push(move)
        self.selected = None
        if self.players[self.board.turn] is None and not self.board.is_game_over():
            self.board.push(await asyncio.to_thread(bot_move, self.board))
        self.rebuild()
        if self.board.is_game_over():
            self.finish()
        await self.show(interaction)

    @discord.ui.button(label="استسلام", style=discord.ButtonStyle.danger, row=2)
    async def resign(self, interaction, button):
        await interaction.response.defer()
        self.finish()
        await self.show(interaction, f"استسلم <@{interaction.user.id}>، وانتهت اللعبة.")

    async def on_timeout(self):
        self.finish()
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


async def start_chess(interaction, white_id, black_id):
    for user_id in (white_id, black_id):
        if user_id:
            ACTIVE.add((user_id, "chess"))
    view = ChessView(white_id, black_id)
    await interaction.response.edit_message(content=view.status(), embed=None, attachments=[view.draw()], view=view)
    view.message = interaction.message


class ChessLobby(discord.ui.View):
    def __init__(self, host_id):
        super().__init__(timeout=180)
        self.host_id = host_id
        self.waiting = False
        self.message = None
        self.timer = None

    async def close(self, text):
        """يلغي اللوبي ويطفي الأزرار."""
        self.stop()
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(embed=discord.Embed(title="شطرنج", description=text), view=self)
            except discord.HTTPException:
                pass

    async def expire(self):
        await asyncio.sleep(60)
        if not self.is_finished():
            await self.close("انلغت المباراة، ما دخل أحد خلال دقيقة.")

    async def on_timeout(self):
        await self.close("انتهى وقت الاختيار.")

    async def busy(self, interaction, user_id):
        if (user_id, "chess") in ACTIVE:
            await interaction.response.send_message("عندك مباراة شغالة.", ephemeral=True)
            return True
        return False

    @discord.ui.button(label="دخول فردي", style=discord.ButtonStyle.primary)
    async def solo(self, interaction, button):
        if interaction.user.id != self.host_id:
            await interaction.response.send_message("اكتب `..شطرنج` عشان تلعب.", ephemeral=True)
        else:  # يفتح نافذة اللعبة (Activity)
            try:
                await interaction.response.launch_activity()
            except discord.HTTPException as error:
                print(f"فشل فتح النافذة: {error!r}")

    @discord.ui.button(label="دخول جماعي", style=discord.ButtonStyle.success)
    async def multi(self, interaction, button):
        user_id = interaction.user.id
        if not self.waiting:
            if user_id != self.host_id:
                await interaction.response.send_message("صاحب الأمر يختار أول.", ephemeral=True)
                return
            self.waiting = True
            self.remove_item(self.solo)
            button.label = "انضم للمباراة"
            await interaction.response.edit_message(
                embed=discord.Embed(title="شطرنج", description=f"<@{self.host_id}> ينتظر لاعب واحد (دقيقة)."), view=self)
            self.message = interaction.message
            self.timer = asyncio.create_task(self.expire())
        elif user_id == self.host_id:
            await interaction.response.send_message("انتظر لاعب ثاني.", ephemeral=True)
        elif not await self.busy(interaction, user_id) and not await self.busy(interaction, self.host_id):
            self.stop()
            await start_chess(interaction, self.host_id, user_id)


@bot.command(name="شطرنج")
async def chess_game(ctx):
    embed = discord.Embed(title="شطرنج", description="اختر طريقة اللعب.", color=discord.Color.blurple())
    view = ChessLobby(ctx.author.id)
    view.message = await reply(ctx, embed=embed, view=view)


token = os.getenv("DISCORD_TOKEN")
if not token:
    raise SystemExit("المتغير DISCORD_TOKEN غير موجود")

if not UPSTASH_URL or not UPSTASH_TOKEN:
    raise SystemExit("أضف متغيرات Upstash: UPSTASH_REDIS_REST_URL و UPSTASH_REDIS_REST_TOKEN")

bot.run(token)
