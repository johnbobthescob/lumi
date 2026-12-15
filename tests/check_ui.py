"""Render only our own widgets. No desktop capture or inference."""

from PySide6.QtCore import QTimer

from windfall.app import STYLE, QApplication, Window, logo

app = QApplication([])
app.setStyleSheet(STYLE)
app.setWindowIcon(logo())
w = Window()
w.show()


def grab():
    w.grab().save("launcher.png")
    print(w.size(), w.minimumSizeHint(), w.hotkey)
    w.close()


QTimer.singleShot(1900, grab)
app.exec()
