import asyncio
import json
import re
import discord
from discord.ext import commands
from discord.ui import View, Select, Button
from utils.database import connect
from utils import emojis
from utils.Tools import *
from utils.cv2_compat import embed_to_view
# ==========================================
# VARIABLE BUTTON
# ==========================================
class VariableButton(Button):
    def __init__(self, author):
        super().__init__(
            label="Variables",
            style=discord.ButtonStyle.secondary
        )
        self.author = author
    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.author.id:
            return await interaction.response.send_message(
                "Only the command author can use this button.",
                ephemeral=True
            )
        variables = {
            "{user}": "Mentions the user.",
            "{user_avatar}": "User's avatar URL.",
            "{user_name}": "User's username.",
            "{user_id}": "User's ID.",
            "{user_nick}": "User's server nickname.",
            "{user_joindate}": "User's server join date.",
            "{user_createdate}": "User's account creation date.",
            "{server_name}": "Server name.",
            "{server_id}": "Server ID.",
            "{server_membercount}": "Server member count.",
            "{server_icon}": "Server icon URL.",
            "{timestamp}": "Current timestamp."
        }
        embed = discord.Embed(
            title="Available Placeholders",
            description="Use these placeholders in your welcome message:",
            color=0x000000
        )
        for variable, description in variables.items():
            embed.add_field(
                name=variable,
                value=description,
                inline=False
            )
        embed.set_footer(
            text="Use placeholders in welcome messages and embed fields."
        )
        await interaction.response.send_message(
            view=embed_to_view(embed),
            ephemeral=True
        )
