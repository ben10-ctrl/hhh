import asyncio
import io
import os
import random
import re
import time

import aiohttp
import discord
from discord.ext import commands
from PIL import features, Image, ImageDraw, ImageFont, ImageSequence

ADMIN_ROLE_IDS = (1584356336353673236, 1551630689626226788)
MAX_SIZE = 8 * 1024 * 1024  # 8 ميجا
ALLOWED = ("image/png", "image/jpeg", "image/gif")
ZOOM_CHANNEL_IDS = (1584356029981007927, 1567227483240013876)
ZOOM_SIZE = 512  # حجم الصورة بعد التكبير
EMOJI_RE = re.compile(r"<(a?):(\w+):(\d+)>")
ADMIN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "admin.png")
MENU_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "menu.png")
E = {}  # الإيموجيات المخصصة
EMOJI_NAMES = ("yes", "no", "trash", "edit", "on", "off", "up", "down", "left", "right",
               "chess", "robot", "duel", "trophy", "draw", "eye", "ball8", "cue", "rack", "c4", "dots")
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
    if isinstance(error, (commands.MissingRole, commands.MissingAnyRole, commands.NoPrivateMessage)):
        return  # غير الأدمن: البوت ما يرد
    raise error


@bot.command(name="تغيير")
@commands.has_any_role(*ADMIN_ROLE_IDS)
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
        if any(r.id in ADMIN_ROLE_IDS for r in getattr(interaction.user, "roles", [])):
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
@commands.has_any_role(*ADMIN_ROLE_IDS)
async def note(ctx, target: str = None):
    if target != "بوت":
        await reply(ctx, "الاستخدام: `..نوت بوت`")
        return
    await send_panel(ctx, "النوت", 128, get_note, set_note)


@bot.command(name="بايو")
@commands.has_any_role(*ADMIN_ROLE_IDS)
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
    if message.channel.id not in ZOOM_CHANNEL_IDS or not zoom_enabled():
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
        description=f"الحالة: {status}\nالرومات: {' '.join(f'<#{c}>' for c in ZOOM_CHANNEL_IDS)}",
        color=discord.Color.green() if on else discord.Color.red(),
    )


class ZoomView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)
        self.on_button.emoji = E.get("on")
        self.off_button.emoji = E.get("off")

    async def interaction_check(self, interaction):
        if any(r.id in ADMIN_ROLE_IDS for r in getattr(interaction.user, "roles", [])):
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
@commands.has_any_role(*ADMIN_ROLE_IDS)
async def zoom(ctx):
    await reply(ctx, embed=zoom_embed(), view=ZoomView())


@bot.command(name="اوامر", aliases=["أوامر"])
async def commands_menu(ctx, section: str = None):
    if section in ("ادارية", "إدارية", "اداريه", "إداريه"):
        if any(r.id in ADMIN_ROLE_IDS for r in getattr(ctx.author, "roles", [])):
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


GAME_PAGES = ("games.png", "games2.png")


class GamesView(discord.ui.View):
    def __init__(self, user_id):
        super().__init__(timeout=300)
        self.user_id = user_id
        self.page = 0
        self.previous.disabled = True

    async def interaction_check(self, interaction):
        if interaction.user.id == self.user_id:
            return True
        await interaction.response.send_message("اكتب `..العاب` عشان تتصفح.", ephemeral=True)
        return False

    async def show(self, interaction, page):
        self.page = page
        self.previous.disabled = page == 0
        self.next.disabled = page == len(GAME_PAGES) - 1
        path = os.path.join(os.path.dirname(GAMES_FILE), GAME_PAGES[page])
        await interaction.response.edit_message(attachments=[discord.File(path, GAME_PAGES[page])], view=self)

    @discord.ui.button(label="السابق", style=discord.ButtonStyle.primary)
    async def previous(self, interaction, button):
        await self.show(interaction, self.page - 1)

    @discord.ui.button(label="التالي", style=discord.ButtonStyle.primary)
    async def next(self, interaction, button):
        await self.show(interaction, self.page + 1)


@bot.command(name="العاب", aliases=["ألعاب"])
async def games_menu(ctx):
    await reply(ctx, file=discord.File(GAMES_FILE, "games.png"), view=GamesView(ctx.author.id))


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


