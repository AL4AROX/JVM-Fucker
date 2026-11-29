# -*- coding: utf-8 -*-
"""
JVM FUCKER - utilidad de apoyo para screenshare de Minecraft (PyQt6, solo Windows)

Opciones del menu:
  1) Escaneo de Java -> analiza javaw.exe (PID, hora de inicio, tiempo de escaneo)
                        y busca: -javaagent, -Dfabric.addMods, -Dfabric.modsFolder, --gameDir
  2) JVM-Inspector   -> abre un CMD como administrador y ejecuta el script JVM-Inspector.ps1
  3) Journal Trace   -> descarga la ultima release y la abre como administrador
  4) Exit

Requisitos:  pip install PyQt6
Uso:         python jvm_fucker.py   (mejor desde una consola de administrador)

Recuerda: un argumento desconocido NO confirma por si solo el uso de cheats.
Comprueba que hace, a que archivo apunta y si hay otros indicadores.
"""

import ctypes
import hashlib
import html
import json
import math
import os
import random
import shlex
import subprocess
import sys
import tempfile
import time
import urllib.request
import webbrowser
from datetime import datetime

from PyQt6.QtCore import QRectF, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QTextOption,
)
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

# --------------------------------------------------------------------------- #
#  Configuracion
# --------------------------------------------------------------------------- #
APP_NAME = "JVM Fucker"
PROCESS_NAMES = ("javaw.exe",)  # añade "java.exe" si tu launcher lo usa

JVM_INSPECTOR_URL = (
    "https://raw.githubusercontent.com/MeowTonynoh/Tonynoh-PS1/refs/heads/main/JVM-Inspector.ps1"
)
JOURNAL_RELEASES_PAGE = "https://github.com/spokwn/Journaltrace/releases"
JOURNAL_DIRECT_URL = (
    "https://github.com/spokwn/JournalTrace/releases/latest/download/JournalTrace.exe"
)
JOURNAL_API_URL = "https://api.github.com/repos/spokwn/JournalTrace/releases/latest"
JOURNAL_EXE_NAME = "JournalTrace.exe"

HASH_LIMIT_BYTES = 300 * 1024 * 1024  # no calcular SHA-256 de archivos mayores
MAX_JARS_LISTED = 25

IS_WINDOWS = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000

C_TEXT = "#ffffff"
C_DIM = "#9a9a9a"
C_WARN = "#ffd24a"
C_OK = "#6dff9b"
C_BAD = "#ff6b6b"

# Colores de acento de los botones
COL_SCAN = "#38bdf8"      # azul
COL_INSPECTOR = "#a855f7"  # morado
COL_JOURNAL = "#f43f5e"    # rojo
COL_EXIT = "#f59e0b"       # ambar
COL_BACK = "#e5e7eb"       # gris claro
PARTICLE_COLORS = (COL_SCAN, COL_INSPECTOR, COL_JOURNAL, COL_EXIT, "#ffffff")
PARTICLE_COUNT = 48

# Argumentos a detectar (segun el texto de referencia)
DETECTIONS = (
    {
        "flag": "-javaagent",
        "kind": "agent",
        "desc": "Carga un agente Java que puede instrumentar o modificar el comportamiento de la aplicación.",
    },
    {
        "flag": "-Dfabric.addMods",
        "kind": "paths",
        "desc": "Propiedad de Fabric para especificar mods adicionales fuera de la carpeta habitual.",
    },
    {
        "flag": "-Dfabric.modsFolder",
        "kind": "path",
        "desc": "Propiedad de Fabric relacionada con la ubicación de la carpeta de mods.",
    },
    {
        "flag": "--gameDir",
        "kind": "path",
        "desc": "Indica el directorio de trabajo del juego; Minecraft puede usar una carpeta distinta de la habitual.",
    },
)


