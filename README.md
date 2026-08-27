# 🎵 DJ_Miguelet - Bot de Música para Discord

Bot de música para Discord en Python con transmisión de alta calidad desde **YouTube** y **SoundCloud**, cola de reproducción continua asíncrona, control de sesión de voz seguro y soporte multi-servidor.

---

## ✨ Características

- 🎧 **Streaming Directo**: Reproduce audio de YouTube y SoundCloud sin necesidad de descargar archivos al disco.
- 📜 **Cola de Reproducción Completa (Queue)**:
  - Encolado ilimitado de canciones sin interrumpir lo que esté sonando.
  - Anuncio automático de la canción que inicia en el canal de texto.
  - Prevención de condiciones de carrera con bloqueos asíncronos (*Async Locks*).
- 🎛️ **Controles de Reproducción**: `/skip`, `/pause`, `/resume`, `/remove`, `/clear`, `/stop` y `/exit`.
- 📊 **Panel Interactivo en `/queue`**: Botones en tiempo real para saltar la canción actual (`⏭️`), vaciar la cola (`🗑️`), eliminar canciones individuales (`🗑️ #X`) o priorizar canciones para que suenen de siguientes (`⬆️ #X a Siguiente`).
- ⚡ **Auto-desconexión**: Abandona el canal tras 5 minutos de inactividad para ahorrar recursos.
- 🛡️ **Anti-Zombie / Sesiones 4006**: Limpieza y reconexión forzada para evitar desincronizaciones de voz en Discord.

---

## 📋 Comandos Slash

| Comando | Parámetro | Descripción |
| :--- | :--- | :--- |
| `/play` | `url` *(requerido)* | Reproduce o añade a la cola un enlace de YouTube o SoundCloud. |
| `/skip` | *Ninguno* | Salta la canción actual y reproduce la siguiente en la cola. |
| `/queue` | *Ninguno* | Muestra la lista de canciones en cola y la canción actual. |
| `/pause` | *Ninguno* | Pausa temporalmente la reproducción. |
| `/resume` | *Ninguno* | Reanuda la música pausada. |
| `/remove` | `posicion` *(requerido)* | Elimina una canción específica de la cola según su número (#1, #2, etc.). |
| `/clear` | *Ninguno* | Vacía todas las canciones en espera de la cola. |
| `/stop` | *Ninguno* | Detiene la música, vacía la cola y desconecta el bot. |
| `/exit` | *Ninguno* | Desconecta el bot del canal de voz. |

---

## 🚀 Despliegue con Docker (Recomendado)

### 1. Variables de entorno
Crea tu archivo `.env` a partir de la plantilla:
```bash
cp .env.example .env
```
Edita `.env` con el token de tu bot de Discord:
```dotenv
MUSICA_TOKEN=tu_token_de_discord_aqui
```

### 2. Iniciar con Docker Compose
```bash
docker compose up -d --build
```

### 3. Ver logs
```bash
docker compose logs -f
```

### 4. Detener
```bash
docker compose down
```

---

## 💻 Ejecución Local (Sin Docker)

### 1. Instalar dependencias del sistema
- **Linux (Ubuntu/Debian)**:
  ```bash
  sudo apt-get update && sudo apt-get install -y ffmpeg
  ```
- **macOS**:
  ```bash
  brew install ffmpeg
  ```

### 2. Instalar dependencias de Python
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 3. Ejecutar
```bash
python bot_musica.py
```

---

## ⚙️ Permisos Requeridos en Discord Developer Portal

- **Privileged Gateway Intents**: `Message Content Intent` (activado).
- **OAuth2 Scopes**: `bot`, `applications.commands`.
- **Bot Permissions**: `Connect`, `Speak`, `Send Messages`, `Embed Links`, `Use Voice Activity`.
