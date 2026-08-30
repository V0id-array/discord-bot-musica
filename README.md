# DJ_Miguelet

Bot de musica para Discord. Streaming de YouTube y SoundCloud, cola de reproduccion, dashboard interactivo auto-actualizable y botones de gestion.

## Requisitos

- Python 3.12+
- FFmpeg
- Token de bot de Discord (intent Message Content activado)

## Despliegue

```bash
cp .env.example .env
# editar .env con tu token
docker compose up -d --build
```

Logs: `docker compose logs -f`
Parar: `docker compose down`

### Sin Docker

```bash
sudo apt-get install -y ffmpeg
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python bot_musica.py
```

## Comandos

| Comando | Que hace |
|---------|----------|
| `/play <url>` | Reproduce o encola desde YouTube / SoundCloud |
| `/dashboard` | Muestra o fija el panel interactivo en el canal actual |
| `/skip` | Siguiente cancion |
| `/queue` | Muestra la cola con botones para gestionar |
| `/pause` / `/resume` | Pausa y reanuda |
| `/remove <pos>` | Quita una cancion de la cola |
| `/clear` | Vacia la cola |
| `/stop` | Para todo, vacia cola, desconecta |
| `/exit` | Desconecta del canal de voz |

## Permisos en Discord

Scopes: `bot`, `applications.commands`
Permisos del bot: Connect, Speak, Send Messages, Embed Links, Use Voice Activity
Intents: Message Content (activar en Privileged Gateway Intents)
