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
dashboard_channels: dict[int, discord.abc.Messageable] = {}


def get_guild_lock(guild_id: int) -> asyncio.Lock:
    if guild_id not in guild_locks:
        guild_locks[guild_id] = asyncio.Lock()
    return guild_locks[guild_id]


def format_duration(seconds: int | float | None) -> str:
    if not seconds:
        return "Desconocido / Directo"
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
    current = current_song.get(guild_id)
    queue = guild_queues.get(guild_id, [])
    vc = guild.voice_client if guild else None

    if vc and vc.is_paused():
        status_text = "⏸️ Pausado"
        color = discord.Color.gold()
    elif vc and vc.is_playing() and current:
        status_text = "▶️ Reproduciendo"
        color = discord.Color.green()
    elif current:
        status_text = "🔄 Procesando"
        color = discord.Color.blue()
    else:
        status_text = "⏹️ Detenido"
        color = discord.Color.dark_grey()

    embed = discord.Embed(
        title="🎵 Panel de Control",
        color=color
    )

    embed.add_field(name="Estado", value=f"**{status_text}**", inline=True)

    if current:
        safe_title = current.title[:60] + "..." if len(current.title) > 60 else current.title
        embed.add_field(
            name="🎶 Canción actual",
            value=f"**[{safe_title}](<{current.webpage_url}>)**",
            inline=False
        )
        embed.add_field(
            name="⏱️ Duración",
            value=format_duration(current.duration),
            inline=True
        )
        embed.add_field(
            name="👤 Pedida por",
            value=current.requester,
            inline=True
        )
    else:
        embed.description = "No hay canciones en reproducción. Usa `/play` para añadir música."

    if queue:
        next_song = queue[0]
        next_title = next_song.title[:50] + "..." if len(next_song.title) > 50 else next_song.title
        extra = f" *(+{len(queue)-1} más en cola)*" if len(queue) > 1 else ""
        embed.add_field(
            name=f"📋 Siguiente en cola ({len(queue)} en total)",
            value=f"**[{next_title}](<{next_song.webpage_url}>)** `[{format_duration(next_song.duration)}]`{extra}",
            inline=False
        )
    elif current:
        embed.add_field(
            name="📋 Siguiente en cola",
            value="*La cola está vacía.*",
            inline=False
        )

    embed.set_footer(text="Usa los botones para controlar el reproductor")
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

        is_playing = vc.is_playing() if vc else False
        is_paused = vc.is_paused() if vc else False
        is_connected = vc.is_connected() if vc else False

        if is_paused:
            play_pause_btn = discord.ui.Button(
                style=discord.ButtonStyle.success,
                label="Reanudar",
                emoji="▶️",
                custom_id=f"dash_resume:{self.guild_id}",
                row=0
            )
            play_pause_btn.callback = self.resume_callback
            self.add_item(play_pause_btn)
        else:
            play_pause_btn = discord.ui.Button(
                style=discord.ButtonStyle.secondary,
                label="Pausar",
                emoji="⏸️",
                custom_id=f"dash_pause:{self.guild_id}",
                disabled=not (is_playing and current),
                row=0
            )
            play_pause_btn.callback = self.pause_callback
            self.add_item(play_pause_btn)

        skip_btn = discord.ui.Button(
            style=discord.ButtonStyle.primary,
            label="Saltar",
            emoji="⏭️",
            custom_id=f"dash_skip:{self.guild_id}",
            disabled=not (is_connected and (is_playing or is_paused or queue)),
            row=0
        )
        skip_btn.callback = self.skip_callback
        self.add_item(skip_btn)

        stop_btn = discord.ui.Button(
            style=discord.ButtonStyle.danger,
            label="Detener",
            emoji="⏹️",
            custom_id=f"dash_stop:{self.guild_id}",
            disabled=not is_connected,
            row=0
        )
        stop_btn.callback = self.stop_callback
        self.add_item(stop_btn)

        queue_btn = discord.ui.Button(
            style=discord.ButtonStyle.secondary,
            label="Ver Cola",
            emoji="📜",
            custom_id=f"dash_queue:{self.guild_id}",
            row=1
        )
        queue_btn.callback = self.queue_callback
        self.add_item(queue_btn)

        clear_btn = discord.ui.Button(
            style=discord.ButtonStyle.secondary,
            label="Vaciar Cola",
            emoji="🗑️",
            custom_id=f"dash_clear:{self.guild_id}",
            disabled=not bool(queue),
            row=1
        )
        clear_btn.callback = self.clear_callback
        self.add_item(clear_btn)

    async def pause_callback(self, interaction: discord.Interaction):
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ Debes estar en un canal de voz.", ephemeral=True)
            return

        vc = interaction.guild.voice_client
        if vc and vc.is_playing():
            vc.pause()
            await interaction.response.defer()
            await update_dashboard(self.guild_id)
        elif vc and vc.is_paused():
            await interaction.response.send_message("⚠️ La reproducción ya está pausada.", ephemeral=True)
        else:
            await interaction.response.send_message("❌ No hay audio reproduciéndose.", ephemeral=True)

    async def resume_callback(self, interaction: discord.Interaction):
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ Debes estar en un canal de voz.", ephemeral=True)
            return

        vc = interaction.guild.voice_client
        if vc and vc.is_paused():
            vc.resume()
            await interaction.response.defer()
            await update_dashboard(self.guild_id)
        elif vc and vc.is_playing():
            await interaction.response.send_message("⚠️ La música ya se está reproduciendo.", ephemeral=True)
        else:
            await interaction.response.send_message("❌ No hay ninguna reproducción pausada.", ephemeral=True)

    async def skip_callback(self, interaction: discord.Interaction):
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ Debes estar en un canal de voz.", ephemeral=True)
            return

        vc = interaction.guild.voice_client
        if not vc or not (vc.is_playing() or vc.is_paused()):
            await interaction.response.send_message("❌ No hay ninguna canción reproduciéndose.", ephemeral=True)
            return

        current = current_song.get(self.guild_id)
        current_title = current.title if current else "canción actual"
        vc.stop()
        await interaction.response.send_message(f"⏭️ Se ha saltado: **{current_title}**", ephemeral=True)

    async def stop_callback(self, interaction: discord.Interaction):
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ Debes estar en un canal de voz.", ephemeral=True)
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

        await interaction.response.send_message("⏹️ Reproducción detenida y cola vaciada.", ephemeral=True)
        await update_dashboard(self.guild_id)

    async def queue_callback(self, interaction: discord.Interaction):
        embed = create_queue_embed(interaction.guild, self.guild_id)
        view = QueueView(self.guild_id)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    async def clear_callback(self, interaction: discord.Interaction):
        if not interaction.user.voice or not interaction.user.voice.channel:
            await interaction.response.send_message("❌ Debes estar en un canal de voz.", ephemeral=True)
            return

        queue = guild_queues.get(self.guild_id, [])
        if queue:
            count = len(queue)
            queue.clear()
            await interaction.response.send_message(f"🗑️ Se han eliminado **{count}** canción(es) de la cola.", ephemeral=True)
            await update_dashboard(self.guild_id)
        else:
            await interaction.response.send_message("📭 La cola ya está vacía.", ephemeral=True)