# ===== الشطرنج (اللعب كله داخل نافذة Activity) =====
FIREBASE_URL = "https://chess-bot-6b40a-default-rtdb.firebaseio.com"


async def room_request(method, path, data=None):
    timeout = aiohttp.ClientTimeout(total=1.2)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        url = f"{FIREBASE_URL}/rooms/{path}.json"
        async with session.request(method, url, json=data) as response:
            response.raise_for_status()
            return await response.json()


async def match_running(channel_id):
    room = await room_request("GET", str(channel_id)) or {}
    now = time.time() * 1000
    return not room.get("over") and any(now - p.get("t", 0) < 20000 for p in room.get("players", {}).values())


watch_tasks = set()


async def report_result(message, channel_id, host_id, guest_id, instance_id, game="chess"):
    """يراقب المباراة، ولما تنتهي يكتب النتيجة في الإيمبد."""
    text = "انتهت المباراة بدون نتيجة."
    started = time.monotonic()
    presence = Presence([host_id, guest_id])
    leavers, over = [], None
    for _ in range(1800):  # ساعة كحد أقصى
        await asyncio.sleep(2)
        gone = presence.left(await instance_users(instance_id))
        try:
            room = await room_request("GET", str(channel_id)) or {}
            if gone and not room.get("over"):  # أحد اللاعبين ضغط Leave
                await room_request("PUT", f"{channel_id}/over", "left")
                room["over"] = "left"
                leavers = [player for player in presence.gone() if player in presence.seen]
        except DB_ERRORS:
            continue
        over = room.get("over")
        if over in ("w", "b"):  # صاحب المباراة هو الأبيض
            winner = host_id if over == "w" else guest_id
            text = f"{ico('trophy')} <@{winner}> فاز"
        elif over == "draw":
            text = f"{ico('draw')} انتهت المباراة بالتعادل."
        elif over == "left":
            text = f"{ico('no')} انلغت المباراة، أحد اللاعبين خرج."
        if over:
            break
    try:
        if over == "draw" and game == "chess":
            await record_match(host_id, guest_id, 0.5)
        elif over in ("w", "b") and game == "chess":
            await record_match(host_id, guest_id, 1 if over == "w" else 0)
        elif over == "left" and len(leavers) == 1:  # اللي طلع يخسر
            text = f"{ico('no')} <@{leavers[0]}> خرج بنص المباراة."
            if game == "chess":
                await record_match(host_id, guest_id, 0 if leavers[0] == host_id else 1)
                text += " وانحسبت عليه خسارة."
    except DB_ERRORS as error:
        print(f"فشل حفظ الترتيب: {error!r}")
    view = WatchView()
    view.watch.disabled = True
    view.stop()
    try:
        await message.edit(
            embed=discord.Embed(title=f"نتيجة {GAME_NAMES[game]}", description=f"<@{host_id}> {ico('duel')} <@{guest_id}>\n\n{text}\nالوقت: **{clock(time.monotonic() - started)}**"),
            view=view)
    except discord.HTTPException as error:
        print(f"فشل كتابة النتيجة: {error!r}")


def clock(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes:02}:{seconds:02}"


solo_tasks = {}  # مباراة فردية واحدة متابعة في كل روم


async def instance_users(instance_id):
    """مين داخل النشاط الحين. المصغّر للنافذة يبقى ضمنهم، واللي ضغط Leave يطلع."""
    if not instance_id:
        return None
    route = discord.http.Route("GET", "/applications/{application_id}/activity-instances/{instance_id}",
                               application_id=bot.application_id, instance_id=instance_id)
    try:
        data = await bot.http.request(route)
    except discord.NotFound:
        return set()
    except discord.HTTPException as error:
        print(f"تعذر فحص النشاط: {error!r}")
        return None
    return {int(user) for user in data["users"]}


class Presence:
    """يحدد إن اللاعب خرج: غاب فحصين ورا بعض."""

    def __init__(self, players):
        self.missing = {player: 0 for player in players}
        self.seen = set()
        self.checks = 0

    def left(self, users):
        if users is None:
            return False
        self.checks += 1
        for player in self.missing:
            if player in users:
                self.seen.add(player)
                self.missing[player] = 0
            elif player in self.seen or self.checks > 15:
                self.missing[player] += 1
        return bool(self.gone())

    def gone(self):
        return [player for player, count in self.missing.items() if count >= 2]


