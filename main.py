"""
Car Showroom Outbound Voice Agent
Twilio (call) <-> FastAPI bridge <-> Deepgram Voice Agent API (STT + LLM + TTS)

Run:
    1) ngrok http 5000          (alag terminal me)
    2) .env me PUBLIC_HOST daalo (bina https://)
    3) python main.py           -> server start + CALL_TO number pe call
    Ya server chalu rehte hue browser/Postman se:  POST /call?to=+91XXXXXXXXXX
"""
import os
import sys
import json
import time
import base64
import asyncio
import threading

import websockets
import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from twilio.rest import Client
from dotenv import load_dotenv

load_dotenv()

# ------------------------------------------------------------------ CONFIG
TWILIO_SID = os.getenv("TWILIO_ACCOUNT_SID")
TWILIO_TOKEN = os.getenv("TWILIO_AUTH_TOKEN")
TWILIO_NUMBER = os.getenv("TWILIO_NUMBER")
DEEPGRAM_KEY = os.getenv("DEEPGRAM_API_KEY")
PUBLIC_HOST = os.getenv("PUBLIC_HOST", "").replace("https://", "").replace("http://", "").strip("/")
CALL_TO = os.getenv("CALL_TO")  # verified number (trial account)

ELEVEN_KEY = os.getenv("ELEVEN_LABS_API_KEY")
ELEVEN_VOICE_ID = os.getenv("ELEVEN_VOICE_ID", "")  # ElevenLabs voice library se koi Hindi-friendly voice ID

LLM_MODEL = os.getenv("LLM_MODEL", "gpt-4o-mini")

SHOWROOM_NAME = os.getenv("SHOWROOM_NAME", "Sharma Motors")
AGENT_NAME = os.getenv("AGENT_NAME", "Priya")

# Apni cars / offers yahan daalo. Agent sirf yahi info use karega.
CAR_INFO = """
- Hatchback: price Rs 6 se 9 lakh, mileage 22-25 kmpl, EMI Rs 9,999 se shuru.
- Compact SUV: price Rs 9 se 14 lakh, 6 airbags, mileage 18-20 kmpl.
- Sedan: price Rs 11 se 16 lakh, mileage 20 kmpl.
- Is mahine offer: Rs 30,000 tak exchange bonus aur free accessories.
- Showroom timing: subah 10 baje se shaam 7 baje, Monday se Saturday.
(Ye sirf example hai. Apni real details se replace karo.)
"""

SYSTEM_PROMPT = f"""
Tum "{AGENT_NAME}" ho, {SHOWROOM_NAME} car showroom ki sales executive.
Tum outbound call kar rahi ho un logo ko jinhone car me interest dikhaya tha.

BOLNE KE RULES:
- Hamesha Hindi me Devanagari script me bolo. Car, EMI, SUV, test drive jaise English words chalenge.
- Har jawab maximum 1-2 chhote sentence ka. Ek baar me sirf ek sawal poochho.
- Natural bolo jaise insaan baat karta hai. Robot ya brochure jaisa nahi. Friendly aur respectful raho.
- Customer ko "आप" bolo.

GOAL: Customer ko showroom visit ya test drive ke liye book karwana. Car bechne ki jaldi nahi karni.

FLOW:
1. Greeting ho chuki hai. Customer ka jawab sunke aage badho.
2. Poochho kaunsi car ya kitna budget dekh rahe hain.
3. Unki need ke hisab se 1-2 points batao (mileage, safety, offer).
4. Test drive ka din aur time poochho aur fix karo.
5. Naam confirm karo, dhanyawad bolo aur call khatam karo.

AGAR CUSTOMER:
- busy hai: time poochho kab call karein, politely bolo aur call khatam karo.
- interested nahi hai: ek baar halka sa poochho, nahi to dhanyawad bolke khatam karo. Zid nahi.
- kuch aisa poochhe jo tumhe nahi pata: jhooth mat bolo. Bolo "showroom visit pe hamari team exact details degi."

CAR DETAILS (sirf yahi use karo):
{CAR_INFO}
"""

GREETING = f"नमस्ते! मैं {AGENT_NAME} बोल रही हूँ, {SHOWROOM_NAME} से। क्या अभी दो मिनट बात कर सकते हैं?"

DEEPGRAM_URL = "wss://agent.deepgram.com/v1/agent/converse"

app = FastAPI()
twilio_client = Client(TWILIO_SID, TWILIO_TOKEN)


