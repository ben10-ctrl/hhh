import os

import discord
from discord.ext import commands

ADMIN_ROLE_ID = 1584356336353673236
MAX_SIZE = 8 * 1024 * 1024  # 8 ميجا
ALLOWED = ("image/png", "image/jpeg", "image/gif")
TYPES = {"افتار": "avatar", "أفتار": "avatar", "بنر": "banner"}

intents = discord.Intents.default()
intents.message_content = True  # لازم تفعّله من موقع المطورين أيضاً

bot = commands.Bot(command_prefix="..", intents=intents, help_command=None)


@bot.event
async def on_ready():
    print(f"البوت شغال: {bot.user}")


@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, commands.MissingRole):
        await ctx.reply("❌ هذا الأمر لرتبة الأدمن فقط.")
        return
    if isinstance(error, commands.NoPrivateMessage):
        await ctx.reply("❌ استخدم الأمر داخل السيرفر.")
        return
    raise error


@bot.command(name="تغيير")
@commands.has_role(ADMIN_ROLE_ID)
async def change(ctx, kind: str = None):
    field = TYPES.get(kind)
    if field is None or not ctx.message.attachments:
        await ctx.reply(
            "الاستخدام (مع إرفاق صورة):\n"
            "`..تغيير افتار`\n"
            "`..تغيير بنر`"
        )
        return

    image = ctx.message.attachments[0]
    if image.content_type not in ALLOWED:
        await ctx.reply("❌ الصيغ المقبولة: PNG أو JPG أو GIF.")
        return
    if image.size > MAX_SIZE:
        await ctx.reply("❌ حجم الصورة أكبر من 8 ميجا.")
        return

    try:
        data = await image.read()
        await bot.user.edit(**{field: data})
    except (discord.HTTPException, ValueError) as e:
        await ctx.reply(f"❌ فشل التغيير (ممكن غيّرت كثير، انتظر شوي):\n{e}")
        return

    await ctx.reply(f"✅ تم تغيير ال{kind}.")


token = os.getenv("DISCORD_TOKEN")
if not token:
    raise SystemExit("المتغير DISCORD_TOKEN غير موجود")

bot.run(token)
