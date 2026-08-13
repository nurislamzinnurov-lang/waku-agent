"""GORD desktop window — `waku gui` (needs the [gui] extra).

pywebview + the stdlib HTTP backend from server.py. The window is born with
the opencode palette and loads the local UI from the embedded HTTP server, so
the frontend is plain HTML/CSS/JS with fetch + SSE against 127.0.0.1.

Run:  uv sync --extra gui && uv run --extra gui waku gui
"""

from __future__ import annotations

from waku.config import load_settings
from waku.gui import server
from waku.app import Waku
from waku.db import connect

import webview


def main() -> None:
    settings = load_settings()
    settings.ensure_home()

    conn = connect(settings.home, check_same_thread=False)
    waku = Waku(settings=settings, conn=conn)
    waku.session.session_id = "default"

    url = server.start(settings, waku)

    webview.create_window(
        "GORD",
        url,
        width=1150,
        height=760,
        min_size=(940, 620),
        background_color="#0a0a0a",
        text_select=True,
    )
    webview.start(debug=False, private_mode=True)


if __name__ == "__main__":
    main()