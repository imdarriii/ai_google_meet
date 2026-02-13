# AI Google Meet Agent

AI-bot that joins Google Meet calls as a real participant — listens, speaks, and writes in chat.

## How It Works

```
Google Meet
    |
Recall AI (joins the call, streams audio via WebSocket)
    |
ngrok (tunnels webhooks to your local machine)
    |
OpenAI Realtime API (speech-to-speech, gpt-realtime-mini)
    |
Bot responds with voice + chat message in Google Meet
```

The bot uses [Recall AI](https://recall.ai) to join Google Meet and stream audio. Audio is sent to [OpenAI Realtime API](https://platform.openai.com/docs/guides/realtime) for real-time voice conversation. The bot speaks back through Recall's output audio and also writes responses in the meeting chat.

## Features

- Real-time voice conversation (hear & speak)
- Chat messages alongside voice responses
- Voice commands: **start/stop recording**, **leave the call**
- Recordings saved in Recall AI cloud with download link
- Auto-reconnect for OpenAI WebSocket
- Echo prevention (bot doesn't respond to its own audio)

## Requirements

- Python 3.12+
- [Recall AI](https://recall.ai) account + API key
- [OpenAI](https://platform.openai.com) API key (with Realtime API access)
- [ngrok](https://ngrok.com) account + authtoken (free tier works)
- ffmpeg (installed automatically via `imageio-ffmpeg`)

## Setup

1. **Clone the repo**

```bash
git clone https://github.com/imdarriii/ai_google_meet.git
cd ai_google_meet
```

2. **Create virtual environment**

```bash
python -m venv .venv

# Windows
.venv\Scripts\activate

# macOS/Linux
source .venv/bin/activate
```

3. **Install dependencies**

```bash
pip install -e .
```

4. **Configure environment variables**

```bash
cp .env.example .env
```

Edit `.env` and fill in your API keys:

```env
RECALL_API_KEY=your-recall-api-key
OPENAI_API_KEY=your-openai-api-key
NGROK_AUTHTOKEN=your-ngrok-authtoken
```

## Usage

Run the bot with a Google Meet link:

```bash
python -m meet_agent.agent "https://meet.google.com/xxx-xxxx-xxx"
```

The bot will:
1. Start an ngrok tunnel automatically
2. Create a Recall bot and send it to your meeting
3. Wait for you to **admit the bot** in Google Meet
4. Start listening and responding

## Voice Commands

| Command | What it does |
|---|---|
| "Start recording" | Starts recording the meeting |
| "Stop recording" | Stops recording (saved in Recall AI cloud) |
| "Leave the call" / "Goodbye" | Bot says goodbye and exits |

Commands work in English and Russian.

## Project Structure

```
src/meet_agent/
    agent.py          # Main agent — ties everything together
    pipeline.py       # OpenAI Realtime API connection
    config.py         # Settings from .env
    transport/
        client.py     # Recall AI REST API client
        models.py     # Pydantic models for Recall API
        session.py    # WebSocket session manager
        webhook.py    # FastAPI webhook server
        audio_stream.py  # Audio WebSocket handler
```

## License

MIT