GAME_NAMES = {"chess": "الشطرنج", "pool": "البلياردو", "connect4": "أربعة على التوالي", "dots": "النقاط والمربعات"}


async def report_solo(message, channel_id, user_id, instance_id, game="chess"):
    text, ms = "ما وصلت نتيجة.", 0
    presence = Presence([user_id])
    outcome, level = None, 2
    loop = asyncio.get_running_loop()
    started = loop.time()
    while loop.time() - started < 3600:
        await asyncio.sleep(2)
        gone = presence.left(await instance_users(instance_id))
        try:
            data = await room_request("GET", f"{channel_id}/solo")
        except DB_ERRORS:
            continue
        data = data or {}
        ms = data.get("ms", ms)
        result = data.get("result")
        level = data.get("level", level)
        if result:
            outcome = result
            text = {"win": f"{ico('trophy')} فزت على البوت!", "loss": f"{ico('no')} فاز البوت{' بكش مات' if game == 'chess' else ''}.",
                    "draw": f"{ico('draw')} تعادل."}[result]
            break
        if gone:
            outcome = "loss" if data and user_id in presence.seen else None  # الخروج خسارة
            text = f"{ico('no')} خرجت قبل نهاية المباراة."
            break
    if game == "chess" and level in BOT_ELO and ms:
        text += f"\nالخصم: بوت **{BOT_ELO[level]}**"
    if outcome and game == "chess":
        try:
            await record_solo(user_id, outcome, level)
        except DB_ERRORS as error:
            print(f"فشل حفظ الترتيب: {error!r}")
    try:
        await message.edit(
            embed=discord.Embed(title=f"نتيجة {GAME_NAMES[game]}",
                                description=f"<@{user_id}> {ico('duel')} {ico('robot')}\n\n{text}\nالوقت: **{clock(ms / 1000)}**"),
            view=None)
    except discord.HTTPException as error:
        print(f"فشل كتابة النتيجة: {error!r}")


async def open_window(interaction):
    try:
        response = await interaction.response.launch_activity()
        return getattr(response.resource, "id", None)  # رقم النشاط
    except discord.HTTPException as error:
        print(f"فشل فتح النافذة: {error!r}")
        return None


class WatchView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=3600)
        self.watch.emoji = E.get("eye")

    @discord.ui.button(label="مشاهدة المباراة", style=discord.ButtonStyle.secondary)
    async def watch(self, interaction, button):
        await open_window(interaction)


# ===== ترتيب الشطرنج (ELO) =====
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MEDALS = [(255, 205, 70), (200, 215, 235), (225, 145, 90)]


async def load_ratings():
    """يرجّع {العضو: [النقاط، فوز، خسارة، تعادل]}."""
    flat = await db("HGETALL", "bot:elo2") or []
    return {int(user): [int(v) for v in value.split(",")] for user, value in zip(flat[::2], flat[1::2])}


BOT_POINTS = {1: 3, 2: 5, 3: 8, 4: 12, 5: 16, 6: 20}  # نقاط الفوز أو الخسارة حسب البوت
BOT_ELO = {1: 200, 2: 500, 3: 800, 4: 1100, 5: 1400, 6: 1700}


def apply_score(player, change, score):
    """score: ‏1 فوز، 0 خسارة، 0.5 تعادل. النقاط ما تنزل تحت الصفر."""
    player[0] = max(0, player[0] + change)
    player[1 if score == 1 else 2 if score == 0 else 3] += 1


async def save_ratings(ratings):
    fields = [item for user, value in ratings.items() for item in (str(user), ",".join(map(str, value)))]
    await db("HSET", "bot:elo2", *fields)


async def record_match(first, second, score):
    ratings = await load_ratings()
    a, b = ratings.get(first, [0, 0, 0, 0]), ratings.get(second, [0, 0, 0, 0])
    change = round(32 * (score - 1 / (1 + 10 ** ((b[0] - a[0]) / 400))))
    apply_score(a, change, score)
    apply_score(b, -change, 1 - score)
    await save_ratings({first: a, second: b})


