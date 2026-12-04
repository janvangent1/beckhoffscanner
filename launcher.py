"""Window that starts the EtherCAT check page and shows the server log.

Adapter choice and address changes are on the page. This window does not see
or store a password.
"""

from __future__ import annotations

import ctypes
import os
import queue
import signal
import subprocess
import sys
import threading
import tkinter as tk
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk

from ethercat_check.elevate import close_handle, command_line, is_admin, run_elevated
from ethercat_check.project_python import restart_with_project_python
from ethercat_check.settings import app_dir, page_url


class LauncherApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("EtherCAT check")
        self.geometry("920x680")
        self.minsize(720, 520)
        self._apply_icon()
        self._proc: subprocess.Popen[str] | None = None
        self._events: queue.Queue[tuple[str, object]] = queue.Queue()
        self._opened_page = False
        self._closing = False

        self._build()
        self._log("Starting the page. Choose the adapter on the page.")
        self.after(100, self._drain_log)
        self.after(200, self._start_server)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _apply_icon(self) -> None:
        icon = _bundle_dir() / "ethercat_check" / "static" / "favicon.png"
        try:
            image = tk.PhotoImage(file=str(icon))
        except tk.TclError:
            return
        self.iconphoto(True, image)
        self._icon_image = image

    def _build(self) -> None:
        top = ttk.Frame(self, padding=12)
        top.pack(fill=tk.X)

        buttons = ttk.Frame(top)
        buttons.pack(fill=tk.X)
        self._start = ttk.Button(buttons, text="Start server", command=self._start_server)
        self._start.pack(side=tk.LEFT)
        self._stop = ttk.Button(buttons, text="Stop server", command=self._stop_server, state=tk.DISABLED)
        self._stop.pack(side=tk.LEFT, padx=(8, 0))
        self._open = ttk.Button(buttons, text="Open page", command=self._open_page, state=tk.DISABLED)
        self._open.pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(buttons, text="Restart as administrator", command=self._restart_elevated).pack(
            side=tk.LEFT, padx=(8, 0)
        )
        ttk.Button(buttons, text="Clear log", command=self._clear_log).pack(side=tk.RIGHT)

        self._status = ttk.Label(top, text="Server stopped")
        self._status.pack(fill=tk.X, pady=(12, 0))

        log_frame = ttk.Frame(self, padding=(12, 12, 12, 12))
        log_frame.pack(fill=tk.BOTH, expand=True)
        self._log_text = tk.Text(
            log_frame,
            height=20,
            wrap=tk.NONE,
            bg="#1c2430",
            fg="#d7e2dc",
            insertbackground="#d7e2dc",
            font=("Consolas", 10),
            state=tk.DISABLED,
        )
        scroll_y = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self._log_text.yview)
        scroll_x = ttk.Scrollbar(log_frame, orient=tk.HORIZONTAL, command=self._log_text.xview)
        self._log_text.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)
        self._log_text.grid(row=0, column=0, sticky="nsew")
        scroll_y.grid(row=0, column=1, sticky="ns")
        scroll_x.grid(row=1, column=0, sticky="ew")
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)

    def _start_server(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        self._opened_page = False
        self._log(f"Starting server at {page_url()}")
        try:
            self._proc = subprocess.Popen(
                _server_command(),
                cwd=str(app_dir()),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW,
                env=_server_env(),
            )
        except OSError as exc:
            messagebox.showerror("EtherCAT check", f"Could not start the server: {exc}")
            return
        threading.Thread(target=self._read_server, name="server-log", daemon=True).start()
        self._start.configure(state=tk.DISABLED)
        self._stop.configure(state=tk.NORMAL)
        self._open.configure(state=tk.NORMAL)
        self._status.configure(text=f"Server running at {page_url()}")

    def _read_server(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        for line in proc.stdout:
            self._post("log", line)
            if not self._opened_page and "Uvicorn running" in line:
                self._opened_page = True
                self._post("open", None)
        code = proc.wait()
        self._post("log", f"Server process ended (code {code}).\n")
        self._post("stopped", None)

    def _stop_server(self) -> None:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            self._mark_stopped()
            return
        self._log("Stopping server…")
        _request_shutdown()
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            try:
                proc.send_signal(signal.CTRL_BREAK_EVENT)
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                proc.terminate()
        self._mark_stopped()

    def _mark_stopped(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        self._start.configure(state=tk.NORMAL)
        self._stop.configure(state=tk.DISABLED)
        self._open.configure(state=tk.DISABLED)
        self._status.configure(text="Server stopped")

    def _open_page(self) -> None:
        webbrowser.open(page_url())

    def _restart_elevated(self) -> None:
        if is_admin():
            messagebox.showinfo("EtherCAT check", "This window is already running as administrator.")
            return
        if not messagebox.askokcancel(
            "EtherCAT check",
            "Windows will ask for an administrator account and open a new window.\n\n"
            "The server in this window will stop so the new window can use the same address.",
        ):
            return
        try:
            status, handle = run_elevated(_elevated_launcher_args(), app_dir())
        except OSError as exc:
            messagebox.showerror("EtherCAT check", str(exc))
            return
        if status == "cancelled" or handle is None:
            self._log("Administrator approval was cancelled.")
            return
        if handle:
            close_handle(handle)
        self._stop_server()
        self.destroy()

    def _post(self, kind: str, payload: object) -> None:
        self._events.put((kind, payload))

    def _drain_log(self) -> None:
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                break
            if kind == "log" and payload:
                self._append_log(str(payload))
            elif kind == "open":
                webbrowser.open(page_url())
            elif kind == "stopped":
                self._mark_stopped()
        if not self._closing:
            self.after(100, self._drain_log)

    def _log(self, text: str) -> None:
        if not text.endswith("\n"):
            text += "\n"
        self._append_log(text)

    def _append_log(self, text: str) -> None:
        self._log_text.configure(state=tk.NORMAL)
        self._log_text.insert(tk.END, text)
        self._log_text.see(tk.END)
        self._log_text.configure(state=tk.DISABLED)

    def _clear_log(self) -> None:
        self._log_text.configure(state=tk.NORMAL)
        self._log_text.delete("1.0", tk.END)
        self._log_text.configure(state=tk.DISABLED)

    def _on_close(self) -> None:
        self._closing = True
        self._stop_server()
        self.destroy()


def _server_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _request_shutdown() -> None:
    request = urllib.request.Request(page_url() + "api/shutdown", data=b"{}", method="POST")
    try:
        urllib.request.urlopen(request, timeout=3).read()
    except (OSError, urllib.error.URLError):
        return


def _bundle_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent


def _server_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--server"]
    return [
        sys.executable,
        "-m",
        "uvicorn",
        "ethercat_check.web:app",
        "--host",
        "127.0.0.1",
        "--port",
        "8765",
        "--log-level",
        "info",
    ]


def _elevated_launcher_args() -> str:
    if getattr(sys, "frozen", False):
        return ""
    return command_line([str(Path(__file__).resolve())])


def _startup_log() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "ethercat-check.log"
    return app_dir() / "ethercat-check.log"


def _trace(text: str) -> None:
    try:
        with _startup_log().open("a", encoding="utf-8") as handle:
            handle.write(text.rstrip() + "\n")
    except OSError:
        return


def _ensure_stdio() -> None:
    """A windowed executable has no console. Keep a stream for the server log."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    stream = _startup_log().open("a", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


def _run_server() -> None:
    import uvicorn

    _trace("Loading the page.")
    from ethercat_check.web import app

    _trace("Starting the page.")
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="info")


def main() -> None:
    _ensure_stdio()
    if "--server" in sys.argv:
        _run_server()
        return
    if "--set-nic" in sys.argv:
        sys.argv = [sys.argv[0], *[item for item in sys.argv[1:] if item != "--set-nic"]]
        from ethercat_check.set_nic_address import main as set_address

        set_address()
        return
    restart_with_project_python(Path(__file__))
    if sys.platform == "win32":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("EtherCATCheck.Launcher")
    app = LauncherApp()
    app.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback

        _trace(traceback.format_exc())
        raise
