"""Start the sniffer window: ``n2k-sniffer``, or ``python -m n2k_tools.gui.app``."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from n2k_tools.gui.window import MainWindow


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("n2k sniffer")
    app.setOrganizationName("n2k-pc-tools")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