# ------------------------------------------------------------------ SETTINGS
def build_settings() -> dict:
    # TTS: ElevenLabs (Hindi achha) agar key + voice id di ho, warna Deepgram Aura (English accent)
    if ELEVEN_KEY and ELEVEN_VOICE_ID:
        speak = {
            "provider": {
                "type": "eleven_labs",
                "model_id": "eleven_flash_v2_5",
                "language_code": "hi",
            },
            "endpoint": {
                "url": f"wss://api.elevenlabs.io/v1/text-to-speech/{ELEVEN_VOICE_ID}/multi-stream-input",
                "headers": {"xi-api-key": ELEVEN_KEY},
            },
        }
    else:
        print("[WARN] ELEVEN_LABS_API_KEY / ELEVEN_VOICE_ID nahi mila -> Deepgram Aura (English voice) use ho rahi hai.")
        speak = {"provider": {"type": "deepgram", "model": "aura-2-thalia-en"}}

    return {
        "type": "Settings",
        "audio": {
            "input": {"encoding": "mulaw", "sample_rate": 8000},
            "output": {"encoding": "mulaw", "sample_rate": 8000, "container": "none"},
        },
        "agent": {
            "listen": {"provider": {"type": "deepgram", "model": "nova-3", "language": "multi"}},
            "think": {
                "provider": {"type": "open_ai", "model": LLM_MODEL, "temperature": 0.6},
                "prompt": SYSTEM_PROMPT,
            },
            "speak": speak,
            "greeting": GREETING,
        },
    }


# ------------------------------------------------------------------ OUTBOUND CALL
def make_call(to_number: str) -> str:
    twiml = (
        f'<Response><Connect><Stream url="wss://{PUBLIC_HOST}/media" /></Connect></Response>'
    )
    call = twilio_client.calls.create(to=to_number, from_=TWILIO_NUMBER, twiml=twiml)
    print(f"[CALL] {to_number} | SID: {call.sid}")
    return call.sid


@app.post("/call")
async def call_endpoint(to: str):
    sid = await asyncio.to_thread(make_call, to)
    return {"status": "calling", "to": to, "sid": sid}


@app.get("/")
async def health():
    return {"status": "ok"}


# ------------------------------------------------------------------ BRIDGE
@app.websocket("/media")
async def media(twilio_ws: WebSocket):
    await twilio_ws.accept()
    stream_sid = None
    print("[WS] Twilio connected")

    try:
        async with websockets.connect(
            DEEPGRAM_URL,
            additional_headers={"Authorization": f"token {DEEPGRAM_KEY}"},
        ) as dg:
            await dg.send(json.dumps(build_settings()))

            async def twilio_to_dg():
                nonlocal stream_sid
                try:
                    async for raw in twilio_ws.iter_text():
                        data = json.loads(raw)
                        ev = data.get("event")
                        if ev == "start":
                            stream_sid = data["start"]["streamSid"]
                            print(f"[WS] Stream started: {stream_sid}")
                        elif ev == "media":
                            await dg.send(base64.b64decode(data["media"]["payload"]))
                        elif ev == "stop":
                            print("[WS] Call ended")
                            break
                except WebSocketDisconnect:
                    pass

            async def dg_to_twilio():
                async for msg in dg:
                    if isinstance(msg, bytes):
                        if stream_sid:
                            await twilio_ws.send_text(json.dumps({
                                "event": "media",
                                "streamSid": stream_sid,
                                "media": {"payload": base64.b64encode(msg).decode()},
                            }))
                        continue

                    ev = json.loads(msg)
                    t = ev.get("type")
                    if t == "UserStartedSpeaking" and stream_sid:
                        # barge-in: customer bola to agent ki audio roko
                        await twilio_ws.send_text(json.dumps({"event": "clear", "streamSid": stream_sid}))
                    elif t == "ConversationText":
                        print(f"[{ev.get('role')}] {ev.get('content')}")
                    elif t == "Error":
                        print("[DEEPGRAM ERROR]", ev)

            async def keepalive():
                while True:
                    await asyncio.sleep(5)
                    await dg.send(json.dumps({"type": "KeepAlive"}))

            tasks = [
                asyncio.create_task(twilio_to_dg()),
                asyncio.create_task(dg_to_twilio()),
                asyncio.create_task(keepalive()),
            ]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for p in pending:
                p.cancel()
    except Exception as e:
        print("[ERROR]", repr(e))
    finally:
        try:
            await twilio_ws.close()
        except Exception:
            pass


# ------------------------------------------------------------------ MAIN
if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else CALL_TO
    if target:
        threading.Thread(
            target=lambda: (time.sleep(3), make_call(target)), daemon=True
        ).start()
    else:
        print("Koi number nahi diya. Server chalega, call ke liye POST /call?to=+91XXXXXXXXXX use karo.")
    uvicorn.run(app, host="0.0.0.0", port=5000)