# --------------------------------------------------------------------------- #
#  Utilidades de sistema
# --------------------------------------------------------------------------- #
def is_admin() -> bool:
    if not IS_WINDOWS:
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def run_elevated(executable: str, params: str = "", workdir: str | None = None) -> int:
    """Lanza un programa con UAC (runas). Devuelve el codigo de ShellExecute (>32 = OK, 5 = UAC cancelado)."""
    if not IS_WINDOWS:
        return 0
    try:
        shell_execute = ctypes.windll.shell32.ShellExecuteW
        shell_execute.restype = ctypes.c_void_p
        shell_execute.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_int,
        ]
        result = shell_execute(None, "runas", executable, params or None, workdir, 1)
        return int(result or 0)
    except Exception:
        return 0


def split_command_line(cmd: str) -> list[str]:
    """Divide la linea de comandos igual que Windows (CommandLineToArgvW)."""
    if IS_WINDOWS:
        try:
            shell32 = ctypes.windll.shell32
            shell32.CommandLineToArgvW.restype = ctypes.POINTER(ctypes.c_wchar_p)
            shell32.CommandLineToArgvW.argtypes = [
                ctypes.c_wchar_p,
                ctypes.POINTER(ctypes.c_int),
            ]
            argc = ctypes.c_int(0)
            argv = shell32.CommandLineToArgvW(cmd, ctypes.byref(argc))
            if argv:
                try:
                    return [argv[i] for i in range(argc.value)]
                finally:
                    ctypes.windll.kernel32.LocalFree(ctypes.cast(argv, ctypes.c_void_p))
        except Exception:
            pass
    try:
        return [t.strip('"') for t in shlex.split(cmd, posix=False)]
    except ValueError:
        return cmd.split()


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def human_size(num: float) -> str:
    size = float(num)
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def human_uptime(start_str: str) -> str:
    try:
        start = datetime.strptime(start_str, "%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return ""
    secs = max(0, int((datetime.now() - start).total_seconds()))
    hours, rem = divmod(secs, 3600)
    mins, sec = divmod(rem, 60)
    if hours:
        return f"hace {hours} h {mins:02d} min"
    if mins:
        return f"hace {mins} min {sec:02d} s"
    return f"hace {sec} s"


def format_elapsed(seconds: float) -> str:
    mins, secs = divmod(seconds, 60)
    return f"{int(mins):02d}:{secs:04.1f}"


# --------------------------------------------------------------------------- #
#  Logica de escaneo
# --------------------------------------------------------------------------- #
def query_java_processes() -> list[dict]:
    """Devuelve [{Pid, Name, Start, Cmd}] de los procesos javaw.exe en ejecucion."""
    if not IS_WINDOWS:
        raise RuntimeError("El escaneo de procesos solo está disponible en Windows.")

    names = ", ".join(f"'{n}'" for n in PROCESS_NAMES)
    ps_script = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "
        f"Get-CimInstance Win32_Process | Where-Object {{ $_.Name -in @({names}) }} | "
        "ForEach-Object { [pscustomobject]@{ "
        "Pid = [int]$_.ProcessId; "
        "Name = $_.Name; "
        "Start = $(if ($_.CreationDate) { $_.CreationDate.ToString('yyyy-MM-dd HH:mm:ss') } else { '' }); "
        "Cmd = $_.CommandLine } } | ConvertTo-Json -Compress"
    )
    proc = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_script],
        capture_output=True,
        timeout=60,
        creationflags=CREATE_NO_WINDOW,
    )
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    if proc.returncode != 0 and not out:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(err or "PowerShell devolvió un error al consultar los procesos.")
    if not out:
        return []
    data = json.loads(out)
    if isinstance(data, dict):
        data = [data]
    return data


