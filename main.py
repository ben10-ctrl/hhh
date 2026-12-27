import asyncio
import io
import os
import random
import re

import aiohttp
import discord
from discord.ext import commands, tasks
from PIL import Image, ImageSequence

ADMIN_ROLE_ID = 1584356336353673236
MAX_SIZE = 8 * 1024 * 1024  # 8 ميجا
ALLOWED = ("image/png", "image/jpeg", "image/gif")
NOTE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "note.txt")
ZOOM_CHANNEL_ID = 1584356029981007927
ZOOM_SIZE = 512  # حجم الصورة بعد التكبير
ZOOM_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "zoom.txt")
EMOJI_RE = re.compile(r"<(a?):(\w+):(\d+)>")
MENU_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "menu.png")
E = {}  # الإيموجيات المخصصة
EMOJI_NAMES = ("yes", "no", "trash", "edit", "on", "off")
WALLPAPER_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wallpapers.txt")
TYPES = {"افتار": "avatar", "أفتار": "avatar", "بنر": "banner"}

intents = discord.Intents.default()
intents.message_content = True  # لازم تفعّله من موقع المطورين أيضاً



def load_note():
    try:
        with open(NOTE_FILE, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def note_activity(text):
    return discord.CustomActivity(name=text) if text else None


bot = commands.Bot(
    command_prefix="..",
    intents=intents,
    help_command=None,
    activity=note_activity(load_note()),  # يرجّع النوت بعد إعادة التشغيل
)


def ico(name):
    return str(E.get(name, ""))


@bot.event
async def setup_hook():
    wallpaper_loop.start()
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
    if isinstance(error, commands.MissingRole):
        await reply(ctx, f"{ico('no')} هذا الأمر لرتبة الأدمن فقط.")
        return
    if isinstance(error, commands.NoPrivateMessage):
        await reply(ctx, f"{ico('no')} استخدم الأمر داخل السيرفر.")
        return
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
    with open(NOTE_FILE, "w", encoding="utf-8") as f:
        f.write(text)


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
    except (discord.HTTPException, OSError) as e:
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
        await interaction.response.send_message(f"{ico('no')} لرتبة الأدمن فقط.", ephemeral=True)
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
    try:
        with open(ZOOM_FILE, encoding="utf-8") as f:
            return f.read() == "on"
    except FileNotFoundError:
        return False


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
        await interaction.response.send_message(f"{ico('no')} لرتبة الأدمن فقط.", ephemeral=True)
        return False

    async def set_state(self, interaction, state):
        with open(ZOOM_FILE, "w", encoding="utf-8") as f:
            f.write(state)
        await interaction.response.edit_message(embed=zoom_embed(), view=self)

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
@commands.has_role(ADMIN_ROLE_ID)
async def commands_menu(ctx):
    await reply(ctx, file=discord.File(MENU_FILE, "menu.png"))


wallpaper_queue = []


def wallpaper_channel():
    try:
        with open(WALLPAPER_FILE, encoding="utf-8") as f:
            return int(f.read() or 0)
    except (FileNotFoundError, ValueError):
        return 0


async def fetch_wallpaper():
    params = {"q": "rick and morty", "categories": "111", "purity": "100"}  # 100 = آمن فقط
    url = "https://wallhaven.cc/api/v1/search"
    timeout = aiohttp.ClientTimeout(total=20)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url, params=params) as response:
            response.raise_for_status()
            first = await response.json()
        pages = first["meta"]["last_page"]
        data = first["data"]
        if pages > 1:  # صفحة عشوائية للتنويع
            page = random.randint(1, pages)
            async with session.get(url, params={**params, "page": page}) as response:
                response.raise_for_status()
                data = (await response.json())["data"]
    links = [item["path"] for item in data]
    random.shuffle(links)
    return links


@tasks.loop(minutes=1)
async def wallpaper_loop():
    channel = bot.get_channel(wallpaper_channel())
    if channel is None:
        return
    try:
        if not wallpaper_queue:
            wallpaper_queue.extend(await fetch_wallpaper())
        if not wallpaper_queue:
            print("ما في نتائج من Wallhaven")
            return
        link = wallpaper_queue.pop()
        embed = discord.Embed(color=discord.Color.blurple())
        embed.set_image(url=link)
        await channel.send(embed=embed, silent=True)
    except Exception as error:  # ما نوقف المهمة بسبب خطأ مؤقت
        print(f"فشل إرسال الخلفية: {error!r}")


@wallpaper_loop.before_loop
async def before_wallpaper():
    await bot.wait_until_ready()


def wallpaper_embed():
    channel_id = wallpaper_channel()
    status = f"{ico('on')} مشغل في <#{channel_id}>" if channel_id else f"{ico('off')} متوقف"
    return discord.Embed(
        title="خلفيات Rick and Morty",
        description=f"صورة كل دقيقة.\nالحالة: {status}",
        color=discord.Color.blurple(),
    )


class WallpaperView(ZoomView):
    async def set_state(self, interaction, state):
        channel_id = str(interaction.channel_id) if state == "on" else "0"
        with open(WALLPAPER_FILE, "w", encoding="utf-8") as f:
            f.write(channel_id)
        await interaction.response.edit_message(embed=wallpaper_embed(), view=self)


@bot.command(name="خلفيات")
@commands.has_role(ADMIN_ROLE_ID)
async def wallpaper(ctx):
    await reply(ctx, embed=wallpaper_embed(), view=WallpaperView())


token = os.getenv("DISCORD_TOKEN")
if not token:
    raise SystemExit("المتغير DISCORD_TOKEN غير موجود")

bot.run(token)