# ==========================================
# WELCOMER COG
# ==========================================
class Welcomer(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
    # ======================================
    # DATABASE
    # ======================================
    async def cog_load(self):
        await self._create_table()
    async def _create_table(self):
        async with connect("welcome.db") as db:
            await db.execute("""
                CREATE TABLE IF NOT EXISTS welcome (
                    guild_id INTEGER PRIMARY KEY,
                    welcome_type TEXT,
                    welcome_message TEXT,
                    channel_id INTEGER,
                    embed_data TEXT,
                    auto_delete_duration INTEGER
                )
            """)
            # Migrate older databases if necessary.
            async with db.execute(
                "PRAGMA table_info(welcome)"
            ) as cursor:
                columns = await cursor.fetchall()
            existing_columns = {
                column[1] for column in columns
            }
            migrations = {
                "welcome_type": "TEXT",
                "welcome_message": "TEXT",
                "channel_id": "INTEGER",
                "embed_data": "TEXT",
                "auto_delete_duration": "INTEGER"
            }
            for column, data_type in migrations.items():
                if column not in existing_columns:
                    await db.execute(
                        f"ALTER TABLE welcome ADD COLUMN {column} {data_type}"
                    )
            await db.commit()
    async def _save_welcome_data(
        self,
        guild_id,
        welcome_type,
        message,
        embed_data=None
    ):
        async with connect("welcome.db") as db:
            await db.execute("""
                INSERT INTO welcome (
                    guild_id,
                    welcome_type,
                    welcome_message,
                    channel_id,
                    embed_data,
                    auto_delete_duration
                )
                VALUES (?, ?, ?, NULL, ?, NULL)
                ON CONFLICT(guild_id) DO UPDATE SET
                    welcome_type = excluded.welcome_type,
                    welcome_message = excluded.welcome_message,
                    embed_data = excluded.embed_data
            """, (
                guild_id,
                welcome_type,
                message,
                json.dumps(embed_data) if embed_data else None
            ))
            await db.commit()
    # ======================================
    # PLACEHOLDERS
    # ======================================
    def get_placeholders(self, member):
        guild = member.guild
        return {
            "user": member.mention,
            "user_avatar": member.display_avatar.url,
            "user_name": member.name,
            "user_id": member.id,
            "user_nick": member.display_name,
            "user_joindate": (
                member.joined_at.strftime("%a, %b %d, %Y")
                if member.joined_at else "Unknown"
            ),
            "user_createdate": member.created_at.strftime(
                "%a, %b %d, %Y"
            ),
            "server_name": guild.name,
            "server_id": guild.id,
            "server_membercount": guild.member_count,
            "server_icon": (
                guild.icon.url if guild.icon else
                "https://cdn.discordapp.com/embed/avatars/0.png"
            ),
            "timestamp": discord.utils.format_dt(
                discord.utils.utcnow()
            )
        }
    def safe_format(self, text, placeholders):
        def replace_var(match):
            variable = match.group(1).lower()
            return str(
                placeholders.get(variable, match.group(0))
            )
        return re.sub(
            r"\{(\w+)\}",
            replace_var,
            text or ""
        )
    # ======================================
    # MAIN COMMAND
    # ======================================
    @commands.hybrid_group(
        invoke_without_command=True,
        name="greet",
        help="Shows all greet commands."
    )
    @blacklist_check()
    @ignore_check()
    async def greet(self, ctx):
        if ctx.subcommand_passed is None:
            await ctx.send_help(ctx.command)
            ctx.command.reset_cooldown(ctx)
    # ======================================
    # SETUP COMMAND
    # ======================================
    @greet.command(
        name="setup",
        help="Configures welcome messages."
    )
    @blacklist_check()
    @ignore_check()
    @commands.has_permissions(administrator=True)
    @commands.cooldown(1, 6, commands.BucketType.user)
    @commands.max_concurrency(
        1,
        per=commands.BucketType.default,
        wait=False
    )
    async def greet_setup(self, ctx):
        async with connect("welcome.db") as db:
            async with db.execute(
                "SELECT 1 FROM welcome WHERE guild_id = ?",
                (ctx.guild.id,)
            ) as cursor:
                row = await cursor.fetchone()
        if row:
            embed = discord.Embed(
                description=(
                    f"A welcome message is already configured in "
                    f"**{ctx.guild.name}**.\n"
                    f"Use `{ctx.prefix}greet reset` to reconfigure."
                ),
                color=0x000000
            )
            return await ctx.send(
                view=embed_to_view(embed)
            )
        view = View(timeout=600)
        async def option_callback(interaction, selected):
            if interaction.user.id != ctx.author.id:
                return await interaction.response.send_message(
                    "You cannot interact with this setup.",
                    ephemeral=True
                )
            await interaction.response.defer()
            await interaction.message.delete()
            if selected == "simple":
                await self.simple_setup(ctx)
            elif selected == "embed":
                await self.embed_setup(ctx)
        simple = Button(
            label="Simple",
            style=discord.ButtonStyle.success
        )
        embed_button = Button(
            label="Embed",
            style=discord.ButtonStyle.success
        )
        cancel = Button(
            label="Cancel",
            style=discord.ButtonStyle.danger
        )
        simple.callback = lambda i: option_callback(i, "simple")
        embed_button.callback = lambda i: option_callback(i, "embed")
        async def cancel_callback(interaction):
            if interaction.user.id != ctx.author.id:
                return await interaction.response.send_message(
                    "You cannot interact with this setup.",
                    ephemeral=True
                )
            await interaction.response.defer()
            await interaction.message.delete()
        cancel.callback = cancel_callback
        view.add_item(simple)
        view.add_item(embed_button)
        view.add_item(cancel)
        setup_embed = discord.Embed(
            title="Welcome Message Setup",
            description="Choose your welcome message type.",
            color=0x000000
        )
        setup_embed.add_field(
            name="Simple",
            value="Send a plain text welcome message.",
            inline=False
        )
        setup_embed.add_field(
            name="Embed",
            value="Create a customizable welcome embed.",
            inline=False
        )
        setup_embed.set_footer(
            text="Select an option below.",
            icon_url=self.bot.user.display_avatar.url
        )
        await ctx.send(
            view=embed_to_view(setup_embed, view=view)
        )
    # ======================================
    # SIMPLE SETUP
    # ======================================
    async def simple_setup(self, ctx):
        setup_view = View(timeout=600)
        message_content = []
        placeholders = self.get_placeholders(ctx.author)
        def format_message(content):
            return self.safe_format(content, placeholders)
        preview_message = await ctx.send(
            "__**Simple Message Setup**__\n"
            "Enter your welcome message below:",
            view=View(timeout=600)
        )
        first_view = View(timeout=600)
        first_view.add_item(VariableButton(ctx.author))
        await preview_message.edit(view=first_view)
        try:
            msg = await self.bot.wait_for(
                "message",
                timeout=600,
                check=lambda m: (
                    m.author.id == ctx.author.id
                    and m.channel.id == ctx.channel.id
                )
            )
            message_content.append(msg.content)
            preview = format_message(msg.content)
            await preview_message.edit(
                content=f"**Preview:**\n{preview}",
                view=setup_view
            )
        except asyncio.TimeoutError:
            return await ctx.send(
                "Welcome setup timed out."
            )
        async def submit_callback(interaction):
            if interaction.user.id != ctx.author.id:
                return await interaction.response.send_message(
                    "You cannot use this button.",
                    ephemeral=True
                )
            if not message_content:
                return await interaction.response.send_message(
                    "Please enter a welcome message first.",
                    ephemeral=True
                )
            await self._save_welcome_data(
                ctx.guild.id,
                "simple",
                message_content[0]
            )
            await interaction.response.send_message(
                f"{emojis.TICK} Welcome message setup completed!"
            )
            for item in setup_view.children:
                item.disabled = True
            await preview_message.edit(view=setup_view)
        async def edit_callback(interaction):
            if interaction.user.id != ctx.author.id:
                return await interaction.response.send_message(
                    "You cannot use this button.",
                    ephemeral=True
                )
            await interaction.response.send_message(
                "Enter the updated welcome message.",
                ephemeral=True
            )
            try:
                msg = await self.bot.wait_for(
                    "message",
                    timeout=600,
                    check=lambda m: (
                        m.author.id == ctx.author.id
                        and m.channel.id == ctx.channel.id
                    )
                )
                message_content.clear()
                message_content.append(msg.content)
                await preview_message.edit(
                    content=(
                        "**Preview:**\n"
                        + format_message(msg.content)
                    ),
                    view=setup_view
                )
            except asyncio.TimeoutError:
                await ctx.send("Editing timed out.")
        async def cancel_callback(interaction):
            if interaction.user.id != ctx.author.id:
                return await interaction.response.send_message(
                    "You cannot use this button.",
                    ephemeral=True
                )
            await interaction.response.defer()
            await preview_message.delete()
        submit_button = Button(
            label="Submit",
            style=discord.ButtonStyle.success
        )
        edit_button = Button(
            label="Edit",
            style=discord.ButtonStyle.primary
        )
        cancel_button = Button(
            label="Cancel",
            style=discord.ButtonStyle.danger
        )
        submit_button.callback = submit_callback
        edit_button.callback = edit_callback
        cancel_button.callback = cancel_callback
        setup_view.add_item(submit_button)
        setup_view.add_item(edit_button)
        setup_view.add_item(VariableButton(ctx.author))
        setup_view.add_item(cancel_button)
    # ======================================
    # EMBED SETUP
    # ======================================
    async def embed_setup(self, ctx):
        setup_view = View(timeout=600)
        embed_data = {
            "message": "",
            "title": "",
            "description": "",
            "color": None,
            "footer_text": "",
            "footer_icon": "",
            "author_name": "",
            "author_icon": "",
            "thumbnail": "",
            "image": ""
        }
        placeholders = self.get_placeholders(ctx.author)
        async def update_preview():
            content = self.safe_format(
                embed_data["message"],
                placeholders
            ) or None
            color = embed_data["color"]
            embed = discord.Embed(
                title=self.safe_format(
                    embed_data["title"], placeholders
                ) or None,
                description=self.safe_format(
                    embed_data["description"], placeholders
                ) or "Customize your welcome embed.",
                color=(
                    discord.Color(color)
                    if isinstance(color, int)
                    else discord.Color(0x2f3136)
                )
            )
            if embed_data["footer_text"]:
                footer_icon = self.safe_format(
                    embed_data["footer_icon"],
                    placeholders
                )
                embed.set_footer(
                    text=self.safe_format(
                        embed_data["footer_text"],
                        placeholders
                    ),
                    icon_url=footer_icon or None
                )
            if embed_data["author_name"]:
                author_icon = self.safe_format(
                    embed_data["author_icon"],
                    placeholders
                )
                embed.set_author(
                    name=self.safe_format(
                        embed_data["author_name"],
                        placeholders
                    ),
                    icon_url=author_icon or None
                )
            if embed_data["thumbnail"]:
                embed.set_thumbnail(
                    url=self.safe_format(
                        embed_data["thumbnail"],
                        placeholders
                    )
                )
            if embed_data["image"]:
                embed.set_image(
                    url=self.safe_format(
                        embed_data["image"],
                        placeholders
                    )
                )
            await preview_message.edit(
                content=f"**Embed Preview:** {content or ''}",
                view=embed_to_view(embed, view=setup_view)
            )
        preview_message = await ctx.send(
            "Configuring embed welcome message..."
        )
        options = [
            discord.SelectOption(
                label="Message Content",
                value="message"
            ),
            discord.SelectOption(
                label="Title",
                value="title"
            ),
            discord.SelectOption(
                label="Description",
                value="description"
            ),
            discord.SelectOption(
                label="Color",
                value="color"
            ),
            discord.SelectOption(
                label="Footer Text",
                value="footer_text"
            ),
            discord.SelectOption(
                label="Footer Icon",
                value="footer_icon"
            ),
            discord.SelectOption(
                label="Author Name",
                value="author_name"
            ),
            discord.SelectOption(
                label="Author Icon",
                value="author_icon"
            ),
            discord.SelectOption(
                label="Thumbnail",
                value="thumbnail"
            ),
            discord.SelectOption(
                label="Image",
                value="image"
            )
        ]
        select_menu = Select(
            placeholder="Choose an option to edit",
            options=options
        )
        async def handle_selection(interaction):
            if interaction.user.id != ctx.author.id:
                return await interaction.response.send_message(
                    "You cannot use this menu.",
                    ephemeral=True
                )
            selected = select_menu.values[0]
            await interaction.response.send_message(
                f"Enter the value for **{selected.replace('_', ' ')}**.",
                ephemeral=True
            )
            try:
                msg = await self.bot.wait_for(
                    "message",
                    timeout=600,
                    check=lambda m: (
                        m.author.id == ctx.author.id
                        and m.channel.id == ctx.channel.id
                    )
                )
                value = msg.content.strip()
                if selected == "color":
                    color_code = value.lstrip("#")
                    if not re.fullmatch(
                        r"(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})",
                        color_code
                    ):
                        return await ctx.send(
                            "Invalid hex color. Example: `#3498db`."
                        )
                    embed_data["color"] = int(
                        color_code,
                        16
                    )
                elif selected in [
                    "footer_icon",
                    "author_icon",
                    "thumbnail",
                    "image"
                ]:
                    if value not in [
                        "{user_avatar}",
                        "{server_icon}"
                    ] and not re.match(
                        r"^https?://",
                        value,
                        re.IGNORECASE
                    ):
                        return await ctx.send(
                            "Please enter a valid HTTP or HTTPS image URL "
                            "or a supported placeholder."
                        )
                    embed_data[selected] = value
                else:
                    embed_data[selected] = value
                await update_preview()
                await ctx.send(
                    f"{emojis.TICK} {selected.replace('_', ' ').title()} updated."
                )
            except asyncio.TimeoutError:
                await ctx.send(
                    "You took too long to respond."
                )
        select_menu.callback = handle_selection
        async def submit_callback(interaction):
            if interaction.user.id != ctx.author.id:
                return await interaction.response.send_message(
                    "You cannot use this button.",
                    ephemeral=True
                )
            if not (
                embed_data["title"]
                or embed_data["description"]
            ):
                return await interaction.response.send_message(
                    "Please provide at least a title or description.",
                    ephemeral=True
                )
            await self._save_welcome_data(
                ctx.guild.id,
                "embed",
                embed_data["message"],
                embed_data
            )
            await interaction.response.send_message(
                f"{emojis.TICK} Embed welcome setup completed!"
            )
            for item in setup_view.children:
                item.disabled = True
            await preview_message.edit(
                view=embed_to_view(
                    discord.Embed(
                        title=embed_data["title"],
                        description=embed_data["description"]
                    ),
                    view=setup_view
                )
            )
        async def cancel_callback(interaction):
            if interaction.user.id != ctx.author.id:
                return await interaction.response.send_message(
                    "You cannot use this button.",
                    ephemeral=True
                )
            await interaction.response.defer()
            await preview_message.delete()
        submit_button = Button(
            label="Submit",
            style=discord.ButtonStyle.success
        )
        cancel_button = Button(
            label="Cancel",
            style=discord.ButtonStyle.danger
        )
        submit_button.callback = submit_callback
        cancel_button.callback = cancel_callback
        setup_view.add_item(select_menu)
        setup_view.add_item(submit_button)
        setup_view.add_item(VariableButton(ctx.author))
        setup_view.add_item(cancel_button)
        await update_preview()
    # ======================================
    # RESET COMMAND
    # ======================================
    @greet.command(
        name="reset",
        aliases=["disable"],
        help="Resets welcome configuration."
    )
    @blacklist_check()
    @ignore_check()
    @commands.has_permissions(administrator=True)
    @commands.cooldown(1, 6, commands.BucketType.user)
    async def greet_reset(self, ctx):
        async with connect("welcome.db") as db:
            async with db.execute(
                "SELECT 1 FROM welcome WHERE guild_id = ?",
                (ctx.guild.id,)
            ) as cursor:
                exists = await cursor.fetchone()
        if not exists:
            return await ctx.send(
                f"No welcome configuration found. "
                f"Use `{ctx.prefix}greet setup`."
            )
        embed = discord.Embed(
            title="Are you sure?",
            description=(
                "This will remove all welcome configurations "
                "for this server."
            ),
            color=0x000000
        )
        view = View(timeout=60)
        yes = Button(
            label="Confirm",
            style=discord.ButtonStyle.danger
        )
        no = Button(
            label="Cancel",
            style=discord.ButtonStyle.secondary
        )
        async def yes_callback(interaction):
            if interaction.user.id != ctx.author.id:
                return await interaction.response.send_message(
                    "Only the command author can confirm.",
                    ephemeral=True
                )
            async with connect("welcome.db") as db:
                await db.execute(
                    "DELETE FROM welcome WHERE guild_id = ?",
                    (ctx.guild.id,)
                )
                await db.commit()
            embed.title = f"{emojis.TICK} Success"
            embed.description = (
                "Welcome configuration successfully reset."
            )
            for item in view.children:
                item.disabled = True
            await interaction.response.edit_message(
                view=embed_to_view(embed, view=view)
            )
        async def no_callback(interaction):
            if interaction.user.id != ctx.author.id:
                return await interaction.response.send_message(
                    "Only the command author can cancel.",
                    ephemeral=True
                )
            embed.title = "Cancelled"
            embed.description = "Reset operation cancelled."
            for item in view.children:
                item.disabled = True
            await interaction.response.edit_message(
                view=embed_to_view(embed, view=view)
            )
        yes.callback = yes_callback
        no.callback = no_callback
        view.add_item(yes)
        view.add_item(no)
        await ctx.send(
            view=embed_to_view(embed, view=view)
        )
    # ======================================
    # CHANNEL COMMAND
    # ======================================
    @greet.command(
        name="channel",
        help="Sets the welcome channel."
    )
    @blacklist_check()
    @ignore_check()
    @commands.has_permissions(administrator=True)
    @commands.cooldown(1, 6, commands.BucketType.user)
    async def greet_channel(self, ctx):
        async with connect("welcome.db") as db:
            async with db.execute(
                """
                SELECT welcome_type, channel_id
                FROM welcome
                WHERE guild_id = ?
                """,
                (ctx.guild.id,)
            ) as cursor:
                result = await cursor.fetchone()
        if not result:
            return await ctx.send(
                f"Configure welcome messages first using "
                f"`{ctx.prefix}greet setup`."
            )
        channels = sorted(
            ctx.guild.text_channels,
            key=lambda c: c.position
        )
        if not channels:
            return await ctx.send(
                "No text channels available."
            )
        current_channel = (
            ctx.guild.get_channel(result[1])
            if result[1] else None
        )
        chunks = [
            channels[i:i + 25]
            for i in range(0, len(channels), 25)
        ]
        current_page = 0
        embed = discord.Embed(
            title=f"Welcome Channel | {ctx.guild.name}",
            description=(
                f"Current Channel: "
                f"{current_channel.mention if current_channel else 'None'}"
            ),
            color=0x000000
        )
        def generate_view(page):
            view = View(timeout=180)
            select = Select(
                placeholder="Select welcome channel",
                options=[
                    discord.SelectOption(
                        label=channel.name[:100],
                        value=str(channel.id),
                        default=(
                            current_channel is not None
                            and channel.id == current_channel.id
                        )
                    )
                    for channel in chunks[page]
                ]
            )
            async def select_callback(interaction):
                if interaction.user.id != ctx.author.id:
                    return await interaction.response.send_message(
                        "You cannot use this menu.",
                        ephemeral=True
                    )
                channel = ctx.guild.get_channel(
                    int(select.values[0])
                )
                if channel is None:
                    return await interaction.response.send_message(
                        "Channel not found.",
                        ephemeral=True
                    )
                permissions = channel.permissions_for(
                    ctx.guild.me
                )
                if not permissions.send_messages:
                    return await interaction.response.send_message(
                        "I cannot send messages in that channel.",
                        ephemeral=True
                    )
                async with connect("welcome.db") as db:
                    await db.execute(
                        """
                        UPDATE welcome
                        SET channel_id = ?
                        WHERE guild_id = ?
                        """,
                        (channel.id, ctx.guild.id)
                    )
                    await db.commit()
                embed.description = (
                    f"Current Channel: {channel.mention}"
                )
                await interaction.response.edit_message(
                    view=embed_to_view(embed, view=None)
                )
                await ctx.send(
                    f"{emojis.TICK} Welcome channel set to {channel.mention}."
                )
            select.callback = select_callback
            view.add_item(select)
            previous = Button(
                label="Previous",
                style=discord.ButtonStyle.secondary,
                disabled=page == 0
            )
            next_button = Button(
                label="Next",
                style=discord.ButtonStyle.secondary,
                disabled=page >= len(chunks) - 1
            )
            async def previous_callback(interaction):
                if interaction.user.id != ctx.author.id:
                    return await interaction.response.send_message(
                        "You cannot use this menu.",
                        ephemeral=True
                    )
                nonlocal current_page
                current_page -= 1
                await interaction.response.edit_message(
                    view=embed_to_view(
                        embed,
                        view=generate_view(current_page)
                    )
                )
            async def next_callback(interaction):
                if interaction.user.id != ctx.author.id:
                    return await interaction.response.send_message(
                        "You cannot use this menu.",
                        ephemeral=True
                    )
                nonlocal current_page
                current_page += 1
                await interaction.response.edit_message(
                    view=embed_to_view(
                        embed,
                        view=generate_view(current_page)
                    )
                )
            previous.callback = previous_callback
            next_button.callback = next_callback
            view.add_item(previous)
            view.add_item(next_button)
            return view
        await ctx.send(
            view=embed_to_view(
                embed,
                view=generate_view(current_page)
            )
        )
    # ======================================
    # TEST COMMAND
    # ======================================
    @greet.command(
        name="test",
        help="Tests the welcome message."
    )
    @blacklist_check()
    @ignore_check()
    @commands.has_permissions(administrator=True)
    @commands.cooldown(1, 6, commands.BucketType.user)
    async def greet_test(self, ctx):
        async with connect("welcome.db") as db:
            async with db.execute(
                """
                SELECT welcome_type, welcome_message,
                       channel_id, embed_data
                FROM welcome
                WHERE guild_id = ?
                """,
                (ctx.guild.id,)
            ) as cursor:
                row = await cursor.fetchone()
        if not row:
            return await ctx.send(
                f"No welcome configuration found. "
                f"Use `{ctx.prefix}greet setup`."
            )
        welcome_type, welcome_message, channel_id, embed_data = row
        channel = ctx.guild.get_channel(channel_id) if channel_id else None
        if channel is None:
            return await ctx.send(
                f"Welcome channel not set. Use `{ctx.prefix}greet channel`."
            )
        placeholders = self.get_placeholders(ctx.author)
        if welcome_type == "simple":
            if not welcome_message:
                return await ctx.send(
                    "Welcome message is empty."
                )
            await channel.send(
                self.safe_format(
                    welcome_message,
                    placeholders
                )
            )
        elif welcome_type == "embed":
            try:
                data = json.loads(embed_data or "{}")
                color = data.get("color")
                embed = discord.Embed(
                    title=self.safe_format(
                        data.get("title"),
                        placeholders
                    ) or None,
                    description=self.safe_format(
                        data.get("description"),
                        placeholders
                    ) or None,
                    color=(
                        discord.Color(color)
                        if isinstance(color, int)
                        else discord.Color(0x2f3136)
                    )
                )
                if data.get("footer_text"):
                    embed.set_footer(
                        text=self.safe_format(
                            data["footer_text"],
                            placeholders
                        ),
                        icon_url=self.safe_format(
                            data.get("footer_icon"),
                            placeholders
                        ) or None
                    )
                if data.get("author_name"):
                    embed.set_author(
                        name=self.safe_format(
                            data["author_name"],
                            placeholders
                        ),
                        icon_url=self.safe_format(
                            data.get("author_icon"),
                            placeholders
                        ) or None
                    )
                if data.get("thumbnail"):
                    embed.set_thumbnail(
                        url=self.safe_format(
                            data["thumbnail"],
                            placeholders
                        )
                    )
                if data.get("image"):
                    embed.set_image(
                        url=self.safe_format(
                            data["image"],
                            placeholders
                        )
                    )
                content = self.safe_format(
                    data.get("message"),
                    placeholders
                ) or None
                await channel.send(
                    content=content,
                    embed=embed
                )
            except (ValueError, TypeError, KeyError) as error:
                await ctx.send(
                    f"Invalid embed configuration: {error}"
                )
    # ======================================
    # CONFIG COMMAND
    # ======================================
    @greet.command(
        name="config",
        help="Shows welcome configuration."
    )
    @blacklist_check()
    @ignore_check()
    @commands.has_permissions(administrator=True)
    @commands.cooldown(1, 6, commands.BucketType.user)
    async def greet_config(self, ctx):
        async with connect("welcome.db") as db:
            async with db.execute(
                "SELECT * FROM welcome WHERE guild_id = ?",
                (ctx.guild.id,)
            ) as cursor:
                row = await cursor.fetchone()
        if not row:
            return await ctx.send(
                f"No welcome configuration found. "
                f"Use `{ctx.prefix}greet setup`."
            )
        (
            guild_id,
            welcome_type,
            welcome_message,
            channel_id,
            embed_data,
            auto_delete_duration
        ) = row
        embed = discord.Embed(
            title=f"Greet Configuration | {ctx.guild.name}",
            color=0x000000
        )
        embed.add_field(
            name="Response Type",
            value=welcome_type.title() if welcome_type else "None",
            inline=False
        )
        if welcome_type == "simple":
            embed.add_field(
                name="Message Content",
                value=(welcome_message or "None")[:1024],
                inline=False
            )
        else:
            try:
                data = json.loads(embed_data or "{}")
                for key, value in data.items():
                    text = str(value or "None")
                    embed.add_field(
                        name=key.replace("_", " ").title(),
                        value=text[:1024],
                        inline=False
                    )
            except (ValueError, TypeError):
                embed.add_field(
                    name="Embed Data",
                    value="Invalid embed configuration.",
                    inline=False
                )
        channel = (
            ctx.guild.get_channel(channel_id)
            if channel_id else None
        )
        embed.add_field(
            name="Welcome Channel",
            value=channel.mention if channel else "None",
            inline=False
        )
        embed.add_field(
            name="Auto Delete",
            value=(
                f"{auto_delete_duration} seconds"
                if auto_delete_duration else "Disabled"
            ),
            inline=False
        )
        await ctx.send(
            view=embed_to_view(embed)
        )
    # ======================================
    # AUTO DELETE COMMAND
    # ======================================
    @greet.command(
        name="autodelete",
        aliases=["autodel"],
        help="Sets welcome message auto-delete duration."
    )
    @blacklist_check()
    @ignore_check()
    @commands.has_permissions(administrator=True)
    @commands.cooldown(1, 6, commands.BucketType.user)
    async def greet_autodelete(self, ctx, time: str):
        match = re.fullmatch(
            r"(\d+)(s|m)",
            time.lower()
        )
        if not match:
            return await ctx.send(
                "Invalid format. Use `10s` or `2m`."
            )
        value = int(match.group(1))
        unit = match.group(2)
        if unit == "s":
            if not 3 <= value <= 300:
                return await ctx.send(
                    "Time must be between 3 and 300 seconds."
                )
            seconds = value
        else:
            if not 1 <= value <= 5:
                return await ctx.send(
                    "Time must be between 1 and 5 minutes."
                )
            seconds = value * 60
        async with connect("welcome.db") as db:
            async with db.execute(
                "SELECT 1 FROM welcome WHERE guild_id = ?",
                (ctx.guild.id,)
            ) as cursor:
                exists = await cursor.fetchone()
            if not exists:
                return await ctx.send(
                    f"Configure welcome first using "
                    f"`{ctx.prefix}greet setup`."
                )
            await db.execute(
                """
                UPDATE welcome
                SET auto_delete_duration = ?
                WHERE guild_id = ?
                """,
                (seconds, ctx.guild.id)
            )
            await db.commit()
        await ctx.send(
            f"{emojis.ZTICK} Auto-delete duration set to "
            f"**{seconds} seconds**."
        )
    # ======================================
    # EDIT COMMAND
    # ======================================
    @greet.command(
        name="edit",
        help="Edits welcome message settings."
    )
    @blacklist_check()
    @ignore_check()
    @commands.has_permissions(administrator=True)
    @commands.cooldown(1, 6, commands.BucketType.user)
    async def greet_edit(self, ctx):
        async with connect("welcome.db") as db:
            async with db.execute(
                """
                SELECT welcome_type, welcome_message, embed_data
                FROM welcome
                WHERE guild_id = ?
                """,
                (ctx.guild.id,)
            ) as cursor:
                row = await cursor.fetchone()
        if not row:
            return await ctx.send(
                f"No welcome configuration found. "
                f"Use `{ctx.prefix}greet setup`."
            )
        welcome_type, welcome_message, embed_data = row
        if welcome_type == "simple":
            embed = discord.Embed(
                title="Edit Welcome Message",
                description=(
                    f"**Response Type:** Simple\n"
                    f"**Message Content:**\n"
                    f"{(welcome_message or 'None')[:3500]}"
                ),
                color=0x000000
            )
            view = View(timeout=600)
            edit_button = Button(
                label="Edit",
                style=discord.ButtonStyle.primary
            )
            cancel_button = Button(
                label="Cancel",
                style=discord.ButtonStyle.danger
            )
            async def edit_callback(interaction):
                if interaction.user.id != ctx.author.id:
                    return await interaction.response.send_message(
                        "You cannot edit this configuration.",
                        ephemeral=True
                    )
                await interaction.response.send_message(
                    "Enter the new welcome message.",
                    ephemeral=True
                )
                try:
                    msg = await self.bot.wait_for(
                        "message",
                        timeout=600,
                        check=lambda m: (
                            m.author.id == ctx.author.id
                            and m.channel.id == ctx.channel.id
                        )
                    )
                    async with connect("welcome.db") as db:
                        await db.execute(
                            """
                            UPDATE welcome
                            SET welcome_message = ?
                            WHERE guild_id = ?
                            """,
                            (msg.content, ctx.guild.id)
                        )
                        await db.commit()
                    embed.description = (
                        f"**Response Type:** Simple\n"
                        f"**Message Content:**\n{msg.content[:3500]}"
                    )
                    edit_button.disabled = True
                    cancel_button.disabled = True
                    await interaction.message.edit(
                        view=embed_to_view(embed, view=view)
                    )
                    await ctx.send(
                        f"{emojis.TICK} Welcome message updated."
                    )
                except asyncio.TimeoutError:
                    await ctx.send(
                        "Editing timed out."
                    )
            async def cancel_callback(interaction):
                if interaction.user.id != ctx.author.id:
                    return await interaction.response.send_message(
                        "You cannot cancel this operation.",
                        ephemeral=True
                    )
                await interaction.response.defer()
                view.clear_items()
                embed.description = "Editing cancelled."
                await interaction.message.edit(
                    view=embed_to_view(embed, view=view)
                )
            edit_button.callback = edit_callback
            cancel_button.callback = cancel_callback
            view.add_item(edit_button)
            view.add_item(VariableButton(ctx.author))
            view.add_item(cancel_button)
            await ctx.send(
                view=embed_to_view(embed, view=view)
            )
        elif welcome_type == "embed":
            try:
                data = json.loads(embed_data or "{}")
            except (ValueError, TypeError):
                return await ctx.send(
                    "Invalid embed configuration. Please reset and configure again."
                )
            view = View(timeout=600)
            embed = discord.Embed(
                title="Edit Welcome Embed",
                description="Select an embed field to edit.",
                color=0x000000
            )
            select = Select(
                placeholder="Select an embed field",
                options=[
                    discord.SelectOption(
                        label=key.replace("_", " ").title(),
                        value=key
                    )
                    for key in data
                ]
            )
            async def select_callback(interaction):
                if interaction.user.id != ctx.author.id:
                    return await interaction.response.send_message(
                        "You cannot edit this embed.",
                        ephemeral=True
                    )
                selected = select.values[0]
                await interaction.response.send_message(
                    f"Enter the new value for **{selected}**.",
                    ephemeral=True
                )
                try:
                    msg = await self.bot.wait_for(
                        "message",
                        timeout=600,
                        check=lambda m: (
                            m.author.id == ctx.author.id
                            and m.channel.id == ctx.channel.id
                        )
                    )
                    value = msg.content.strip()
                    if selected == "color":
                        color_code = value.lstrip("#")
                        if not re.fullmatch(
                            r"(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})",
                            color_code
                        ):
                            return await ctx.send(
                                "Invalid hex color."
                            )
                        data[selected] = int(color_code, 16)
                    elif selected in [
                        "footer_icon",
                        "author_icon",
                        "thumbnail",
                        "image"
                    ]:
                        if value not in [
                            "{user_avatar}",
                            "{server_icon}"
                        ] and not re.match(
                            r"^https?://",
                            value,
                            re.IGNORECASE
                        ):
                            return await ctx.send(
                                "Please enter a valid HTTP or HTTPS URL."
                            )
                        data[selected] = value
                    else:
                        data[selected] = value
                    async with connect("welcome.db") as db:
                        await db.execute(
                            """
                            UPDATE welcome
                            SET embed_data = ?,
                                welcome_message = ?
                            WHERE guild_id = ?
                            """,
                            (
                                json.dumps(data),
                                data.get("message", ""),
                                ctx.guild.id
                            )
                        )
                        await db.commit()
                    embed.description = (
                        "**Updated Embed Data:**\n"
                        f"```json\n{json.dumps(data, indent=2)[:3500]}\n```"
                    )
                    await interaction.message.edit(
                        view=embed_to_view(embed, view=None)
                    )
                    await ctx.send(
                        f"{emojis.TICK} Embed data updated successfully."
                    )
                except asyncio.TimeoutError:
                    await ctx.send(
                        "Editing timed out."
                    )
            select.callback = select_callback
            cancel = Button(
                label="Cancel",
                style=discord.ButtonStyle.danger
            )
            async def cancel_callback(interaction):
                if interaction.user.id != ctx.author.id:
                    return await interaction.response.send_message(
                        "You cannot cancel this operation.",
                        ephemeral=True
                    )
                await interaction.response.defer()
                view.clear_items()
                embed.description = "Editing cancelled."
                await interaction.message.edit(
                    view=embed_to_view(embed, view=view)
                )
            cancel.callback = cancel_callback
            view.add_item(select)
            view.add_item(VariableButton(ctx.author))
            view.add_item(cancel)
            await ctx.send(
                view=embed_to_view(embed, view=view)
            )
    # ======================================
    # MEMBER JOIN EVENT
    # ======================================
    @commands.Cog.listener()
    async def on_member_join(self, member):
        async with connect("welcome.db") as db:
            async with db.execute(
                """
                SELECT welcome_type,
                       welcome_message,
                       channel_id,
                       embed_data,
                       auto_delete_duration
                FROM welcome
                WHERE guild_id = ?
                """,
                (member.guild.id,)
            ) as cursor:
                row = await cursor.fetchone()
        if not row:
            return
        (
            welcome_type,
            welcome_message,
            channel_id,
            embed_data,
            delete_after
        ) = row
        if not channel_id:
            return
        channel = member.guild.get_channel(channel_id)
        if channel is None:
            return
        placeholders = self.get_placeholders(member)
        try:
            if welcome_type == "simple":
                if not welcome_message:
                    return
                message = await channel.send(
                    self.safe_format(
                        welcome_message,
                        placeholders
                    )
                )
            elif welcome_type == "embed":
                if not embed_data:
                    return
                data = json.loads(embed_data)
                color = data.get("color")
                embed = discord.Embed(
                    title=self.safe_format(
                        data.get("title"),
                        placeholders
                    ) or None,
                    description=self.safe_format(
                        data.get("description"),
                        placeholders
                    ) or None,
                    color=(
                        discord.Color(color)
                        if isinstance(color, int)
                        else discord.Color(0x2f3136)
                    )
                )
                if data.get("footer_text"):
                    embed.set_footer(
                        text=self.safe_format(
                            data["footer_text"],
                            placeholders
                        ),
                        icon_url=self.safe_format(
                            data.get("footer_icon"),
                            placeholders
                        ) or None
                    )
                if data.get("author_name"):
                    embed.set_author(
                        name=self.safe_format(
                            data["author_name"],
                            placeholders
                        ),
                        icon_url=self.safe_format(
                            data.get("author_icon"),
                            placeholders
                        ) or None
                    )
                if data.get("thumbnail"):
                    embed.set_thumbnail(
                        url=self.safe_format(
                            data["thumbnail"],
                            placeholders
                        )
                    )
                if data.get("image"):
                    embed.set_image(
                        url=self.safe_format(
                            data["image"],
                            placeholders
                        )
                    )
                content = self.safe_format(
                    data.get("message", ""),
                    placeholders
                ) or None
                message = await channel.send(
                    content=content,
                    embed=embed
                )
            else:
                return
            if delete_after and delete_after > 0:
                await message.delete(
                    delay=delete_after
                )
        except (
            discord.HTTPException,
            discord.Forbidden,
            ValueError,
            TypeError,
            KeyError
        ) as error:
            print(
                f"[WELCOMER ERROR] Guild {member.guild.id}: {error}"
            )
# ==========================================
# COG SETUP
# ==========================================
async def setup(bot):
    await bot.add_cog(
        Welcomer(bot)
    )