import os
import asyncio
import logging
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from urllib.parse import urlparse
from dotenv import load_dotenv

import discord
from discord.ext import commands
from discord import app_commands
import yt_dlp

load_dotenv()

LOG_DIR = os.getenv('LOG_DIR', '.')
os.makedirs(LOG_DIR, exist_ok=True)

_log_path = os.path.join(LOG_DIR, 'musica.log')
_ffmpeg_log_path = os.path.join(LOG_DIR, 'ffmpeg_musica.log')
_ffmpeg_log_old = _ffmpeg_log_path + '.old'

log_formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')

file_handler = RotatingFileHandler(
    _log_path, maxBytes=5 * 1024 * 1024, backupCount=5, encoding='utf-8'
)
file_handler.setFormatter(log_formatter)

console_handler = logging.StreamHandler()
console_handler.setFormatter(log_formatter)

logging.basicConfig(level=logging.INFO, handlers=[file_handler, console_handler])

discord_logger = logging.getLogger('discord')
discord_logger.setLevel(logging.INFO)
discord_logger.addHandler(file_handler)

if os.path.exists(_ffmpeg_log_path) and os.path.getsize(_ffmpeg_log_path) > 5 * 1024 * 1024:
    if os.path.exists(_ffmpeg_log_old):
        os.remove(_ffmpeg_log_old)
    os.rename(_ffmpeg_log_path, _ffmpeg_log_old)
ffmpeg_log_file = open(_ffmpeg_log_path, 'a', encoding='utf-8')

TOKEN = os.getenv('MUSICA_TOKEN', '')
BOT_NAME = "DJ_Miguelet"
INACTIVITY_TIMEOUT = 300

ALLOWED_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com",
    "music.youtube.com", "youtu.be", "www.youtu.be",
    "soundcloud.com", "www.soundcloud.com",
    "on.soundcloud.com", "m.soundcloud.com",
}


@dataclass
class Song:
    title: str
    webpage_url: str
    audio_url: str
    duration: int | None
    requester: str


intents = discord.Intents.default()
intents.message_content = True
intents.voice_states = True
bot = commands.Bot(command_prefix='!', intents=intents)

guild_queues: dict[int, list[Song]] = {}
current_song: dict[int, Song] = {}
guild_locks: dict[int, asyncio.Lock] = {}
inactivity_timers: dict[int, asyncio.Task] = {}
dashboard_messages: dict[int, discord.Message] = {}


def get_guild_lock(guild_id: int) -> asyncio.Lock:
    if guild_id not in guild_locks:
        guild_locks[guild_id] = asyncio.Lock()
    return guild_locks[guild_id]


def format_duration(seconds: int | float | None) -> str:
    if not seconds:
        return "Unknown / Live"
    seconds = int(seconds)
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{sec:02d}"
    return f"{minutes}:{sec:02d}"


def is_allowed_url(value: str) -> bool:
    parsed = urlparse(value.strip())
    if not parsed.scheme or not parsed.netloc:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = parsed.netloc.lower().split(":")[0]
    return host in ALLOWED_HOSTS


def create_dashboard_embed(guild_id: int) -> discord.Embed:
    guild = bot.get_guild(guild_id)
    guild_name = guild.name if guild else "Server"
    current = current_song.get(guild_id)
    queue = guild_queues.get(guild_id, [])
    vc = guild.voice_client if guild else None

    if vc and vc.is_paused():
        status_text = "⏸️ Paused"
        color = discord.Color.gold()
    elif vc and (vc.is_playing() or current):
        status_text = "▶️ Playing"
        color = discord.Color.green()
    else:
        status_text = "⏹️ Stopped"
        color = discord.Color.dark_grey()

    if not current and not queue:
        embed = discord.Embed(
            title=f"📜 Playback Queue - {guild_name}",
            description="📭 The playback queue is empty. Use `/p` to add music.",
            color=color
        )
        return embed

    embed = discord.Embed(
        title=f"📜 Playback Queue - {guild_name}",
        color=color
    )

    if current:
        safe_title = current.title[:60] + "..." if len(current.title) > 60 else current.title
        embed.add_field(
            name="🎶 Now Playing",
            value=(
                f"**[{safe_title}](<{current.webpage_url}>)** `[{format_duration(current.duration)}]`\n"
                f"*Requested by:* **{current.requester}**\n"
                f"*Status:* **{status_text}**"
            ),
            inline=False
        )

    if queue:
        queue_text = []
        for idx, s in enumerate(queue[:10], start=1):
            s_title = s.title[:50] + "..." if len(s.title) > 50 else s.title
            queue_text.append(
                f"**#{idx}.** [{s_title}](<{s.webpage_url}>) `[{format_duration(s.duration)}]` *(by {s.requester})*"
            )

        if len(queue) > 10:
            queue_text.append(f"\n*... and {len(queue) - 10} more song(s).*")

        embed.add_field(
            name=f"Upcoming songs ({len(queue)} total)",
            value="\n".join(queue_text),
            inline=False
        )
    else:
        embed.add_field(
            name="Upcoming songs",
            value="*No more songs in the queue.*",
            inline=False
        )

    return embed