async def record_solo(user_id, result, level):
    player = (await load_ratings()).get(user_id, [0, 0, 0, 0])
    score = {"win": 1, "loss": 0, "draw": 0.5}[result]
    points = BOT_POINTS.get(level, 10)
    apply_score(player, points if score == 1 else -points if score == 0 else 0, score)
    await save_ratings({user_id: player})


async def profile(user_id):
    """الاسم وصورة الأفتار."""
    try:
        user = bot.get_user(user_id) or await bot.fetch_user(user_id)
        data = await user.display_avatar.replace(size=128, static_format="png").read()
        return user.display_name, data
    except discord.HTTPException:
        return "لاعب", None


def font(size):
    # يقبل الملف حتى لو اسمه تغير شوي، مثل "Tajawal-Bold (1).ttf"
    for name in sorted(os.listdir(BASE_DIR)):
        lower = name.lower()
        if "tajawal" in lower and "bold" in lower and lower.endswith(".ttf"):
            return ImageFont.truetype(os.path.join(BASE_DIR, name), size)
    raise OSError("ملف الخط Tajawal-Bold.ttf غير موجود جنب main.py")


def paste_avatar(image, data, x, y, radius, ring):
    size = radius * 2
    if data:
        avatar = Image.open(io.BytesIO(data)).convert("RGB").resize((size, size), Image.LANCZOS)
        mask = Image.new("L", (size, size))
        ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
        image.paste(avatar, (x - radius, y - radius), mask)
    ImageDraw.Draw(image).ellipse((x - radius, y - radius, x + radius, y + radius), outline=ring, width=3)


def draw_ranking(players, page):
    """players: قائمة (الاسم، الأفتار، السجل) لهذي الصفحة."""
    image = Image.open(os.path.join(BASE_DIR, "elo_bg.png")).convert("RGB")
    draw = ImageDraw.Draw(image)
    arabic = features.check("raqm")

    def text(x, y, value, size, color="white", anchor="mm"):
        draw.text((x, y), str(value), font=font(size), fill=color, anchor=anchor)

    def record(stats):
        return f"فوز {stats[1]} | خسارة {stats[2]}" if arabic else f"W {stats[1]} | L {stats[2]}"

    podium = players[:3] if page == 0 else []
    for index, (name, avatar, stats) in enumerate(podium):
        x, height = [(450, 195), (200, 165), (700, 150)][index]
        top = 480 - height
        draw.rounded_rectangle((x - 112, top, x + 112, 480), 16, fill=(16, 34, 66), outline=MEDALS[index], width=3)
        paste_avatar(image, avatar, x, top - 50, 42, MEDALS[index])
        text(x, top + 30, name[:14], 26)
        text(x, top + 72, f"{stats[0]} ELO", 34, MEDALS[index])
        text(x, top + 115, record(stats), 19, (180, 190, 215))
    start = 495 if page == 0 else 170
    for n, (name, avatar, stats) in enumerate(players[len(podium):]):
        y = start + n * (69 if page == 0 else 80)
        draw.rounded_rectangle((50, y, 850, y + 61), 16, fill=(12, 26, 50), outline=(40, 70, 120), width=2)
        middle = y + 31
        text(805, middle, page * 10 + len(podium) + n + 1, 30, (130, 190, 255))
        paste_avatar(image, avatar, 735, middle, 25, (130, 190, 255))
        text(690, middle, name[:18], 28, anchor="rm")
        text(140, middle, f"{stats[0]} ELO", 30, (130, 190, 255))
        text(320, middle, record(stats), 20, (170, 180, 205))
    output = io.BytesIO()
    image.save(output, "PNG")
    output.seek(0)
    return discord.File(output, "ranking.png")


class RankingView(discord.ui.View):
    def __init__(self, ranking):
        super().__init__(timeout=600)
        self.ranking = ranking  # [(العضو، السجل)] مرتبة
        self.page = 0
        self.update_buttons()

    def update_buttons(self):
        self.previous.disabled = self.page == 0
        self.next.disabled = (self.page + 1) * 10 >= len(self.ranking)

    async def render(self):
        rows = self.ranking[self.page * 10:(self.page + 1) * 10]
        profiles = await asyncio.gather(*(profile(user) for user, _ in rows))
        players = [(name, avatar, stats) for (name, avatar), (_, stats) in zip(profiles, rows)]
        return await asyncio.to_thread(draw_ranking, players, self.page)

    async def turn(self, interaction, step):
        await interaction.response.defer()
        self.page += step
        self.update_buttons()
        await interaction.edit_original_response(attachments=[await self.render()], view=self)

    @discord.ui.button(label="السابق", style=discord.ButtonStyle.primary)
    async def previous(self, interaction, button):
        await self.turn(interaction, -1)

    @discord.ui.button(label="التالي", style=discord.ButtonStyle.primary)
    async def next(self, interaction, button):
        await self.turn(interaction, 1)


