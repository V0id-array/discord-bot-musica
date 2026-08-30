# DJ_Miguelet

Discord music bot. YouTube and SoundCloud streaming, queue management, and self-updating interactive dashboard.

## Requirements

- Python 3.12+
- FFmpeg
- Discord bot token (with Message Content intent enabled)

## Deployment

```bash
cp .env.example .env
# edit .env with your token
docker compose up -d --build
```

Logs: `docker compose logs -f`
Stop: `docker compose down`

### Without Docker

```bash
sudo apt-get install -y ffmpeg
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python bot_musica.py
```

## Commands

| Command | Description |
|---------|-------------|
| `/p <url>` (or `/play`) | Plays or enqueues from YouTube / SoundCloud with interactive dashboard |
| `/q` (or `/queue`) | Displays the queue with interactive management buttons |
| `/r` (or `/resume`) | Resumes paused playback |
| `/s` (or `/skip`) | Skips the current song and plays the next in queue |
| `/pause` | Pauses current playback |
| `/stop` | Stops playback, clears queue, and disconnects |
| `/dashboard` | Displays or docks the interactive playback dashboard in current channel |
| `/remove <pos>` | Removes a specific song from queue |
| `/clear` | Clears all songs from queue |
| `/exit` | Disconnects from voice channel |

## Discord Permissions

Scopes: `bot`, `applications.commands`
Bot permissions: Connect, Speak, Send Messages, Embed Links, Use Voice Activity
Intents: Message Content (enable under Privileged Gateway Intents)