class MusicDashboardView(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=None)
        self.guild_id = guild_id
        self.refresh_buttons()

    def refresh_buttons(self):
        self.clear_items()
        guild = bot.get_guild(self.guild_id)
        vc = guild.voice_client if guild else None
        current = current_song.get(self.guild_id)
        queue = guild_queues.get(self.guild_id, [])

        is_paused = vc.is_paused() if vc else False
        is_playing = vc.is_playing() if vc else False
        is_connected = vc.is_connected() if vc else False

        # Row 0: Main playback controls
        if is_paused:
            play_pause_btn = discord.ui.Button(
                style=discord.ButtonStyle.success,
                label="Resume",
                emoji="▶️",
                custom_id=f"btn_resume_{self.guild_id}",
                row=0
            )
            play_pause_btn.callback = self.resume_callback
            self.add_item(play_pause_btn)
        else:
            play_pause_btn = discord.ui.Button(
                style=discord.ButtonStyle.secondary,
                label="Pause",
                emoji="⏸️",
                custom_id=f"btn_pause_{self.guild_id}",
                disabled=not (is_playing and current),
                row=0
            )
            play_pause_btn.callback = self.pause_callback
            self.add_item(play_pause_btn)

        skip_btn = discord.ui.Button(
            style=discord.ButtonStyle.primary,
            label="Skip Current",
            emoji="⏩",
            custom_id=f"btn_skip_{self.guild_id}",
            disabled=not (is_connected and (is_playing or is_paused or queue)),
            row=0
        )
        skip_btn.callback = self.skip_callback
        self.add_item(skip_btn)

        stop_btn = discord.ui.Button(
            style=discord.ButtonStyle.danger,
            label="Stop",
            emoji="⏹️",
            custom_id=f"btn_stop_{self.guild_id}",
            disabled=not is_connected,
            row=0
        )
        stop_btn.callback = self.stop_callback
        self.add_item(stop_btn)

        if queue:
            clear_btn = discord.ui.Button(
                style=discord.ButtonStyle.secondary,
                label="Clear Queue",
                emoji="🗑️",
                custom_id=f"btn_clear_{self.guild_id}",
                row=0
            )
            clear_btn.callback = self.clear_callback
            self.add_item(clear_btn)

        # Row 1: Remove specific songs (#1, #2...)
        for idx in range(min(len(queue), 5)):
            btn = discord.ui.Button(
                style=discord.ButtonStyle.danger,
                label=f"#{idx + 1}",
                emoji="🗑️",
                custom_id=f"btn_remove_{self.guild_id}_{idx}",
                row=1
            )
            btn.callback = self.make_remove_callback(idx)
            self.add_item(btn)

        # Row 2: Move songs to next (#2 to Next...)
        for idx in range(1, min(len(queue), 5)):
            move_btn = discord.ui.Button(
                style=discord.ButtonStyle.success,
                label=f"#{idx + 1} to Next",
                emoji="⬆️",
                custom_id=f"btn_move_{self.guild_id}_{idx}",
                row=2
            )
            move_btn.callback = self.make_move_next_callback(idx)
            self.add_item(move_btn)

    async def pause_callback(self, interaction: discord.Interaction):
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ You must be in a voice channel.", ephemeral=True)
            return

        vc = interaction.guild.voice_client
        if vc and vc.is_playing():
            vc.pause()
            await interaction.response.defer()
            await update_dashboard(self.guild_id)
        else:
            await interaction.response.send_message("❌ No audio currently playing.", ephemeral=True)

    async def resume_callback(self, interaction: discord.Interaction):
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ You must be in a voice channel.", ephemeral=True)
            return

        vc = interaction.guild.voice_client
        if vc and vc.is_paused():
            vc.resume()
            await interaction.response.defer()
            await update_dashboard(self.guild_id)
        else:
            await interaction.response.send_message("❌ No playback is currently paused.", ephemeral=True)

    async def skip_callback(self, interaction: discord.Interaction):
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ You must be in a voice channel.", ephemeral=True)
            return

        vc = interaction.guild.voice_client
        if not vc or not (vc.is_playing() or vc.is_paused()):
            await interaction.response.send_message("❌ No song is currently playing.", ephemeral=True)
            return

        current = current_song.get(self.guild_id)
        current_title = current.title if current else "current song"
        vc.stop()
        await interaction.response.send_message(f"⏭️ Skipped: **{current_title}**", ephemeral=True)

    async def stop_callback(self, interaction: discord.Interaction):
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ You must be in a voice channel.", ephemeral=True)
            return

        if self.guild_id in inactivity_timers:
            inactivity_timers[self.guild_id].cancel()
            del inactivity_timers[self.guild_id]

        if self.guild_id in guild_queues:
            guild_queues[self.guild_id].clear()
        current_song.pop(self.guild_id, None)

        vc = interaction.guild.voice_client
        if vc and (vc.is_playing() or vc.is_paused()):
            vc.stop()
            await asyncio.sleep(0.5)
            await vc.disconnect(force=True)
        elif vc and vc.is_connected():
            await vc.disconnect(force=True)

        await interaction.response.send_message("⏹️ Playback stopped and queue cleared.", ephemeral=True)
        await update_dashboard(self.guild_id)

    def make_remove_callback(self, index: int):
        async def callback(interaction: discord.Interaction):
            if not interaction.user.voice or not interaction.user.voice.channel:
                await interaction.response.send_message("❌ You must be in a voice channel.", ephemeral=True)
                return

            queue = guild_queues.get(self.guild_id, [])
            if index >= len(queue):
                await interaction.response.send_message("❌ This song is no longer in the queue.", ephemeral=True)
                return

            removed = queue.pop(index)
            logging.info(f"Song removed in guild {self.guild_id} (#{index + 1}): {removed.title} by {interaction.user}")
            await interaction.response.defer()
            await update_dashboard(self.guild_id)
        return callback

    def make_move_next_callback(self, index: int):
        async def callback(interaction: discord.Interaction):
            if not interaction.user.voice or not interaction.user.voice.channel:
                await interaction.response.send_message("❌ You must be in a voice channel.", ephemeral=True)
                return

            queue = guild_queues.get(self.guild_id, [])
            if index >= len(queue):
                await interaction.response.send_message("❌ This song is no longer in the queue.", ephemeral=True)
                return

            moved_song = queue.pop(index)
            queue.insert(0, moved_song)
            logging.info(f"Song moved to #1 in guild {self.guild_id}: {moved_song.title} by {interaction.user}")
            await interaction.response.defer()
            await update_dashboard(self.guild_id)
        return callback

    async def clear_callback(self, interaction: discord.Interaction):
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ You must be in a voice channel.", ephemeral=True)
            return

        queue = guild_queues.get(self.guild_id, [])
        if queue:
            count = len(queue)
            queue.clear()
            await interaction.response.defer()
            await update_dashboard(self.guild_id)
        else:
            await interaction.response.send_message("📭 The queue is already empty.", ephemeral=True)