async def show_ranking(interaction):
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        ranking = sorted((await load_ratings()).items(), key=lambda item: item[1][0], reverse=True)
        if not ranking:
            await interaction.followup.send("ما في مباريات مسجلة لين الحين.", ephemeral=True)
            return
        view = RankingView(ranking)
        await interaction.followup.send(file=await view.render(), view=view, ephemeral=True)
    except (OSError, *DB_ERRORS, discord.HTTPException) as error:
        print(f"فشل الترتيب: {error!r}")
        await interaction.followup.send(f"تعذر عرض الترتيب: {error}"[:300], ephemeral=True)


class ChessLobby(discord.ui.View):
    def __init__(self, host_id):
        super().__init__(timeout=180)
        self.host_id = host_id
        self.waiting = False
        self.message = None
        self.timer = None
        self.solo.emoji = E.get("robot")
        self.multi.emoji = E.get("duel")
        self.rank.emoji = E.get("trophy")

    async def close(self, text):
        self.stop()
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(embed=discord.Embed(title="شطرنج", description=f"{ico('no')} {text}"), view=self)
            except discord.HTTPException:
                pass

    async def host_ready(self):
        for _ in range(40):
            try:
                if await room_request("GET", f"{self.channel_id}/players/w"):
                    return True
            except DB_ERRORS:
                pass
            await asyncio.sleep(1)
        return False

    async def expire(self):
        await asyncio.sleep(60)
        if not self.is_finished():
            try:
                await room_request("PUT", f"{self.channel_id}/over", "timeout")
            except DB_ERRORS as error:
                print(f"فشل Firebase: {error!r}")
            await self.close("انلغت المباراة، ما دخل أحد خلال دقيقة.")

    async def on_timeout(self):
        await self.close("انتهى وقت الاختيار.")

    @discord.ui.button(label="الترتيب", style=discord.ButtonStyle.secondary, row=1)
    async def rank(self, interaction, button):
        await show_ranking(interaction)

    @discord.ui.button(label="دخول فردي", style=discord.ButtonStyle.primary)
    async def solo(self, interaction, button):
        if interaction.user.id != self.host_id:
            await interaction.response.send_message("اكتب `..شطرنج` عشان تلعب.", ephemeral=True)
            return
        channel_id = interaction.channel_id
        try:
            if await match_running(channel_id):
                await interaction.response.send_message("في مباراة جماعية شغالة بهذا الروم.", ephemeral=True)
                return
            await room_request("DELETE", str(channel_id))  # يمسح أي مباراة قديمة
        except DB_ERRORS as error:
            print(f"فشل Firebase: {error!r}")
        self.stop()
        instance_id = await open_window(interaction)
        await interaction.message.edit(
            embed=discord.Embed(title="شطرنج", description=f"{ico('robot')} <@{self.host_id}> يلعب ضد البوت..."), view=None)
        if channel_id in solo_tasks:
            solo_tasks[channel_id].cancel()
        solo_tasks[channel_id] = asyncio.create_task(report_solo(interaction.message, channel_id, self.host_id, instance_id))

    @discord.ui.button(label="دخول جماعي", style=discord.ButtonStyle.success)
    async def multi(self, interaction, button):
        user_id = interaction.user.id
        if not self.waiting:
            if user_id != self.host_id:
                await interaction.response.send_message("صاحب الأمر يختار أول.", ephemeral=True)
                return
            self.channel_id = interaction.channel_id
            try:
                if await match_running(self.channel_id):
                    await interaction.response.send_message("في مباراة شغالة بهذا الروم.", ephemeral=True)
                    return
                await room_request("PUT", str(self.channel_id), {"open": {".sv": "timestamp"}})
            except DB_ERRORS as error:
                print(f"فشل Firebase: {error!r}")
                await interaction.response.send_message("تعذر فتح المباراة، جرب مرة ثانية.", ephemeral=True)
                return
            self.waiting = True
            self.message = interaction.message
            self.remove_item(self.solo)
            button.label = "انضم للمباراة"
            button.disabled = True
            await open_window(interaction)  # تنفتح لصاحب المباراة وينتظر داخلها
            await self.message.edit(
                embed=discord.Embed(title="شطرنج", description=f"{ico('chess')} جاري فتح نافذة <@{self.host_id}>..."), view=self)
            if not await self.host_ready():
                await self.close("انلغت المباراة، نافذة صاحبها ما اشتغلت.")
                return
            button.disabled = False
            await self.message.edit(
                embed=discord.Embed(title="شطرنج", description=f"{ico('chess')} <@{self.host_id}> ينتظر لاعب واحد (دقيقة)."), view=self)
            self.timer = asyncio.create_task(self.expire())
        elif user_id == self.host_id:
            await interaction.response.send_message("انتظر لاعب ثاني.", ephemeral=True)
        else:
            self.stop()
            instance_id = await open_window(interaction)
            embed = discord.Embed(title="شطرنج", description=f"<@{self.host_id}> {ico('duel')} <@{user_id}>")
            await interaction.message.edit(embed=embed, view=WatchView())
            task = asyncio.create_task(report_result(
                interaction.message, self.channel_id, self.host_id, user_id, instance_id))
            watch_tasks.add(task)
            task.add_done_callback(watch_tasks.discard)


