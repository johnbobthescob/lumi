"""Opt-in, uses the selected CLI accounts. Sends only a generated test card."""

import sys
import threading
import time

from PIL import Image, ImageDraw

from windfall.providers import CLIENTS, CODEX, account, ask

if __name__ == "__main__":
    card = Image.new("RGB", (480, 200), "white")
    ImageDraw.Draw(card).text((50, 65), "River 792", fill="black", font_size=64)
    for client in sys.argv[1:] or CLIENTS:
        print(client, account(client), flush=True)
        start = time.monotonic()
        answer = ask(
            client,
            "Read the card. Return only its exact text.",
            card,
            threading.Event(),
            model="gpt-6.1-terra" if client == CODEX else "",
        )
        print(answer[:100], round(time.monotonic() - start, 2), flush=True)
        assert "river 792" in answer.lower()