async def update_dashboard(guild_id: int, channel: discord.abc.Messageable | None = None):
    if channel:
        dashboard_channels[guild_id] = channel

    target_channel = channel or dashboard_channels.get(guild_id)
    embed = create_dashboard_embed(guild_id)
    view = MusicDashboardView(guild_id)

    msg = dashboard_messages.get(guild_id)

    if msg:
        try:
            await msg.edit(embed=embed, view=view)
            return
        except (discord.NotFound, discord.HTTPException):
            dashboard_messages.pop(guild_id, None)
            msg = None

    if not msg and target_channel:
        try:
            new_msg = await target_channel.send(embed=embed, view=view)
            dashboard_messages[guild_id] = new_msg
        except Exception as e:
            logging.error(f"Error enviando nuevo dashboard en guild {guild_id}: {e}")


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
            logging.info("Limpiando voice_client desconectado antes de reconectar.")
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
        logging.error("Timeout conectando al canal de voz.")
        stale_vc = interaction.guild.voice_client
        if stale_vc:
            try:
                await stale_vc.disconnect(force=True)
            except Exception:
                pass
        return None
    except Exception as e:
        logging.error(f"Error en voice_channel.connect: {e}")
        return None


async def disconnect_after_inactivity(voice_client: discord.VoiceClient, guild_id: int):
    try:
        await asyncio.sleep(INACTIVITY_TIMEOUT)
        if voice_client and voice_client.is_connected() and not voice_client.is_playing() and not voice_client.is_paused():
            guild_queues.pop(guild_id, None)
            current_song.pop(guild_id, None)
            await voice_client.disconnect(force=True)
            logging.info(f"{BOT_NAME} desconectado por inactividad en servidor {guild_id}")
            await update_dashboard(guild_id)
    except asyncio.CancelledError:
        pass
    finally:
        current_task = asyncio.current_task()
        if inactivity_timers.get(guild_id) == current_task:
            del inactivity_timers[guild_id]


