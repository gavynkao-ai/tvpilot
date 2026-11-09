"""Show the web UI in a desktop window instead of a browser tab.

`run_server` (web/app.py) serves until Ctrl+C; in a window there is no console to press Ctrl+C
in, so `serve_window` runs the same server on a thread and blocks in pywebview until the user
closes the window — that stops the server.
"""

import threading

from tvpilot.web import WebState, run_server


def serve_in_window(state: WebState, *, host: str, port: int) -> None:
    """Serve the UI and show it in a native window until the window is closed.

    pywebview picks the platform's built-in engine (WebView2 on Windows, WKWebView on macOS,
    GTK on Linux), so nothing extra is installed.
    """
    import webview  # noqa: PLC0415 - pulls in a GUI toolkit; keep the import lazy

    server = threading.Thread(
        target=run_server, args=(state,), kwargs={"host": host, "port": port}, daemon=True
    )
    server.start()
    url = f"http://{host if host not in ('0.0.0.0', '::') else '127.0.0.1'}:{port}/"
    if state.token:
        url += f"?token={state.token}"
    window = webview.create_window("TVPilot", url, width=1280, height=800, min_size=(960, 600))
    if window is not None:  # None when 'start' was already called (it is not, here)
        window.events.closed += state.closing.set
    webview.start()  # blocks until every window is closed