def describe_path(path: str) -> dict:
    info = {"path": path, "kind": "missing"}
    try:
        if os.path.isfile(path):
            size = os.path.getsize(path)
            info.update(kind="file", size=size)
            if size <= HASH_LIMIT_BYTES:
                info["sha256"] = sha256_file(path)
        elif os.path.isdir(path):
            jars = sorted(n for n in os.listdir(path) if n.lower().endswith(".jar"))
            info.update(kind="dir", jar_count=len(jars), jars=jars[:MAX_JARS_LISTED])
    except OSError as exc:
        info.update(kind="error", error=str(exc))
    return info


def analyze_command_line(cmd: str) -> list[dict]:
    """Busca en la linea de comandos los argumentos de interes y analiza sus rutas."""
    tokens = split_command_line(cmd)
    findings = []
    for idx, token in enumerate(tokens):
        low = token.lower()
        for det in DETECTIONS:
            flag = det["flag"]
            if not low.startswith(flag.lower()):
                continue
            rest = token[len(flag):]
            if rest and rest[0] not in ":=":
                continue  # p.ej. otro argumento que solo empieza igual

            raw = token
            value = rest[1:] if rest else ""
            if not rest and flag == "--gameDir" and idx + 1 < len(tokens):
                value = tokens[idx + 1]
                raw = f"{token} {value}"

            if det["kind"] == "agent":
                jar_end = value.lower().find(".jar")
                paths = [value[: jar_end + 4]] if jar_end != -1 else ([value] if value else [])
            elif det["kind"] == "paths":
                paths = [p for p in value.split(";") if p.strip()]
            else:
                paths = [value] if value else []

            findings.append(
                {
                    "flag": flag,
                    "desc": det["desc"],
                    "raw": raw,
                    "value": value,
                    "paths": [describe_path(p.strip().strip('"')) for p in paths],
                }
            )
    return findings


class ScanWorker(QThread):
    found = pyqtSignal(list)  # procesos localizados (PID / inicio)
    scan_done = pyqtSignal(list, str)  # resultados completos, error

    def run(self):
        try:
            procs = query_java_processes()
        except Exception as exc:  # noqa: BLE001
            self.scan_done.emit([], str(exc))
            return

        self.found.emit([{k: p.get(k) for k in ("Pid", "Name", "Start")} for p in procs])

        results = []
        for proc in procs:
            cmd = proc.get("Cmd") or ""
            results.append(
                {
                    "pid": proc.get("Pid"),
                    "name": proc.get("Name"),
                    "start": proc.get("Start") or "",
                    "cmd": cmd,
                    "findings": analyze_command_line(cmd) if cmd else [],
                }
            )
        self.scan_done.emit(results, "")


