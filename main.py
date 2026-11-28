import asyncio
import base64
import json
import websockets
import os
from dotenv import load_dotenv


load_dotenv()

def sts_connect():
    api_key = os.getenv("DEEPGRAM_API_KEY")
    if not api_key:
        raise Exception("DEEPGARM_API_KEY not found")

    sts_ws = websockets.connect(
        "wss://agent.depgram.com/v1/afent/converse"

    )