@bot.command(name="شطرنج")
async def chess_game(ctx):
    embed = discord.Embed(title="شطرنج", description=f"{ico('chess')} اختر طريقة اللعب.", color=discord.Color.blurple())
    view = ChessLobby(ctx.author.id)
    view.message = await reply(ctx, embed=embed, view=view)


# ===== البلياردو =====
class PoolLobby(discord.ui.View):
    APP, TITLE, COMMAND, ICON = "pool", "بلياردو", "بلياردو", "ball8"
    BUTTONS = ("cue", "rack")

    def __init__(self, host_id):
        super().__init__(timeout=180)
        self.host_id = host_id
        self.waiting = False
        self.message = None
        self.channel_id = None
        self.timer = None
        self.solo.emoji = E.get(self.BUTTONS[0])
        self.multi.emoji = E.get(self.BUTTONS[1])

    async def prepare(self, interaction, room):
        """يجهز الغرفة، ويرجّع False إذا ما قدر."""
        self.channel_id = interaction.channel_id
        try:
            if await match_running(self.channel_id):
                await interaction.response.send_message("في مباراة شغالة بهذا الروم.", ephemeral=True)
                return False
            await room_request("PUT", str(self.channel_id), room)
            return True
        except DB_ERRORS as error:
            print(f"فشل Firebase: {error!r}")
            await interaction.response.send_message("تعذر فتح اللعبة، جرب مرة ثانية.", ephemeral=True)
            return False

    def embed(self, text):
        return discord.Embed(title=self.TITLE, description=text, color=discord.Color.green())

    async def close(self, text):
        self.stop()
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(embed=self.embed(f"{ico('no')} {text}"), view=self)
            except discord.HTTPException:
                pass

    async def host_ready(self):
        for _ in range(40):
            try:
                if await room_request("GET", f"{self.channel_id}/players/p1"):
                    return True
            except DB_ERRORS:
                pass
            await asyncio.sleep(1)
        return False

    async def expire(self):
        await asyncio.sleep(60)
        if not self.is_finished():
            try:
                await room_request("PUT", f"{self.channel_id}/over", "timeout")
            except DB_ERRORS as error:
                print(f"فشل Firebase: {error!r}")
            await self.close("انلغت المباراة، ما دخل أحد خلال دقيقة.")

    async def on_timeout(self):
        await self.close("انتهى وقت الاختيار.")

    @discord.ui.button(label="دخول فردي", style=discord.ButtonStyle.primary)
    async def solo(self, interaction, button):
        if interaction.user.id != self.host_id:
            await interaction.response.send_message(f"اكتب `..{self.COMMAND}` عشان تلعب.", ephemeral=True)
            return
        if not await self.prepare(interaction, {"app": self.APP}):
            return
        self.stop()
        instance_id = await open_window(interaction)
        await interaction.message.edit(embed=self.embed(f"{ico('robot')} <@{self.host_id}> يلعب ضد البوت..."), view=None)
        if self.channel_id in solo_tasks:
            solo_tasks[self.channel_id].cancel()
        solo_tasks[self.channel_id] = asyncio.create_task(
            report_solo(interaction.message, self.channel_id, self.host_id, instance_id, self.APP))

    @discord.ui.button(label="دخول جماعي", style=discord.ButtonStyle.success)
    async def multi(self, interaction, button):
        user_id = interaction.user.id
        if not self.waiting:
            if user_id != self.host_id:
                await interaction.response.send_message("صاحب الأمر يختار أول.", ephemeral=True)
                return
            if not await self.prepare(interaction, {"app": self.APP, "open": {".sv": "timestamp"}}):
                return
            self.waiting = True
            self.message = interaction.message
            self.remove_item(self.solo)
            button.label = "انضم للمباراة"
            button.disabled = True
            await open_window(interaction)
            await self.message.edit(embed=self.embed(f"{ico(self.ICON)} جاري فتح نافذة <@{self.host_id}>..."), view=self)
            if not await self.host_ready():
                await self.close("انلغت المباراة، نافذة صاحبها ما اشتغلت.")
                return
            button.disabled = False
            await self.message.edit(embed=self.embed(f"{ico(self.ICON)} <@{self.host_id}> ينتظر لاعب واحد (دقيقة)."), view=self)
            self.timer = asyncio.create_task(self.expire())
        elif user_id == self.host_id:
            await interaction.response.send_message("انتظر لاعب ثاني.", ephemeral=True)
        else:
            self.stop()
            instance_id = await open_window(interaction)
            await interaction.message.edit(embed=self.embed(f"<@{self.host_id}> {ico('duel')} <@{user_id}>"), view=WatchView())
            task = asyncio.create_task(report_result(
                interaction.message, self.channel_id, self.host_id, user_id, instance_id, self.APP))
            watch_tasks.add(task)
            task.add_done_callback(watch_tasks.discard)