async def update_dashboard(guild_id: int):
    msg = dashboard_messages.get(guild_id)
    if not msg:
        return

    embed = create_dashboard_embed(guild_id)
    view = MusicDashboardView(guild_id)

    try:
        await msg.edit(embed=embed, view=view)
    except (discord.NotFound, discord.HTTPException):
        dashboard_messages.pop(guild_id, None)
    except Exception as e:
        logging.warning(f"Error updating dashboard in guild {guild_id}: {e}")


async def get_or_connect_voice(interaction: discord.Interaction) -> discord.VoiceClient | None:
    if not interaction.user.voice or not interaction.user.voice.channel:
        return None

    voice_channel = interaction.user.voice.channel
    existing_vc = interaction.guild.voice_client

    if existing_vc:
        if existing_vc.is_connected():
            if existing_vc.channel != voice_channel:
                await existing_vc.move_to(voice_channel)
            return existing_vc
        else:
            logging.info("Cleaning up disconnected voice_client before reconnecting.")
            try:
                await existing_vc.disconnect(force=True)
            except Exception:
                pass
            try:
                existing_vc.cleanup()
            except Exception:
                pass
            await asyncio.sleep(1.0)

    try:
        voice_client = await voice_channel.connect(self_deaf=True, timeout=20.0)
        return voice_client
    except asyncio.TimeoutError:
        logging.error("Timeout connecting to voice channel.")
        stale_vc = interaction.guild.voice_client
        if stale_vc:
            try:
                await stale_vc.disconnect(force=True)
            except Exception:
                pass
        return None
    except Exception as e:
        logging.error(f"Error in voice_channel.connect: {e}")
        return None


