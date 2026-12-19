"""Opt-in: python -m tests.check_helium uses two Helium turns and a generated image only."""

import json
from threading import Event

from PIL import Image, ImageDraw

from lumi.antigravity import Conversation


def main():
    image = Image.new("RGB", (640, 360), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((400, 80, 600, 210), fill="blue")
    chat = Conversation()
    chunks = []
    try:
        reply = chat.ask(
            'Look at the image. Reply only with JSON {"color":"...","side":"..."} using a simple '
            'lowercase color name for the rectangle and "left" or "right" for its position.',
            image, Event(), on_text=chunks.append,
        )
        assert chunks and "".join(chunks).strip() == reply
        assert json.loads(reply.removeprefix("```json").removesuffix("```").strip()) == {
            "color": "blue", "side": "right",
        }
        print("PASS Helium Low, image input and streaming")
        reply = chat.ask("Which color did you just identify? One word only.", None, Event(), effort="medium")
        assert "blue" in reply.lower()
        print("PASS Helium Medium, follow-up in the same conversation")
    finally:
        chat.close()


if __name__ == "__main__":
    main()
