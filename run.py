"""Start the EtherCAT check page on localhost, without a window."""

from __future__ import annotations

import threading
import webbrowser
from pathlib import Path

from ethercat_check.project_python import restart_with_project_python
from ethercat_check.settings import PAGE_HOST, PAGE_PORT, page_url


def main() -> None:
    restart_with_project_python(Path(__file__))
    import uvicorn

    def _open_browser() -> None:
        webbrowser.open(page_url())

    threading.Timer(0.6, _open_browser).start()
    uvicorn.run(
        "ethercat_check.web:app",
        host=PAGE_HOST,
        port=PAGE_PORT,
        log_level="info",
    )


if __name__ == "__main__":
    main()
