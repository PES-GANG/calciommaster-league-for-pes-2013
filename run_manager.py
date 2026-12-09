"""Entry point for Master League+ (PES 2013)."""

import argparse
import sys
from pes13manager import APP_NAME, __version__
from pes13manager.server import run_server


def main() -> None:
    is_frozen = getattr(sys, "frozen", False)
    parser = argparse.ArgumentParser(description=f"{APP_NAME} v{__version__} — Liga & Liga Máster para PES 2013")
    parser.add_argument("--host", default="127.0.0.1", help="Host de escucha (por defecto 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8713, help="Puerto local (por defecto 8713)")
    parser.add_argument("--no-browser", action="store_true", help="No abrir navegador automáticamente")
    parser.add_argument("--window", action="store_true", help="Abrir en ventana nativa de escritorio (WebView2)")
    parser.add_argument("--browser", action="store_true", help="Forzar apertura en el navegador web")
    parser.add_argument("--check", action="store_true", help="Verificar arranque e imprimir versión y salir")
    args = parser.parse_args()

    if args.check:
        from pes13manager import db, pes13_io, server
        import os

        assert os.path.isfile(os.path.join(server.STATIC_DIR, "index.html")), "static/index.html faltante"
        print(f"{APP_NAME} v{__version__} OK | static={server.STATIC_DIR} | data={db.DATA_DIR}")
        return

    use_window = args.window or (is_frozen and not args.browser and not args.no_browser)
    run_server(host=args.host, port=args.port, open_browser=not args.no_browser, desktop_window=use_window)


if __name__ == "__main__":
    main()