async def play_next(guild_id: int, channel: discord.abc.Messageable | None = None, is_initial: bool = False):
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
            await update_dashboard(guild_id, channel=channel)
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
                logging.error(f'Error reproduciendo stream ({song.title}): {error}')
            coro = play_next(guild_id, channel=channel, is_initial=False)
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
            await update_dashboard(guild_id, channel=channel)

        except Exception as e:
            logging.error(f"Error al iniciar reproducción de {song.title}: {e}", exc_info=True)
            if channel:
                try:
                    await channel.send(f"❌ Error al reproducir **{song.title}**. Saltando a la siguiente...")
                except Exception:
                    pass
            bot.loop.create_task(play_next(guild_id, channel=channel, is_initial=False))


@bot.event
async def on_ready():
    logging.info(f'{BOT_NAME} conectado como {bot.user}')
    try:
        synced = await bot.tree.sync()
        logging.info(f"Sincronizados {len(synced)} comando(s)")
    except Exception as e:
        logging.error(f"Error sincronizando comandos: {e}")


@bot.tree.command(name="play", description="Reproduce o añade a la cola un vídeo de YouTube o SoundCloud")
@app_commands.describe(url="URL de YouTube o SoundCloud a reproducir")
@app_commands.guild_only()
async def play_yt(interaction: discord.Interaction, url: str):
    logging.info(f"Comando /play invocado por {interaction.user} en {interaction.guild_id} - URL: {url}")

    if not is_allowed_url(url):
        await interaction.response.send_message(
            "❌ Proporciona una URL válida de YouTube o SoundCloud.",
            ephemeral=True
        )
        return

    if not interaction.user.voice or not interaction.user.voice.channel:
        await interaction.response.send_message(
            "❌ Debes estar en un canal de voz para reproducir audio.",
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
            raise ValueError("yt_dlp no devolvió información.")

        if 'entries' in info and info['entries']:
            info = info['entries'][0]

        audio_url   = info.get('url')
        title       = info.get('title', 'Canción')
        webpage_url = info.get('webpage_url', url)
        duration    = info.get('duration')

        if not audio_url:
            raise ValueError("No se encontró stream de audio válido.")

    except Exception as e:
        logging.error(f"Error extrayendo info de yt_dlp ({url}): {e}", exc_info=True)
        await interaction.followup.send(
            "❌ No se pudo obtener el audio desde la URL indicada. Inténtalo de nuevo."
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
            "❌ No se pudo conectar al canal de voz. Inténtalo de nuevo."
        )
        return

    is_playing = voice_client.is_playing() or voice_client.is_paused()
    guild_queues[guild_id].append(song)
    dashboard_channels[guild_id] = interaction.channel

    if is_playing:
        pos = len(guild_queues[guild_id])
        await interaction.followup.send(
            f"➕ **Añadido a la cola (Posición #{pos}):** **[{song.title}](<{song.webpage_url}>)** `[{format_duration(song.duration)}]`"
        )
        await update_dashboard(guild_id, channel=interaction.channel)
    else:
        await interaction.followup.send(
            f"🎵 **Reproduciendo ahora:** **[{song.title}](<{song.webpage_url}>)** `[{format_duration(song.duration)}]`"
        )
        await play_next(guild_id, channel=interaction.channel, is_initial=True)


@bot.tree.command(name="dashboard", description="Muestra o actualiza el panel de control de música en este canal")
@app_commands.guild_only()
async def dashboard_command(interaction: discord.Interaction):
    guild_id = interaction.guild_id
    dashboard_channels[guild_id] = interaction.channel

    # eliminar mensaje anterior para reenviarlo en este canal si ya existia
    old_msg = dashboard_messages.pop(guild_id, None)
    if old_msg:
        try:
            await old_msg.delete()
        except Exception:
            pass

    embed = create_dashboard_embed(guild_id)
    view = MusicDashboardView(guild_id)
    new_msg = await interaction.channel.send(embed=embed, view=view)
    dashboard_messages[guild_id] = new_msg

    await interaction.response.send_message("✅ Panel de control fijado en este canal.", ephemeral=True)


@bot.tree.command(name="skip", description="Salta la canción actual y pasa a la siguiente en la cola")
@app_commands.guild_only()
async def skip_music(interaction: discord.Interaction):
    logging.info(f"Comando /skip invocado por {interaction.user} en {interaction.guild_id}")
    vc = interaction.guild.voice_client

    if not vc or not (vc.is_playing() or vc.is_paused()):
        await interaction.response.send_message("❌ No hay ninguna canción reproduciéndose en este momento.", ephemeral=True)
        return

    current = current_song.get(interaction.guild_id)
    current_title = current.title if current else "canción actual"

    vc.stop()
    await interaction.response.send_message(f"⏭️ Se ha saltado: **{current_title}**")


def create_queue_embed(guild: discord.Guild, guild_id: int) -> discord.Embed:
    current = current_song.get(guild_id)
    queue = guild_queues.get(guild_id, [])

    if not current and not queue:
        embed = discord.Embed(
            title=f"📜 Cola de reproducción - {guild.name}",
            description="📭 La cola de reproducción está vacía.",
            color=discord.Color.blurple()
        )
        return embed

    embed = discord.Embed(
        title=f"📜 Cola de reproducción - {guild.name}",
        color=discord.Color.blurple()
    )

    if current:
        safe_title = current.title[:60] + "..." if len(current.title) > 60 else current.title
        embed.add_field(
            name="🎶 Sonando ahora",
            value=f"**[{safe_title}](<{current.webpage_url}>)** `[{format_duration(current.duration)}]`\n*Pedida por:* **{current.requester}**",
            inline=False
        )

    if queue:
        queue_text = []
        for idx, s in enumerate(queue[:10], start=1):
            s_title = s.title[:50] + "..." if len(s.title) > 50 else s.title
            queue_text.append(
                f"**#{idx}.** [{s_title}](<{s.webpage_url}>) `[{format_duration(s.duration)}]` *(por {s.requester})*"
            )

        if len(queue) > 10:
            queue_text.append(f"\n*... y {len(queue) - 10} canción(es) más.*")

        embed.add_field(
            name=f"Próximas canciones ({len(queue)} en total)",
            value="\n".join(queue_text),
            inline=False
        )
    else:
        embed.add_field(
            name="Próximas canciones",
            value="*No hay más canciones en la cola.*",
            inline=False
        )

    return embed


class QueueView(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=180)
        self.guild_id = guild_id
        self.message: discord.Message | None = None
        self.refresh_buttons()

    def refresh_buttons(self):
        self.clear_items()
        queue = guild_queues.get(self.guild_id, [])
        current = current_song.get(self.guild_id)

        if current:
            skip_btn = discord.ui.Button(
                style=discord.ButtonStyle.primary,
                label="⏭️ Saltar Actual",
                custom_id="btn_skip_song",
                row=0
            )
            skip_btn.callback = self.skip_callback
            self.add_item(skip_btn)

        if queue:
            clear_btn = discord.ui.Button(
                style=discord.ButtonStyle.secondary,
                label="🗑️ Vaciar Cola",
                custom_id="btn_clear_queue",
                row=0
            )
            clear_btn.callback = self.clear_callback
            self.add_item(clear_btn)

        for idx in range(min(len(queue), 5)):
            btn = discord.ui.Button(
                style=discord.ButtonStyle.danger,
                label=f"🗑️ #{idx + 1}",
                custom_id=f"btn_remove_{idx}",
                row=1
            )
            btn.callback = self.make_remove_callback(idx)
            self.add_item(btn)

        for idx in range(1, min(len(queue), 5)):
            move_btn = discord.ui.Button(
                style=discord.ButtonStyle.success,
                label=f"⬆️ #{idx + 1} a Siguiente",
                custom_id=f"btn_move_next_{idx}",
                row=2
            )
            move_btn.callback = self.make_move_next_callback(idx)
            self.add_item(move_btn)

    async def skip_callback(self, interaction: discord.Interaction):
        vc = interaction.guild.voice_client
        if not vc or not (vc.is_playing() or vc.is_paused()):
            await interaction.response.send_message("❌ No hay ninguna canción reproduciéndose.", ephemeral=True)
            return

        current = current_song.get(self.guild_id)
        current_title = current.title if current else "canción actual"

        vc.stop()
        await asyncio.sleep(0.3)

        embed = create_queue_embed(interaction.guild, self.guild_id)
        self.refresh_buttons()

        active_view = self if (current_song.get(self.guild_id) or guild_queues.get(self.guild_id)) else None
        await interaction.response.edit_message(embed=embed, view=active_view)
        await interaction.followup.send(f"⏭️ Se ha saltado: **{current_title}**", ephemeral=True)
        await update_dashboard(self.guild_id)

    def make_remove_callback(self, index: int):
        async def callback(interaction: discord.Interaction):
            queue = guild_queues.get(self.guild_id, [])
            if index >= len(queue):
                await interaction.response.send_message("❌ Esta canción ya no está en la cola.", ephemeral=True)
                return

            removed = queue.pop(index)
            logging.info(f"Canción eliminada vía botón en servidor {self.guild_id} (#{index + 1}): {removed.title} por {interaction.user}")

            embed = create_queue_embed(interaction.guild, self.guild_id)
            self.refresh_buttons()

            active_view = self if (current_song.get(self.guild_id) or guild_queues.get(self.guild_id)) else None
            await interaction.response.edit_message(embed=embed, view=active_view)
            await interaction.followup.send(
                f"🗑️ Se ha eliminado de la cola (**#{index + 1}**): **[{removed.title}](<{removed.webpage_url}>)**",
                ephemeral=True
            )
            await update_dashboard(self.guild_id)
        return callback

    def make_move_next_callback(self, index: int):
        async def callback(interaction: discord.Interaction):
            queue = guild_queues.get(self.guild_id, [])
            if index >= len(queue):
                await interaction.response.send_message("❌ Esta canción ya no está en la cola.", ephemeral=True)
                return

            moved_song = queue.pop(index)
            queue.insert(0, moved_song)
            logging.info(f"Canción movida a posición #1 vía botón en servidor {self.guild_id}: {moved_song.title} por {interaction.user}")

            embed = create_queue_embed(interaction.guild, self.guild_id)
            self.refresh_buttons()

            await interaction.response.edit_message(embed=embed, view=self)
            await interaction.followup.send(
                f"⬆️ **[{moved_song.title}](<{moved_song.webpage_url}>)** ahora es la **#1 (Siguiente en sonar)**.",
                ephemeral=True
            )
            await update_dashboard(self.guild_id)
        return callback

    async def clear_callback(self, interaction: discord.Interaction):
        queue = guild_queues.get(self.guild_id, [])
        if queue:
            count = len(queue)
            queue.clear()
            embed = create_queue_embed(interaction.guild, self.guild_id)
            self.refresh_buttons()

            active_view = self if current_song.get(self.guild_id) else None
            await interaction.response.edit_message(embed=embed, view=active_view)
            await interaction.followup.send(f"🗑️ Se han eliminado **{count}** canción(es) de la cola.", ephemeral=True)
            await update_dashboard(self.guild_id)
        else:
            await interaction.response.send_message("📭 La cola ya está vacía.", ephemeral=True)

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except Exception:
                pass


@bot.tree.command(name="queue", description="Muestra la lista de canciones en la cola con botones interactivos")
@app_commands.guild_only()
async def queue_list(interaction: discord.Interaction):
    guild_id = interaction.guild_id
    current = current_song.get(guild_id)
    queue = guild_queues.get(guild_id, [])

    if not current and not queue:
        await interaction.response.send_message("📭 La cola de reproducción está vacía.", ephemeral=True)
        return

    embed = create_queue_embed(interaction.guild, guild_id)
    view = QueueView(guild_id)

    await interaction.response.send_message(embed=embed, view=view)
    view.message = await interaction.original_response()


@bot.tree.command(name="pause", description="Pausa la reproducción actual")
@app_commands.guild_only()
async def pause_music(interaction: discord.Interaction):
    vc = interaction.guild.voice_client
    if vc and vc.is_playing():
        vc.pause()
        await interaction.response.send_message("⏸️ Reproducción pausada.")
        await update_dashboard(interaction.guild_id)
    elif vc and vc.is_paused():
        await interaction.response.send_message("⚠️ La reproducción ya está pausada.", ephemeral=True)
    else:
        await interaction.response.send_message("❌ No hay ninguna canción reproduciéndose.", ephemeral=True)


@bot.tree.command(name="resume", description="Reanuda la reproducción pausada")
@app_commands.guild_only()
async def resume_music(interaction: discord.Interaction):
    vc = interaction.guild.voice_client
    if vc and vc.is_paused():
        vc.resume()
        await interaction.response.send_message("▶️ Reproducción reanudada.")
        await update_dashboard(interaction.guild_id)
    elif vc and vc.is_playing():
        await interaction.response.send_message("⚠️ La música ya se está reproduciendo.", ephemeral=True)
    else:
        await interaction.response.send_message("❌ No hay ninguna reproducción pausada.", ephemeral=True)


@bot.tree.command(name="remove", description="Elimina una canción específica de la cola según su número de posición")
@app_commands.describe(posicion="Número de posición de la canción en la cola (1, 2, ...)")
@app_commands.guild_only()
async def remove_song(interaction: discord.Interaction, posicion: int):
    guild_id = interaction.guild_id
    queue = guild_queues.get(guild_id, [])

    if not queue:
        await interaction.response.send_message("📭 No hay canciones en espera en la cola.", ephemeral=True)
        return

    if posicion < 1 or posicion > len(queue):
        await interaction.response.send_message(
            f"❌ Posición inválida. Por favor, introduce un número entre **1** y **{len(queue)}** (revisa la lista con `/queue`).",
            ephemeral=True
        )
        return

    removed = queue.pop(posicion - 1)
    logging.info(f"Canción eliminada de la cola en servidor {guild_id} (pos #{posicion}): {removed.title} por {interaction.user}")

    await interaction.response.send_message(
        f"🗑️ Se ha eliminado de la cola (**#{posicion}**): **[{removed.title}](<{removed.webpage_url}>)** `[{format_duration(removed.duration)}]`"
    )
    await update_dashboard(guild_id)


@bot.tree.command(name="clear", description="Vacía la cola de canciones pendientes")
@app_commands.guild_only()
async def clear_queue(interaction: discord.Interaction):
    guild_id = interaction.guild_id
    queue = guild_queues.get(guild_id, [])
    if queue:
        count = len(queue)
        queue.clear()
        await interaction.response.send_message(f"🗑️ Se han eliminado **{count}** canción(es) de la cola.")
        await update_dashboard(guild_id)
    else:
        await interaction.response.send_message("📭 La cola ya está vacía.", ephemeral=True)


@bot.tree.command(name="stop", description="Detiene la reproducción, vacía la cola y desconecta el bot")
@app_commands.guild_only()
async def stop_music(interaction: discord.Interaction):
    logging.info(f"Comando stop invocado por {interaction.user}")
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
        # pausa corta para que ffmpeg cierre el proceso antes del disconnect
        await asyncio.sleep(0.5)
        await vc.disconnect(force=True)
        logging.info("⏹️ Reproducción detenida, cola vaciada y bot desconectado.")
        await interaction.followup.send("⏹️ Reproducción detenida, cola vaciada y bot desconectado.")
    elif vc and vc.is_connected():
        await vc.disconnect(force=True)
        logging.info("⏹️ Bot desconectado y cola limpiada.")
        await interaction.followup.send("Bot desconectado y cola vaciada.", ephemeral=True)
    else:
        logging.info("Comando stop: bot no estaba en ningún canal.")
        await interaction.followup.send("No hay nada reproduciéndose y la cola está vacía.", ephemeral=True)

    await update_dashboard(guild_id)


@bot.tree.command(name="exit", description="Desconecta el bot del canal de voz y vacía la cola")
@app_commands.guild_only()
async def exit_voice(interaction: discord.Interaction):
    logging.info(f"Comando exit invocado por {interaction.user}")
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
        await interaction.followup.send(f"{BOT_NAME} ha salido del canal de voz y se ha vaciado la cola.")
    else:
        await interaction.followup.send(f"{BOT_NAME} no está en ningún canal de voz.")

    await update_dashboard(guild_id)


if __name__ == "__main__":
    bot.run(TOKEN)