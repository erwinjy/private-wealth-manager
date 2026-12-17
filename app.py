import argparse
import logging
import os
from pathlib import Path
import sys
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon
from src.db.database import Database
from src.db.storage import remember_data_dir, resolve_data_dir
from src.ui.main_window import MainWindow


def default_data_dir(packaged):
    return resolve_data_dir(packaged, source_root=Path(__file__).parent)


def main():
    parser = argparse.ArgumentParser()
    packaged = getattr(sys, "frozen", False)
    parser.add_argument("--data-dir", type=Path)
    args = parser.parse_args()
    data_dir = args.data_dir or default_data_dir(packaged)
    data_dir.mkdir(parents=True, exist_ok=True)
    try:
        logging.basicConfig(filename=data_dir / "app.log", level=logging.INFO,
                            format="%(asctime)s %(levelname)s %(name)s %(message)s")
    except OSError:
        # A stale antivirus/file lock must not prevent the wealth ledger from
        # opening. Startup exceptions are still written by launcher.py.
        logging.basicConfig(level=logging.INFO,
                            format="%(asctime)s %(levelname)s %(name)s %(message)s")
    app = QApplication(sys.argv)
    app.setApplicationName("私人财富管家")
    icon_path = Path(__file__).parent / "src" / "ui" / "assets" / "app-icon-v1.png"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
    db = Database(data_dir / "wealth.sqlite3")
    if packaged and not os.environ.get("PWM_DATA_DIR"):
        remember_data_dir(data_dir)
    window = MainWindow(db)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
