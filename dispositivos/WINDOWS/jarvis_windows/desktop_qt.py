"""Programa Sexta-Feira com janela nativa Qt (PySide6 + QtWebEngine). Não usa navegador instalado.

O QtWebEngine traz o próprio motor (Chromium) e desenha pela placa de vídeo, sincronizado com o monitor:
as animações acompanham 60, 90, 120 ou 144 Hz. Duas janelas:
  * principal: a interface Sexta-Feira;
  * ilha dinâmica: janela transparente, sem borda e sempre no topo, centralizada no alto da tela.
    A página da ilha informa o tamanho que precisa pelo título ("island:LxA").
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ISLAND_TITLE = re.compile(r"island:(\d{2,4})x(\d{2,4})")


def available() -> tuple[bool, str]:
    try:
        import PySide6.QtWebEngineWidgets  # noqa: F401
    except Exception as exc:  # noqa: BLE001 - ImportError ou DLL ausente no Windows
        return False, str(exc)
    return True, ""


def parse_island_title(title: str) -> tuple[int, int] | None:
    m = ISLAND_TITLE.fullmatch(title or "")
    if not m:
        return None
    w, h = int(m.group(1)), int(m.group(2))
    return (w, h) if 100 <= w <= 900 and 40 <= h <= 400 else None


def island_geometry(screen: tuple[int, int, int, int], w: int, h: int) -> tuple[int, int, int, int]:
    """Centraliza a ilha no alto da área útil da tela principal. screen = (x, y, largura, altura)."""
    sx, sy, sw, _ = screen
    return sx + (sw - w) // 2, sy, w, h


def run(base: str, token: str, icon: Path) -> int:
    from PySide6.QtCore import Qt, QUrl
    from PySide6.QtGui import QColor, QIcon
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication, QMainWindow

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Sexta-Feira")
    app.setWindowIcon(QIcon(str(icon)))
    app.setQuitOnLastWindowClosed(False)   # a ilha é uma janela; fechar a principal encerra tudo

    class Main(QMainWindow):
        def closeEvent(self, event):  # noqa: N802 (nome do Qt)
            event.accept()
            app.quit()

    win = Main()
    win.setWindowTitle("Sexta-Feira")
    win.resize(1280, 820)
    win.setMinimumSize(900, 620)
    view = QWebEngineView(win)
    view.page().setBackgroundColor(QColor("#0b0c14"))    # sem clarão branco ao abrir
    view.load(QUrl(f"{base}/app/#token={token}"))
    win.setCentralWidget(view)

    class Island(QWebEngineView):
        def __init__(self):
            super().__init__()
            self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
            self.setAttribute(Qt.WA_TranslucentBackground)
            self.setAttribute(Qt.WA_ShowWithoutActivating)
            self.page().setBackgroundColor(Qt.transparent)
            self.titleChanged.connect(self.fit)
            self.fit("island:236x72")
            self.load(QUrl(f"{base}/app/island.html#token={token}"))

        def fit(self, title: str):
            size = parse_island_title(title)
            if not size:
                return
            g = app.primaryScreen().availableGeometry()
            self.setGeometry(*island_geometry((g.x(), g.y(), g.width(), g.height()), *size))

    island = Island()
    win.show()
    island.show()
    return app.exec()