@bot.command(name="بلياردو")
async def pool_game(ctx):
    view = PoolLobby(ctx.author.id)
    embed = view.embed(f"{ico('ball8')} اختر طريقة اللعب.")
    view.message = await reply(ctx, embed=embed, view=view)


RESET_USER_ID = 1562499649271763005


@bot.command(name="تجديد")
async def reset_top(ctx, target: str = None):
    if ctx.author.id != RESET_USER_ID or target != "التوب":
        return  # لغير صاحب الأمر البوت ما يرد
    try:
        await db("DEL", "bot:elo2")
    except DB_ERRORS as error:
        print(f"فشل تجديد التوب: {error!r}")
        await reply(ctx, f"{ico('no')} تعذر التجديد، جرب بعد شوي.")
        return
    await reply(ctx, f"{ico('yes')} تجدد التوب، واللي يلعب من جديد يظهر فيه.")


class ConnectLobby(PoolLobby):
    APP, TITLE, COMMAND, ICON = "connect4", "أربعة على التوالي", "اربعة", "c4"
    BUTTONS = ("robot", "duel")


@bot.command(name="اربعة", aliases=["أربعة", "اربعه", "أربعه"])
async def connect_game(ctx):
    view = ConnectLobby(ctx.author.id)
    view.message = await reply(ctx, embed=view.embed(f"{ico('c4')} اختر طريقة اللعب."), view=view)


class DotsLobby(PoolLobby):
    APP, TITLE, COMMAND, ICON = "dots", "النقاط والمربعات", "مربعات", "dots"
    BUTTONS = ("robot", "duel")


@bot.command(name="مربعات", aliases=["نقاط"])
async def dots_game(ctx):
    view = DotsLobby(ctx.author.id)
    view.message = await reply(ctx, embed=view.embed(f"{ico('dots')} اختر طريقة اللعب."), view=view)


token = os.getenv("DISCORD_TOKEN")
if not token:
    raise SystemExit("المتغير DISCORD_TOKEN غير موجود")

if not UPSTASH_URL or not UPSTASH_TOKEN:
    raise SystemExit("أضف متغيرات Upstash: UPSTASH_REDIS_REST_URL و UPSTASH_REDIS_REST_TOKEN")

bot.run(token)