async def disconnect_after_inactivity(voice_client: discord.VoiceClient, guild_id: int):
    try:
        await asyncio.sleep(INACTIVITY_TIMEOUT)
        if voice_client and voice_client.is_connected() and not voice_client.is_playing() and not voice_client.is_paused():
            guild_queues.pop(guild_id, None)
            current_song.pop(guild_id, None)
            await voice_client.disconnect(force=True)
            logging.info(f"{BOT_NAME} disconnected due to inactivity in guild {guild_id}")
            await update_dashboard(guild_id)
    except asyncio.CancelledError:
        pass
    finally:
        current_task = asyncio.current_task()
        if inactivity_timers.get(guild_id) == current_task:
            del inactivity_timers[guild_id]


async def play_next(guild_id: int, is_initial: bool = False):
    lock = get_guild_lock(guild_id)
    async with lock:
        guild = bot.get_guild(guild_id)
        if not guild or not guild.voice_client:
            return

        vc = guild.voice_client
        if not vc.is_connected():
            return

        if not is_initial and (vc.is_playing() or vc.is_paused()):
            return

        queue = guild_queues.get(guild_id, [])
        if not queue:
            current_song.pop(guild_id, None)
            await update_dashboard(guild_id)
            if guild_id not in inactivity_timers or inactivity_timers[guild_id].done():
                inactivity_timers[guild_id] = bot.loop.create_task(
                    disconnect_after_inactivity(vc, guild_id)
                )
            return

        if guild_id in inactivity_timers:
            inactivity_timers[guild_id].cancel()
            del inactivity_timers[guild_id]

        song = queue.pop(0)
        current_song[guild_id] = song

        def after_play(error):
            if error:
                logging.error(f'Error playing stream ({song.title}): {error}')
            coro = play_next(guild_id, is_initial=False)
            asyncio.run_coroutine_threadsafe(coro, bot.loop)

        ffmpeg_log_file.write(f"\n--- Stream: {song.title} ---\n")
        ffmpeg_log_file.flush()

        ffmpeg_opts = {
            'before_options': (
                '-protocol_whitelist file,http,https,tcp,tls '
                '-reconnect 1 '
                '-reconnect_streamed 1 '
                '-reconnect_delay_max 5'
            ),
            'options': '-vn -loglevel verbose'
        }

        try:
            source = discord.PCMVolumeTransformer(
                discord.FFmpegPCMAudio(
                    song.audio_url,
                    before_options=ffmpeg_opts['before_options'],
                    options=ffmpeg_opts['options'],
                    stderr=ffmpeg_log_file
                )
            )
            vc.play(source, after=after_play)
            await update_dashboard(guild_id)

        except Exception as e:
            logging.error(f"Error starting playback for {song.title}: {e}", exc_info=True)
            bot.loop.create_task(play_next(guild_id, is_initial=False))