class DownloadWorker(QThread):
    progress = pyqtSignal(int)  # 0-100, o -1 si se desconoce el tamaño
    done = pyqtSignal(str, str)  # ruta del exe, error

    HEADERS = {"User-Agent": "JVMFucker/1.0"}

    def _resolve_via_api(self) -> str:
        req = urllib.request.Request(JOURNAL_API_URL, headers=self.HEADERS)
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        assets = data.get("assets", [])
        for asset in assets:
            if asset.get("name", "").lower() == JOURNAL_EXE_NAME.lower():
                return asset["browser_download_url"]
        for asset in assets:
            if asset.get("name", "").lower().endswith(".exe"):
                return asset["browser_download_url"]
        raise RuntimeError("La release no contiene ningún .exe")

    def _download(self, url: str, dest: str):
        req = urllib.request.Request(url, headers=self.HEADERS)
        with urllib.request.urlopen(req, timeout=30) as resp, open(dest, "wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            read = 0
            while True:
                chunk = resp.read(64 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                read += len(chunk)
                self.progress.emit(int(read * 100 / total) if total else -1)

    def run(self):
        dest = os.path.join(tempfile.mkdtemp(prefix="JVMFucker_"), JOURNAL_EXE_NAME)
        last_error = ""
        for attempt in range(2):
            try:
                url = JOURNAL_DIRECT_URL if attempt == 0 else self._resolve_via_api()
                self._download(url, dest)
                self.done.emit(dest, "")
                return
            except Exception as exc:  # noqa: BLE001
                last_error = str(exc)
        self.done.emit("", last_error)


# --------------------------------------------------------------------------- #
#  Render de resultados (HTML para QTextBrowser)
# --------------------------------------------------------------------------- #
def _esc(text) -> str:
    return html.escape(str(text))


def _mono(text) -> str:
    return f"<span style=\"font-family:Consolas,'Courier New',monospace;\">{_esc(text)}</span>"


def _path_html(info: dict) -> str:
    head = f"<span style='color:{C_DIM};'>Ruta:</span> {_mono(info['path'])}<br>"
    kind = info["kind"]
    if kind == "file":
        line = f"<span style='color:{C_OK};'>archivo encontrado</span> · {human_size(info['size'])}"
        if "sha256" in info:
            line += f"<br><span style='color:{C_DIM};'>SHA-256:</span> {_mono(info['sha256'])}"
        else:
            line += " · demasiado grande para calcular hash"
    elif kind == "dir":
        line = f"<span style='color:{C_OK};'>carpeta encontrada</span> · {info['jar_count']} .jar"
        if info["jars"]:
            names = ", ".join(info["jars"])
            extra = info["jar_count"] - len(info["jars"])
            if extra > 0:
                names += f" … (+{extra})"
            line += f"<br>{_mono(names)}"
    elif kind == "error":
        line = f"<span style='color:{C_BAD};'>error al acceder: {_esc(info['error'])}</span>"
    else:
        line = f"<span style='color:{C_WARN};'>no existe o no es accesible desde este equipo</span>"
    return head + line + "<br>"


def build_results_html(results: list[dict], error: str) -> str:
    if error:
        return f"<p style='color:{C_BAD};'>{_esc(error)}</p>"
    if not results:
        return (
            f"<p style='color:{C_DIM};'>No hay ningún proceso "
            f"{_esc(', '.join(PROCESS_NAMES))} en ejecución. Abre Minecraft y vuelve a escanear.</p>"
        )

    parts = []
    for res in results:
        uptime = human_uptime(res["start"])
        parts.append(
            f"<p style='margin:0 0 6px 0;'><b>{_esc(res['name'])}</b> &nbsp;PID <b>{res['pid']}</b>"
            f" · inicio {_esc(res['start'] or '—')} "
            f"<span style='color:{C_DIM};'>{_esc(uptime)}</span></p>"
        )

        if not res["cmd"]:
            parts.append(
                f"<p style='color:{C_WARN};'>No se pudo leer la línea de comandos "
                f"(prueba a ejecutar la herramienta como administrador).</p>"
            )
            continue

        if not res["findings"]:
            parts.append(
                f"<p style='color:{C_OK};'>Sin coincidencias: no aparece ninguno de los argumentos de la lista.</p>"
            )
        else:
            parts.append(
                f"<p style='color:{C_WARN};'><b>{len(res['findings'])} argumento(s) detectado(s)</b></p>"
            )
            for fnd in res["findings"]:
                block = (
                    f"<p style='margin:6px 0;'><span style='color:{C_WARN};'><b>[!] {_esc(fnd['flag'])}</b></span><br>"
                    f"<span style='color:#bdbdbd;'>{_esc(fnd['desc'])}</span><br>"
                    f"<span style='color:{C_DIM};'>Argumento:</span> {_mono(fnd['raw'])}<br>"
                )
                if fnd["paths"]:
                    block += "".join(_path_html(p) for p in fnd["paths"])
                block += "</p>"
                parts.append(block)

        parts.append(
            f"<p style='color:{C_DIM};margin-top:8px;'>Línea de comandos completa:<br>{_mono(res['cmd'])}</p>"
        )
        parts.append("<hr>")

    parts.append(
        f"<p style='color:{C_DIM};'><i>Los argumentos personalizados pueden tener usos legítimos. "
        f"Un argumento desconocido no confirma por sí solo el uso de cheats: verifica qué hace, "
        f"a qué archivo apunta y si existen otros indicadores que corroboren la sospecha.</i></p>"
    )
    return "".join(parts)


# --------------------------------------------------------------------------- #
#  Interfaz
# --------------------------------------------------------------------------- #
STYLE = f"""
QLabel {{ color: {C_TEXT}; background: transparent; }}
QLabel#subtitle {{ color: {C_DIM}; font-size: 12px; }}
QLabel#header {{ font-size: 18px; font-weight: 700; }}
QLabel#caption {{ color: {C_DIM}; font-size: 11px; }}
QLabel#timer {{
    font-family: Consolas, 'Courier New', monospace;
    font-size: 34px; font-weight: 700;
}}
QLabel#proc {{
    font-family: Consolas, 'Courier New', monospace; font-size: 13px;
}}
QLabel#status {{ color: {C_DIM}; font-size: 12px; }}

QTextBrowser {{
    background: transparent; color: {C_TEXT}; border: none;
    font-size: 12px; selection-background-color: #ffffff; selection-color: #000000;
}}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #ffffff; border-radius: 3px; min-height: 24px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
"""


class ColorButton(QPushButton):
    """Boton negro con borde y barra superior de color (estilo tarjeta)."""

    def __init__(self, text: str, color: str, height: int = 50, radius: int = 16, font_px: int = 15):
        super().__init__(text)
        self.accent = QColor(color)
        self.radius = radius
        self._hover = False
        self.setFixedHeight(height)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        font = QFont("Segoe UI")
        font.setPixelSize(font_px)
        font.setWeight(QFont.Weight.DemiBold)
        self.setFont(font)

    def enterEvent(self, event):
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        enabled = self.isEnabled()
        accent = self.accent if enabled else QColor("#444444")

        # fondo: negro, con un velo del color al pasar el raton
        fill = QColor(6, 6, 6)
        if enabled and (self._hover or self.isDown()):
            alpha = 70 if self.isDown() else 46
            fill = QColor(
                int(6 + (accent.red() - 6) * alpha / 255),
                int(6 + (accent.green() - 6) * alpha / 255),
                int(6 + (accent.blue() - 6) * alpha / 255),
            )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, self.radius, self.radius)

        # barra de color superior recortada a la forma del boton
        path = QPainterPath()
        path.addRoundedRect(rect, self.radius, self.radius)
        painter.setClipPath(path)
        grad = QLinearGradient(rect.left(), 0, rect.right(), 0)
        grad.setColorAt(0.0, accent.darker(135))
        grad.setColorAt(0.5, accent.lighter(120))
        grad.setColorAt(1.0, accent.darker(135))
        painter.fillRect(QRectF(rect.left(), rect.top(), rect.width(), 4.5 if self._hover else 3.5), grad)
        painter.setClipping(False)

        # borde del color del boton
        border = QColor(accent)
        border.setAlpha(255 if (self._hover and enabled) else 200)
        painter.setPen(QPen(border, 2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, self.radius, self.radius)

        # texto
        painter.setPen(QColor("#ffffff") if enabled else QColor("#5a5a5a"))
        painter.setFont(self.font())
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())


class Particle:
    __slots__ = ("x", "y", "vx", "vy", "r", "color", "phase")

    def __init__(self, w: float, h: float):
        self.x = random.uniform(0, w)
        self.y = random.uniform(0, h)
        angle = random.uniform(0, math.tau)
        speed = random.uniform(6, 22)  # px / segundo
        self.vx = math.cos(angle) * speed
        self.vy = math.sin(angle) * speed
        self.r = random.uniform(1.2, 2.8)
        self.color = QColor(random.choice(PARTICLE_COLORS))
        self.phase = random.uniform(0, math.tau)


class JvmFucker(QWidget):
    SIZE = 560
    MARGIN = 22  # espacio para el brillo exterior
    RADIUS = 34

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setStyleSheet(STYLE)

        self.scan_worker: ScanWorker | None = None
        self.dl_worker: DownloadWorker | None = None
        self._t0 = 0.0
        self.tick_timer = QTimer(self)
        self.tick_timer.timeout.connect(self._tick)

        # fondo de particulas
        inner = self.SIZE - 2 * self.MARGIN
        self._particles = [Particle(inner, inner) for _ in range(PARTICLE_COUNT)]
        self._last_frame = time.perf_counter()
        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._animate)
        self.anim_timer.start(33)

        root = QVBoxLayout(self)
        pad = self.MARGIN + 18
        root.setContentsMargins(pad, pad, pad, pad)
        self.stack = QStackedWidget()
        root.addWidget(self.stack)
        self.stack.addWidget(self._build_menu())
        self.stack.addWidget(self._build_scan())

        geo = self.screen().availableGeometry()
        self.move(geo.center() - self.rect().center())

    # -- pintado: cuadrado negro, esquinas redondeadas, borde blanco brillante -- #
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(self.MARGIN, self.MARGIN, -self.MARGIN, -self.MARGIN)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        for i in range(1, 9):  # brillo exterior
            painter.setPen(QPen(QColor(255, 255, 255, 15), i * 2.4))
            painter.drawRoundedRect(rect, self.RADIUS, self.RADIUS)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(0, 0, 0))
        painter.drawRoundedRect(rect, self.RADIUS, self.RADIUS)

        self._paint_particles(painter, rect)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255), 2.4))
        painter.drawRoundedRect(rect, self.RADIUS, self.RADIUS)

    # -- particulas animadas de fondo -- #
    def _animate(self):
        now = time.perf_counter()
        dt = min(now - self._last_frame, 0.1)
        self._last_frame = now
        size = self.SIZE - 2 * self.MARGIN
        for p in self._particles:
            p.x += p.vx * dt
            p.y += p.vy * dt
            p.phase += dt * 1.6
            if p.x < 0 or p.x > size:
                p.vx = -p.vx
                p.x = min(max(p.x, 0), size)
            if p.y < 0 or p.y > size:
                p.vy = -p.vy
                p.y = min(max(p.y, 0), size)
        self.update()

    def _paint_particles(self, painter: QPainter, rect: QRectF):
        dim = 0.45 if self.stack.currentIndex() == 1 else 1.0  # menos intensas tras el texto
        clip = QPainterPath()
        clip.addRoundedRect(rect.adjusted(2, 2, -2, -2), self.RADIUS - 2, self.RADIUS - 2)
        painter.save()
        painter.setClipPath(clip)
        painter.translate(rect.left(), rect.top())

        link_dist = 95.0
        parts = self._particles
        for i in range(len(parts)):
            a = parts[i]
            for j in range(i + 1, len(parts)):
                b = parts[j]
                dx, dy = a.x - b.x, a.y - b.y
                d2 = dx * dx + dy * dy
                if d2 < link_dist * link_dist:
                    alpha = int(70 * dim * (1 - math.sqrt(d2) / link_dist))
                    if alpha > 0:
                        line = QColor(a.color)
                        line.setAlpha(alpha)
                        painter.setPen(QPen(line, 1))
                        painter.drawLine(int(a.x), int(a.y), int(b.x), int(b.y))

        painter.setPen(Qt.PenStyle.NoPen)
        for p in parts:
            twinkle = 0.65 + 0.35 * math.sin(p.phase)
            dot = QColor(p.color)
            dot.setAlpha(int(200 * dim * twinkle))
            painter.setBrush(dot)
            painter.drawEllipse(QRectF(p.x - p.r, p.y - p.r, p.r * 2, p.r * 2))
        painter.restore()

    # -- arrastrar la ventana sin barra de titulo -- #
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self.windowHandle()
            if handle:
                handle.startSystemMove()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.stack.currentIndex() == 1:
            self.go_menu()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        for worker in (self.scan_worker, self.dl_worker):
            if worker is not None and worker.isRunning():
                worker.wait(3000)
        event.accept()

    # -- pagina: menu -- #
    def _build_menu(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(12)

        admin = is_admin()
        badge = QLabel("● ADMIN" if admin else "○ SIN ADMIN")
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setStyleSheet(f"color: {C_OK if admin else C_DIM}; font-size: 11px; font-weight: 600;")
        badge.setToolTip(
            "Ejecutando como administrador."
            if admin
            else "Algunos procesos solo pueden leerse ejecutando la herramienta como administrador."
        )
        lay.addWidget(badge)

        title = QLabel("JVM FUCKER")
        title_font = QFont("Segoe UI", 30)
        title_font.setWeight(QFont.Weight.Black)
        title_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 5)
        title.setFont(title_font)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(title)

        subtitle = QLabel("screenshare toolkit")
        subtitle.setObjectName("subtitle")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(subtitle)

        lay.addSpacing(14)

        self.btn_scan = self._menu_button("1   ·   Escaneo de Java", COL_SCAN, self.start_scan)
        self.btn_inspector = self._menu_button(
            "2   ·   JVM-Inspector", COL_INSPECTOR, self.open_jvm_inspector
        )
        self.btn_journal = self._menu_button(
            "3   ·   Journal Trace", COL_JOURNAL, self.open_journal_trace
        )
        self.btn_exit = self._menu_button("4   ·   Exit", COL_EXIT, self.close)
        for btn in (self.btn_scan, self.btn_inspector, self.btn_journal, self.btn_exit):
            lay.addWidget(btn)

        lay.addStretch(1)
        self.menu_status = QLabel("")
        self.menu_status.setObjectName("status")
        self.menu_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.menu_status.setWordWrap(True)
        self.menu_status.setMinimumHeight(34)
        lay.addWidget(self.menu_status)
        return page

    def _menu_button(self, text: str, color: str, slot) -> ColorButton:
        btn = ColorButton(text, color)
        btn.clicked.connect(slot)
        return btn

    def _set_status(self, text: str):
        self.menu_status.setText(text)

    # -- pagina: escaneo -- #
    def _build_scan(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)

        header = QLabel("ESCANEO DE JAVA")
        header.setObjectName("header")
        lay.addWidget(header)

        self.scan_state = QLabel("")
        self.scan_state.setObjectName("status")
        lay.addWidget(self.scan_state)

        self.lbl_proc = QLabel("PID  —\nInicio  —")
        self.lbl_proc.setObjectName("proc")
        self.lbl_proc.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.lbl_proc)

        caption = QLabel("TIEMPO ESCANEANDO")
        caption.setObjectName("caption")
        lay.addWidget(caption)
        self.lbl_timer = QLabel("00:00.0")
        self.lbl_timer.setObjectName("timer")
        lay.addWidget(self.lbl_timer)

        self.results = QTextBrowser()
        self.results.setOpenLinks(False)
        self.results.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        lay.addWidget(self.results, 1)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.btn_back = ColorButton("Volver", COL_BACK, height=40, radius=12, font_px=13)
        self.btn_rescan = ColorButton("Reescanear", COL_SCAN, height=40, radius=12, font_px=13)
        for btn in (self.btn_back, self.btn_rescan):
            row.addWidget(btn)
        self.btn_back.clicked.connect(self.go_menu)
        self.btn_rescan.clicked.connect(self.start_scan)
        lay.addLayout(row)
        return page

    # -- acciones -- #
    def go_menu(self):
        self.stack.setCurrentIndex(0)

    def start_scan(self):
        if self.scan_worker is not None and self.scan_worker.isRunning():
            return
        self.stack.setCurrentIndex(1)
        self.results.clear()
        self.lbl_proc.setText("PID  —\nInicio  —")
        self.scan_state.setText(f"Escaneando procesos {', '.join(PROCESS_NAMES)}…")
        self.lbl_timer.setText("00:00.0")
        self.btn_rescan.setEnabled(False)

        self._t0 = time.perf_counter()
        self.tick_timer.start(50)

        self.scan_worker = ScanWorker()
        self.scan_worker.found.connect(self._on_found)
        self.scan_worker.scan_done.connect(self._on_scan_done)
        self.scan_worker.start()

    def _tick(self):
        self.lbl_timer.setText(format_elapsed(time.perf_counter() - self._t0))

    def _on_found(self, procs: list):
        if not procs:
            self.lbl_proc.setText("PID  —\nInicio  —")
            return
        lines = [f"PID  {p['Pid']}   ·   Inicio  {p['Start'] or '—'}" for p in procs]
        self.lbl_proc.setText("\n".join(lines))
        self.scan_state.setText("Proceso localizado, analizando argumentos…")

    def _on_scan_done(self, results: list, error: str):
        self.tick_timer.stop()
        self.lbl_timer.setText(format_elapsed(time.perf_counter() - self._t0))
        self.btn_rescan.setEnabled(True)
        if error:
            self.scan_state.setText("Escaneo fallido.")
        else:
            self.scan_state.setText("Escaneo finalizado.")
        self.results.setHtml(build_results_html(results, error))

    def open_jvm_inspector(self):
        if not IS_WINDOWS:
            self._set_status("Esta opción solo funciona en Windows.")
            return
        # El comando se guarda en un .bat temporal: evita problemas de comillas / pipes al
        # pasarlo por ShellExecute + cmd /k. El CMD queda abierto al terminar.
        try:
            bat = os.path.join(tempfile.mkdtemp(prefix="JVMFucker_"), "jvm_inspector.bat")
            with open(bat, "w", encoding="ascii", newline="\r\n") as fh:
                fh.write("@echo off\n")
                fh.write("title JVM-Inspector\n")
                fh.write(f"powershell -command \"irm '{JVM_INSPECTOR_URL}' | iex\"\n")
        except OSError as exc:
            self._set_status(f"No se pudo preparar el script: {exc}")
            return
        code = run_elevated("cmd.exe", f'/k call "{bat}"')
        if code > 32:
            self._set_status("CMD de administrador abierto: ejecutando JVM-Inspector.")
        else:
            self._set_status(f"No se pudo abrir el CMD como administrador (código {code}; 5 = UAC cancelado).")

    def open_journal_trace(self):
        if not IS_WINDOWS:
            self._set_status("Esta opción solo funciona en Windows.")
            return
        if self.dl_worker is not None and self.dl_worker.isRunning():
            return
        self.btn_journal.setEnabled(False)
        self._set_status("Descargando Journal Trace…")
        self.dl_worker = DownloadWorker()
        self.dl_worker.progress.connect(self._on_dl_progress)
        self.dl_worker.done.connect(self._on_dl_done)
        self.dl_worker.start()

    def _on_dl_progress(self, pct: int):
        self._set_status("Descargando Journal Trace…" + (f" {pct}%" if pct >= 0 else ""))

    def _on_dl_done(self, path: str, error: str):
        self.btn_journal.setEnabled(True)
        if error or not path:
            self._set_status("No se pudo descargar automáticamente. Abriendo la página de releases…")
            webbrowser.open(JOURNAL_RELEASES_PAGE)
            return
        code = run_elevated(path, "", os.path.dirname(path))
        self._set_status(
            "Journal Trace abierto como administrador."
            if code > 32
            else f"Descargado, pero no se pudo abrir como administrador (código {code})."
        )


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setFont(QFont("Segoe UI", 10))
    window = JvmFucker()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
