"""One local utterance using the Windows desktop speech recognizer."""

import subprocess
import time

from .desktop import SYSTEM
from .providers import HIDDEN, check

SCRIPT = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Speech
$engines=[System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers()
if (!$engines.Count) {exit 3}
$r=New-Object System.Speech.Recognition.SpeechRecognitionEngine($engines[0])
try {
    $r.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
    if ($r.RecognizerInfo.Culture.TwoLetterISOLanguageName -eq 'en') {
        $builder=[System.Speech.Recognition.GrammarBuilder]::new()
        $builder.Culture=$r.RecognizerInfo.Culture
        $builder.Append([System.Speech.Recognition.Choices]::new([string[]]@(
            'open brave','open brave browser','open chrome','open edge','open firefox',
            'open file explorer','open spotify','open paint','stop listening','pause listening',
            'open calculator','open notepad','click add note','scroll up','scroll down',
            'new tab','select all','next tab','previous tab','go back','go forward',
            'maximize window','minimize window','restore window','zoom in','zoom out'
        )))
        $grammar=[System.Speech.Recognition.Grammar]::new($builder)
        $grammar.Priority=1
        $r.LoadGrammar($grammar)
    }
    $r.SetInputToDefaultAudioDevice()
    $r.BabbleTimeout=[TimeSpan]::FromSeconds(8)
    Write-Output 'ready'
    $r.EndSilenceTimeout=[TimeSpan]::FromMilliseconds(450)
    $r.EndSilenceTimeoutAmbiguous=[TimeSpan]::FromMilliseconds(750)
    $phrase=$r.Recognize([TimeSpan]::FromSeconds(10))
    if ($phrase) {Write-Output $phrase.Text}
} finally {$r.Dispose()}
"""


def listen(stop, report=lambda _: None):
    path = SYSTEM / "WindowsPowerShell/v1.0/powershell.exe"
    with subprocess.Popen(
        [str(path), "-NoProfile", "-NonInteractive", "-Command", SCRIPT],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=HIDDEN,
    ) as p:
        try:
            import threading

            def read_ready():
                if p.stdout.readline().decode("utf-8-sig").strip() == "ready":
                    report("Listening")

            ready = threading.Thread(target=read_ready, daemon=True)
            ready.start()
            deadline = time.monotonic() + 25
            while p.poll() is None and time.monotonic() < deadline:
                check(stop)
                stop.wait(0.06)
            check(stop)
            if p.poll() != 0:
                raise RuntimeError(
                    "Check microphone permissions and install a Windows speech language in Settings."
                )
            ready.join()
            lines = p.stdout.read().decode("utf-8-sig").strip().splitlines()
            if not lines:
                return ""
            return lines[0]
        finally:
            if p.poll() is None:
                p.kill()
