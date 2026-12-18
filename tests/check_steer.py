"""Opt-in live check: Codex turn/steer joins a running turn. One small Terra turn, text only."""

import threading
import time

from windfall.codex import Conversation

conv = Conversation("gpt-6.1-terra")
stop = threading.Event()
sent = []


def on_text(delta):
    if not sent and delta.strip():
        sent.append(time.monotonic())
        threading.Thread(target=lambda: sent.append(conv.steer("Stop counting now and reply only the word PINEAPPLE.")),
                         daemon=True).start()


try:
    t0 = time.monotonic()
    reply = conv.ask("Count from 1 to 60, one number per line, nothing else.", None, stop, on_text=on_text)
    print(f"{time.monotonic() - t0:.1f}s steer_written={sent[1:]} missed={conv.missed}")
    print("reply tail:", reply[-120:].replace("\n", " "))
    ok = "PINEAPPLE" in reply.upper() or conv.missed
    print("PASS" if "PINEAPPLE" in reply.upper() else ("STEER REFUSED (turn ended first)" if conv.missed else "FAIL"))
finally:
    conv.close()
