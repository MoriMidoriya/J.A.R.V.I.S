"""A small window to aim keyboard and mouse tools at: a line edit, a text area, a few buttons, a checkbox and a long
list. Everything that happens to it is appended, one JSON object per line, to the file given as the first argument —
so a test can type and click for real without touching any window of the user's.

    python _sandbox_window.py EVENTS.jsonl [x y [seconds [title [plain]]]]

"plain" as the last argument: an ordinary window instead of one that stays on top of everything.
"""
import json
import sys
import time

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

TITLE = sys.argv[5] if len(sys.argv) >= 6 else "Jarvis input test"
out = open(sys.argv[1], "a", encoding="utf-8", buffering=1)  # noqa: SIM115


def log(kind: str, **kw) -> None:
    out.write(json.dumps({"t": round(time.time(), 3), "kind": kind, **kw}) + "\n")


class Wheel(QObject):
    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Wheel:
            log("wheel", dy=ev.angleDelta().y(), dx=ev.angleDelta().x())
        elif ev.type() == QEvent.Type.MouseButtonDblClick:
            log("dblclick", on=obj.objectName() or obj.metaObject().className())
        elif ev.type() == QEvent.Type.ContextMenu:
            log("rightclick", on=obj.objectName() or obj.metaObject().className())
        return False


app = QApplication(sys.argv)
w = QWidget()
w.setWindowTitle(TITLE)
w.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, "plain" not in sys.argv[6:])
lay = QVBoxLayout(w)
lay.addWidget(QLabel("Test window for Jarvis' keyboard and mouse tools — it closes by itself."))
line = QLineEdit()
line.setObjectName("line")
line.setAccessibleName("Search box")
line.setPlaceholderText("Search box")
line.textChanged.connect(lambda t: log("line", text=t))
line.returnPressed.connect(lambda: log("enter", text=line.text()))
lay.addWidget(line)
area = QTextEdit()
area.setObjectName("area")
area.setAccessibleName("Notes")
area.textChanged.connect(lambda: log("area", text=area.toPlainText()))
area.setFixedHeight(70)
lay.addWidget(area)
row = QHBoxLayout()
for name in ("Alpha", "Subscribe", "Sign in", "Send message"):
    b = QPushButton(name)
    b.setObjectName(name)
    b.clicked.connect(lambda _=False, n=name: log("click", on=n))
    row.addWidget(b)
lay.addLayout(row)
box = QCheckBox("Remember me")
box.setObjectName("Remember me")
box.toggled.connect(lambda v: log("check", on="Remember me", value=v))
lay.addWidget(box)
lst = QListWidget()
lst.setObjectName("list")
lst.addItems([f"Row {i}" for i in range(1, 201)])
lst.itemClicked.connect(lambda it: log("click", on=it.text()))
lst.verticalScrollBar().valueChanged.connect(lambda v: log("scroll", value=v))
lay.addWidget(lst)
flt = Wheel()
for obj in (w, line, area, lst, lst.viewport(), box):
    obj.installEventFilter(flt)
for combo in ("Ctrl+S", "Ctrl+Shift+K", "F5", "Alt+P"):
    QShortcut(QKeySequence(combo), w).activated.connect(lambda c=combo: log("shortcut", combo=c))
w.resize(560, 520)
if len(sys.argv) >= 4:
    w.move(int(sys.argv[2]), int(sys.argv[3]))
w.show()
line.setFocus()
log("ready", hwnd=int(w.winId()))
QTimer.singleShot(int(float(sys.argv[4]) * 1000) if len(sys.argv) >= 5 else 60000, app.quit)  # never stays around
app.exec()
log("closed")