@bot.event
async def on_ready():
    logging.info(f'{BOT_NAME} connected as {bot.user}')
    try:
        # Sync directly to all active guilds for immediate client visibility
        for guild in bot.guilds:
            try:
                bot.tree.copy_global_to(guild=guild)
                synced_guild = await bot.tree.sync(guild=guild)
                logging.info(f"Instantly synced {len(synced_guild)} command(s) to guild '{guild.name}' ({guild.id})")
            except Exception as ge:
                logging.error(f"Error syncing to guild {guild.id}: {ge}")

        # Also sync globally
        synced_global = await bot.tree.sync()
        logging.info(f"Globally synced {len(synced_global)} command(s)")
    except Exception as e:
        logging.error(f"Error syncing commands: {e}")


# ── Core Slash Commands (/p, /q, /r, /s, /sync, etc.) ─────────────

@bot.tree.command(name="p", description="Plays or enqueues a video from YouTube or SoundCloud")
@app_commands.describe(url="YouTube or SoundCloud URL to play")
@app_commands.guild_only()
async def play_p(interaction: discord.Interaction, url: str):
    await handle_play(interaction, url)


@bot.tree.command(name="play", description="Plays or enqueues a video from YouTube or SoundCloud")
@app_commands.describe(url="YouTube or SoundCloud URL to play")
@app_commands.guild_only()
async def play_cmd(interaction: discord.Interaction, url: str):
    await handle_play(interaction, url)


async def handle_play(interaction: discord.Interaction, url: str):
    logging.info(f"Play command invoked by {interaction.user} in {interaction.guild_id} - URL: {url}")

    if not is_allowed_url(url):
        await interaction.response.send_message(
            "❌ Please provide a valid YouTube or SoundCloud URL.",
            ephemeral=True
        )
        return

    if not interaction.user.voice or not interaction.user.voice.channel:
        await interaction.response.send_message(
            "❌ You must be in a voice channel to play audio.",
            ephemeral=True
        )
        return

    try:
        await interaction.response.defer()
    except (discord.errors.NotFound, discord.errors.InteractionResponded):
        return

    ydl_opts = {
        'format': 'bestaudio/best',
        'noplaylist': True,
        'quiet': True,
        'no_warnings': True,
        'source_address': '0.0.0.0',
    }

    try:
        def extract_info():
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                return ydl.extract_info(url, download=False)

        info = await bot.loop.run_in_executor(None, extract_info)

        if not info:
            raise ValueError("yt_dlp returned no data.")

        if 'entries' in info and info['entries']:
            info = info['entries'][0]

        audio_url   = info.get('url')
        title       = info.get('title', 'Song')
        webpage_url = info.get('webpage_url', url)
        duration    = info.get('duration')

        if not audio_url:
            raise ValueError("No valid audio stream found.")

    except Exception as e:
        logging.error(f"Error extracting info from yt_dlp ({url}): {e}", exc_info=True)
        await interaction.followup.send(
            "❌ Could not retrieve audio from the provided URL. Please try again."
        )
        return

    song = Song(
        title=title,
        webpage_url=webpage_url,
        audio_url=audio_url,
        duration=duration,
        requester=interaction.user.display_name
    )

    guild_id = interaction.guild_id
    if guild_id not in guild_queues:
        guild_queues[guild_id] = []

    voice_client = await get_or_connect_voice(interaction)
    if voice_client is None:
        await interaction.followup.send(
            "❌ Could not connect to voice channel. Please try again."
        )
        return

    is_playing = voice_client.is_playing() or voice_client.is_paused()
    guild_queues[guild_id].append(song)

    if not is_playing:
        await play_next(guild_id, is_initial=True)

    old_msg = dashboard_messages.pop(guild_id, None)
    if old_msg:
        try:
            await old_msg.delete()
        except Exception:
            pass

    embed = create_dashboard_embed(guild_id)
    view = MusicDashboardView(guild_id)
    msg = await interaction.followup.send(embed=embed, view=view)
    dashboard_messages[guild_id] = msg


@bot.tree.command(name="q", description="Displays the playback dashboard and queue")
@app_commands.guild_only()
async def queue_q(interaction: discord.Interaction):
    await handle_queue(interaction)


@bot.tree.command(name="queue", description="Displays the playback dashboard and queue")
@app_commands.guild_only()
async def queue_cmd(interaction: discord.Interaction):
    await handle_queue(interaction)


