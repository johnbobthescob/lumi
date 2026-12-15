"""An isolated target for learning and repeatable desktop tests."""

import os
import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


def practice():
    app = QApplication.instance() or QApplication(sys.argv)
    w = QWidget()
    w.setWindowTitle(os.environ.get("WINDFALL_PRACTICE_TITLE", "Windfall Practice"))
    w.setFixedSize(390, 335)
    w.setStyleSheet("""
    QWidget {background:#edf3fb;color:#132239;font: 15px 'Segoe UI';}
    QLabel#title {font: bold 25px 'Segoe UI';}
    QLabel#hint {color:#48617e;}
    QLineEdit {background:white; border:1px solid #b7c8df; border-radius:9px; padding:12px;}
    QPushButton {background:#184dcf;color:white;font-weight:bold;border-radius:9px;padding:13px;}
    QPushButton:hover{background:#2965ff;}""")
    layout = QVBoxLayout(w)
    layout.setContentsMargins(28, 24, 28, 23)
    layout.setSpacing(12)
    title = QLabel("Practice pad")
    title.setObjectName("title")
    layout.addWidget(title)
    hint = QLabel("Try “Type hello” or “Click Add note”.\nNothing here gets saved or sent.")
    hint.setObjectName("hint")
    layout.addWidget(hint)
    field = QLineEdit()
    field.setPlaceholderText("Your note")
    field.setAccessibleName("Note")
    layout.addWidget(field)
    add = QPushButton("Add note")
    layout.addWidget(add)
    status = QLabel("No notes yet")
    status.setTextFormat(Qt.PlainText)
    layout.addWidget(status)

    def commit():
        status.setText("Added • " + (field.text().strip() or "First note")[:29])
        field.clear()

    add.clicked.connect(commit)
    field.returnPressed.connect(commit)
    screen = app.primaryScreen().availableGeometry()
    w.move(screen.left() + 45, screen.center().y() - w.height() // 2)
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(practice())
