"""Application entry point (also used by PyInstaller)."""
from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path
import sys

from PySide6.QtCore import QCoreApplication, QEvent, QTimer, QUrl, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle

from . import __version__
from .backend import Backend
from .settings import Settings


def main(argv=None):
    parser = argparse.ArgumentParser(description="Parquet Studio")
    parser.add_argument("path", nargs="?", help="Local Parquet or JSONL file or directory")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--smoke-test", action="store_true", help="Load QML and exit automatically")
    args = parser.parse_args(argv)
    if args.smoke_test:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        os.environ.setdefault("QT_QUICK_BACKEND", "software")
    settings = Settings()
    logging.basicConfig(filename=settings.directory / "application.log", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
    messages = []
    def qt_message(mode, context, message):
        messages.append(message)
        logging.warning("Qt: %s", message)
        if args.smoke_test and sys.stderr: print(message, file=sys.stderr)
    qInstallMessageHandler(qt_message)
    app = QGuiApplication([sys.argv[0]])
    app.setApplicationName("Parquet Studio")
    app.setOrganizationName("ParquetStudio")
    app.setApplicationVersion(__version__)
    package_dir = Path(__file__).parent
    app.setWindowIcon(QIcon(str(package_dir / "assets" / "parquet-studio.png")))
    QQuickStyle.setStyle("Fusion")
    backend = Backend(settings)
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("backend", backend)
    engine.rootContext().setContextProperty("appVersion", __version__)
    engine.load(QUrl.fromLocalFile(str(package_dir / "qml" / "Main.qml")))
    if not engine.rootObjects():
        backend.shutdown()
        return 1
    if args.path:
        QTimer.singleShot(0, lambda: backend.openLocalPath(args.path))
    if args.smoke_test:
        failed = []
        backend.errorOccurred.connect(failed.append)
        # Exercise the metadata-only inspector in addition to table rendering.
        def inspect_first_row():
            if backend.model.rowCount() > 0:
                QTimer.singleShot(0, lambda: backend.selectRow(0))
        backend.datasetOpened.connect(inspect_first_row)
        def smoke_finish():
            if backend.busy:
                QTimer.singleShot(100, smoke_finish)
                return
            root = engine.rootObjects()[0]
            # Runtime QML binding/type errors should fail CI rather than just log a warning.
            qml_errors = [m for m in messages if ".qml:" in m and any(x in m for x in ("TypeError", "ReferenceError", "Cannot assign", "Unable to assign"))]
            app.exit(1 if failed or qml_errors or (args.path and (not backend.datasetTitle or (backend.model.rowCount() > 0 and not backend.details))) else 0)
        QTimer.singleShot(600, smoke_finish)
        QTimer.singleShot(30000, lambda: app.exit(2))
    try:
        return app.exec()
    finally:
        # Stop multimedia and destroy QML items before removing staged audio files.
        for root in engine.rootObjects():
            root.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        backend.shutdown()
        qInstallMessageHandler(None)


if __name__ == "__main__":
    raise SystemExit(main())