async def handle_queue(interaction: discord.Interaction):
    guild_id = interaction.guild_id
    current = current_song.get(guild_id)
    queue = guild_queues.get(guild_id, [])

    if not current and not queue:
        await interaction.response.send_message("📭 The playback queue is empty.", ephemeral=True)
        return

    await interaction.response.defer()

    old_msg = dashboard_messages.pop(guild_id, None)
    if old_msg:
        try:
            await old_msg.delete()
        except Exception:
            pass

    embed = create_dashboard_embed(guild_id)
    view = MusicDashboardView(guild_id)
    msg = await interaction.followup.send(embed=embed, view=view)
    dashboard_messages[guild_id] = msg


@bot.tree.command(name="r", description="Resumes paused playback")
@app_commands.guild_only()
async def resume_r(interaction: discord.Interaction):
    await handle_resume(interaction)


@bot.tree.command(name="resume", description="Resumes paused playback")
@app_commands.guild_only()
async def resume_cmd(interaction: discord.Interaction):
    await handle_resume(interaction)


async def handle_resume(interaction: discord.Interaction):
    vc = interaction.guild.voice_client
    if vc and vc.is_paused():
        vc.resume()
        await interaction.response.send_message("▶️ Playback resumed.")
        await update_dashboard(interaction.guild_id)
    elif vc and vc.is_playing():
        await interaction.response.send_message("⚠️ Music is already playing.", ephemeral=True)
    else:
        await interaction.response.send_message("❌ No playback is currently paused.", ephemeral=True)


@bot.tree.command(name="s", description="Skips the current song and plays the next in queue")
@app_commands.guild_only()
async def skip_s(interaction: discord.Interaction):
    await handle_skip(interaction)


@bot.tree.command(name="skip", description="Skips the current song and plays the next in queue")
@app_commands.guild_only()
async def skip_cmd(interaction: discord.Interaction):
    await handle_skip(interaction)


async def handle_skip(interaction: discord.Interaction):
    logging.info(f"Skip command invoked by {interaction.user} in {interaction.guild_id}")
    vc = interaction.guild.voice_client

    if not vc or not (vc.is_playing() or vc.is_paused()):
        await interaction.response.send_message("❌ No song is currently playing.", ephemeral=True)
        return

    current = current_song.get(interaction.guild_id)
    current_title = current.title if current else "current song"

    vc.stop()
    await interaction.response.send_message(f"⏭️ Skipped: **{current_title}**")


@bot.tree.command(name="pause", description="Pauses the current playback")
@app_commands.guild_only()
async def pause_music(interaction: discord.Interaction):
    vc = interaction.guild.voice_client
    if vc and vc.is_playing():
        vc.pause()
        await interaction.response.send_message("⏸️ Playback paused.")
        await update_dashboard(interaction.guild_id)
    elif vc and vc.is_paused():
        await interaction.response.send_message("⚠️ Playback is already paused.", ephemeral=True)
    else:
        await interaction.response.send_message("❌ No song is currently playing.", ephemeral=True)


@bot.tree.command(name="stop", description="Stops playback, clears queue and disconnects the bot")
@app_commands.guild_only()
async def stop_music(interaction: discord.Interaction):
    logging.info(f"Command /stop invoked by {interaction.user}")
    try:
        await interaction.response.defer()
    except (discord.errors.NotFound, discord.errors.InteractionResponded):
        return

    guild_id = interaction.guild_id

    if guild_id in inactivity_timers:
        inactivity_timers[guild_id].cancel()
        del inactivity_timers[guild_id]

    if guild_id in guild_queues:
        guild_queues[guild_id].clear()
    current_song.pop(guild_id, None)

    vc = interaction.guild.voice_client

    if vc and (vc.is_playing() or vc.is_paused()):
        vc.stop()
        await asyncio.sleep(0.5)
        await vc.disconnect(force=True)
        logging.info("⏹️ Playback stopped, queue cleared, and bot disconnected.")
        await interaction.followup.send("⏹️ Playback stopped, queue cleared, and bot disconnected.")
    elif vc and vc.is_connected():
        await vc.disconnect(force=True)
        logging.info("⏹️ Bot disconnected and queue cleared.")
        await interaction.followup.send("Bot disconnected and queue cleared.", ephemeral=True)
    else:
        logging.info("Command /stop: bot was not connected.")
        await interaction.followup.send("Nothing is playing and the queue is empty.", ephemeral=True)

    await update_dashboard(guild_id)


@bot.tree.command(name="dashboard", description="Displays the interactive control dashboard in this channel")
@app_commands.guild_only()
async def dashboard_command(interaction: discord.Interaction):
    guild_id = interaction.guild_id
    await interaction.response.defer()

    old_msg = dashboard_messages.pop(guild_id, None)
    if old_msg:
        try:
            await old_msg.delete()
        except Exception:
            pass

    embed = create_dashboard_embed(guild_id)
    view = MusicDashboardView(guild_id)
    msg = await interaction.followup.send(embed=embed, view=view)
    dashboard_messages[guild_id] = msg


@bot.tree.command(name="sync", description="Forces slash commands to refresh instantly on this server")
@app_commands.guild_only()
async def sync_command(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    try:
        bot.tree.copy_global_to(guild=interaction.guild)
        synced = await bot.tree.sync(guild=interaction.guild)
        await interaction.followup.send(f"✅ Instantly synced {len(synced)} commands to this server.", ephemeral=True)
    except Exception as e:
        await interaction.followup.send(f"❌ Failed to sync: {e}", ephemeral=True)


@bot.tree.command(name="remove", description="Removes a specific song from queue by position")
@app_commands.describe(posicion="Position of the song in the queue (1, 2, ...)")
@app_commands.guild_only()
async def remove_song(interaction: discord.Interaction, posicion: int):
    guild_id = interaction.guild_id
    queue = guild_queues.get(guild_id, [])

    if not queue:
        await interaction.response.send_message("📭 No songs in the queue.", ephemeral=True)
        return

    if posicion < 1 or posicion > len(queue):
        await interaction.response.send_message(
            f"❌ Invalid position. Please enter a number between **1** and **{len(queue)}**.",
            ephemeral=True
        )
        return

    removed = queue.pop(posicion - 1)
    logging.info(f"Song removed in guild {guild_id} (pos #{posicion}): {removed.title} by {interaction.user}")

    await interaction.response.send_message(
        f"🗑️ Removed from queue (**#{posicion}**): **[{removed.title}](<{removed.webpage_url}>)** `[{format_duration(removed.duration)}]`"
    )
    await update_dashboard(guild_id)


@bot.tree.command(name="clear", description="Clears all songs from the queue")
@app_commands.guild_only()
async def clear_queue(interaction: discord.Interaction):
    guild_id = interaction.guild_id
    queue = guild_queues.get(guild_id, [])
    if queue:
        count = len(queue)
        queue.clear()
        await interaction.response.send_message(f"🗑️ Removed **{count}** song(s) from the queue.")
        await update_dashboard(guild_id)
    else:
        await interaction.response.send_message("📭 The queue is already empty.", ephemeral=True)


@bot.tree.command(name="exit", description="Disconnects the bot from voice channel and clears the queue")
@app_commands.guild_only()
async def exit_voice(interaction: discord.Interaction):
    logging.info(f"Command /exit invoked by {interaction.user}")
    try:
        await interaction.response.defer()
    except (discord.errors.NotFound, discord.errors.InteractionResponded):
        return

    guild_id = interaction.guild_id

    if guild_id in inactivity_timers:
        inactivity_timers[guild_id].cancel()
        del inactivity_timers[guild_id]

    if guild_id in guild_queues:
        guild_queues[guild_id].clear()
    current_song.pop(guild_id, None)

    if interaction.guild.voice_client:
        if interaction.guild.voice_client.is_playing() or interaction.guild.voice_client.is_paused():
            interaction.guild.voice_client.stop()
            await asyncio.sleep(0.5)
        await interaction.guild.voice_client.disconnect(force=True)
        await interaction.followup.send(f"{BOT_NAME} left the voice channel and cleared the queue.")
    else:
        await interaction.followup.send(f"{BOT_NAME} is not in any voice channel.")

    await update_dashboard(guild_id)


if __name__ == "__main__":
    bot.run(TOKEN)