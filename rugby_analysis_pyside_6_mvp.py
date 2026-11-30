import sys
import os
import json
from copy import deepcopy
import subprocess
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlparse
from collections import Counter
import math
import time
from functools import wraps, lru_cache
from datetime import datetime

import cv2


def calculation_batch(method):
    """Reuse derived values only during one synchronous, read-only refresh."""
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        if getattr(self, '_calculation_cache', None) is not None:
            return method(self, *args, **kwargs)
        self._calculation_cache = {}
        try:
            return method(self, *args, **kwargs)
        finally:
            self._calculation_cache = None
    return wrapped


def batch_value(method):
    @wraps(method)
    def wrapped(self):
        cache = getattr(self, '_calculation_cache', None)
        if cache is None:
            return method(self)
        key = (method.__name__, self.stats_period)
        if key not in cache:
            cache[key] = method(self)
        return cache[key]
    return wrapped

from PySide6.QtCore import Qt, QTimer, QEventLoop
from PySide6.QtGui import QAction, QShortcut, QKeySequence, QImage, QPixmap, QPainter, QColor, QPen, QBrush, QFont
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QFileDialog,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QGroupBox,
    QMessageBox,
    QSlider,
    QComboBox,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QTabWidget,
    QSplitter,
    QStackedWidget,
    QFrame,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QDialog,
    QFormLayout,
    QColorDialog,
    QInputDialog,
    QProgressDialog,
    QScrollArea,
    QSizePolicy,
)
from openpyxl import Workbook
from individual import IndividualMixin, CODING_STYLE, LABELS
from action_history import ActionHistory, ActionEditor


def youtube_tool(name):
    found = shutil.which(name)
    if found:
        return found
    # WinGet can have installed a tool after the GUI inherited its PATH.
    packages = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    patterns = {"yt-dlp": "yt-dlp.yt-dlp_*/yt-dlp.exe", "deno": "DenoLand.Deno_*/deno.exe",
                "ffmpeg": "yt-dlp.FFmpeg_*/**/ffmpeg.exe"}
    matches = sorted(packages.glob(patterns.get(name, "__not_found__"))) if packages.is_dir() else []
    return str(matches[-1]) if matches else None


def youtube_download_command(url, video_dir, manifest):
    url = url.strip().strip('"<>')
    host = (urlparse(url).hostname or "").lower()
    if urlparse(url).scheme not in ("http", "https") or not (host == "youtu.be" or host == "youtube.com" or host.endswith(".youtube.com")):
        raise ValueError("Colle une adresse YouTube complète commençant par https://.")
    executable = youtube_tool("yt-dlp")
    if executable:
        cmd = [executable]
    elif not getattr(sys, "frozen", False):
        cmd = [sys.executable, "-m", "yt_dlp"]
    else:
        raise RuntimeError("yt-dlp est introuvable. Installer yt-dlp puis relancer RugbyAnalytics.")
    ffmpeg = youtube_tool("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg est introuvable ; il est nécessaire à la fusion de la vidéo et du son.")
    cmd += ["--ignore-config", "--no-playlist", "--newline", "--encoding", "utf-8",
            "--socket-timeout", "30", "--ffmpeg-location", ffmpeg,
            "-f", "bv*[height<=1080][vcodec^=avc1]+ba[acodec^=mp4a]/b[height<=1080][vcodec^=avc1]/bv*[height<=1080]+ba/b[height<=1080]", "--merge-output-format", "mp4",
            "--print-to-file", "after_move:%(filepath)s", manifest,
            "-o", os.path.join(video_dir, "%(title).80s [%(id)s] - codage-1080p.%(ext)s")]
    deno = youtube_tool("deno")
    node = youtube_tool("node") if not deno else None
    if deno or node:
        cmd += ["--js-runtimes", ("deno:" + deno) if deno else ("node:" + node)]
    cmd += ["--", url]
    return cmd


def youtube_downloaded_path(manifest):
    if not Path(manifest).is_file():
        raise RuntimeError("Le téléchargement n’a pas communiqué de fichier vidéo. Aucun ancien fichier n’a été ouvert.")
    paths = [line.strip() for line in Path(manifest).read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if not paths or not Path(paths[-1]).is_file() or Path(paths[-1]).suffix.lower() not in (".mp4", ".mkv", ".webm"):
        raise RuntimeError("Le fichier vidéo indiqué par le téléchargement est introuvable.")
    return paths[-1]


# ============================================================
# Utils temps
# ============================================================
def contrast_text(color):
    c = QColor(color)
    channels = [c.redF(), c.greenF(), c.blueF()]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
    luminance = sum(v * w for v, w in zip(linear, (0.2126, 0.7152, 0.0722)))
    return "#172d42" if luminance > 0.35 else "#ffffff"


def chart_ink(color):
    c = QColor(color)
    return "#64748b" if min(c.red(), c.green(), c.blue()) > 205 else c.name()


def format_mmss(t: float) -> str:
    minutes = int(t // 60)
    secondes = int(t % 60)
    return f"{minutes:02d}:{secondes:02d}"


def parse_mmss(s: str) -> float:
    if not isinstance(s, str):
        return 0.0
    return parsed_timestamp(s)


@lru_cache(maxsize=8192)
def parsed_timestamp(s: str) -> float:
    try:
        m, s2 = s.split(":")
        return int(m) * 60 + int(s2)
    except Exception:
        return 0.0


def safe_filename(name: str) -> str:
    forbidden = '<>:"/\\|?*'
    out = "".join("_" if c in forbidden else c for c in name)
    return out.strip().replace(" ", "_") or "match"


# ============================================================
# Dialogue infos match
# ============================================================
class MatchInfoDialog(QDialog):
    def __init__(self, parent=None, default_name="Nouveau match", default_date=None, teams_only=False):
        super().__init__(parent)
        self.setWindowTitle("Informations du match")
        self.setMinimumWidth(460)

        self.home_color = "#2563eb"
        self.away_color = "#dc2626"

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.match_name_input = QLineEdit(default_name)
        self.match_date_input = QLineEdit(default_date or datetime.now().strftime("%d/%m/%Y"))
        self.home_input = QLineEdit("Domicile")
        self.away_input = QLineEdit("Extérieur")

        self.btn_home_color = QPushButton("Couleur domicile")
        self.btn_away_color = QPushButton("Couleur extérieur")
        self.btn_home_color.clicked.connect(self.choose_home_color)
        self.btn_away_color.clicked.connect(self.choose_away_color)
        self.update_color_buttons()

        if not teams_only:
            form.addRow("Nom du match", self.match_name_input)
            form.addRow("Date", self.match_date_input)
        form.addRow("Équipe domicile", self.home_input)
        form.addRow("Équipe extérieure", self.away_input)
        form.addRow("Couleur domicile", self.btn_home_color)
        form.addRow("Couleur extérieur", self.btn_away_color)
        swap_colors = QPushButton("Inverser les couleurs")
        swap_colors.clicked.connect(self.swap_colors)
        form.addRow(swap_colors)

        layout.addLayout(form)

        buttons = QHBoxLayout()
        btn_cancel = QPushButton("Annuler")
        btn_ok = QPushButton("Enregistrer" if teams_only else "Continuer")
        btn_cancel.clicked.connect(self.reject)
        btn_ok.clicked.connect(self.accept)
        buttons.addWidget(btn_cancel)
        buttons.addWidget(btn_ok)
        layout.addLayout(buttons)

    def swap_colors(self):
        self.home_color, self.away_color = self.away_color, self.home_color
        self.update_color_buttons()

    def update_color_buttons(self):
        self.btn_home_color.setStyleSheet(f"background-color: {self.home_color}; color: {contrast_text(self.home_color)}; padding: 8px;")
        self.btn_away_color.setStyleSheet(f"background-color: {self.away_color}; color: {contrast_text(self.away_color)}; padding: 8px;")

    def choose_home_color(self):
        color = QColorDialog.getColor(parent=self)
        if color.isValid():
            self.home_color = color.name()
            self.update_color_buttons()

    def choose_away_color(self):
        color = QColorDialog.getColor(parent=self)
        if color.isValid():
            self.away_color = color.name()
            self.update_color_buttons()

    def data(self):
        return {
            "match_name": self.match_name_input.text().strip() or "Nouveau match",
            "match_date": self.match_date_input.text().strip() or datetime.now().strftime("%d/%m/%Y"),
            "home_team": self.home_input.text().strip() or "Domicile",
            "away_team": self.away_input.text().strip() or "Extérieur",
            "home_color": self.home_color,
            "away_color": self.away_color,
        }


# ============================================================
# Widgets dashboard simples en PySide6
# ============================================================
class DashboardCard(QFrame):
    def __init__(self, title="", value="", color="#1f2aa0", parent=None):
        super().__init__(parent)
        self.color = color
        self.apply_color()
        self.setMinimumHeight(86)
        layout = QVBoxLayout(self)
        self.title_label = QLabel(title)
        self.title_label.setAlignment(Qt.AlignCenter)
        self.title_label.setStyleSheet("font-size: 15px; font-weight: bold;")
        self.value_label = QLabel(value)
        self.value_label.setAlignment(Qt.AlignCenter)
        self.value_label.setStyleSheet("font-size: 28px; font-weight: bold;")
        layout.addWidget(self.title_label)
        layout.addWidget(self.value_label)

    def apply_color(self):
        self.setStyleSheet(f"""
            QFrame {{
                background-color: {self.color};
                border: 1px solid rgba(255,255,255,160);
                border-radius: 6px;
            }}
            QLabel {{ color: {contrast_text(self.color)}; }}
        """)

    def set_color(self, color):
        self.color = color
        self.apply_color()

    def set_data(self, title, value):
        self.title_label.setText(title)
        self.value_label.setText(str(value))


class DuoKpiCard(QFrame):
    def __init__(self, title="", parent=None):
        super().__init__(parent)
        self.color_a = "#2563eb"
        self.color_b = "#dc2626"
        self.setStyleSheet("""
            QFrame {
                background-color: #111f8a;
                border: 1px solid rgba(255,255,255,160);
                border-radius: 6px;
            }
            QLabel { color: white; }
        """)
        self.setMinimumHeight(112)
        layout = QVBoxLayout(self)
        self.title_label = QLabel(title)
        self.title_label.setAlignment(Qt.AlignCenter)
        self.title_label.setStyleSheet("font-size: 15px; font-weight: bold;")
        layout.addWidget(self.title_label)

        row = QHBoxLayout()
        self.left_label = QLabel("0")
        self.right_label = QLabel("0")
        for lbl in [self.left_label, self.right_label]:
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setMinimumHeight(52)
            lbl.setStyleSheet("font-size: 26px; font-weight: bold; border-radius: 4px;")
        row.addWidget(self.left_label)
        row.addWidget(self.right_label)
        layout.addLayout(row)

    def set_data(self, title, left_value, right_value, left_color, right_color):
        self.title_label.setText(title)
        self.left_label.setText(str(left_value))
        self.right_label.setText(str(right_value))
        self.left_label.setStyleSheet(f"background-color: {left_color}; color: {contrast_text(left_color)}; font-size: 26px; font-weight: bold; border-radius: 4px;")
        self.right_label.setStyleSheet(f"background-color: {right_color}; color: {contrast_text(right_color)}; font-size: 26px; font-weight: bold; border-radius: 4px;")


class PieCompareWidget(QWidget):
    def __init__(self, title="", parent=None):
        super().__init__(parent)
        self.title = title
        self.label_a = "Domicile"
        self.label_b = "Extérieur"
        self.value_a = 0.0
        self.value_b = 0.0
        self.color_a = QColor("#1f2aa0")
        self.color_b = QColor("#00f000")
        self.setMinimumHeight(260)

    def set_data(self, title, label_a, value_a, color_a, label_b, value_b, color_b):
        self.title = title
        self.label_a = label_a
        self.label_b = label_b
        self.value_a = float(value_a or 0)
        self.value_b = float(value_b or 0)
        self.color_a = QColor(color_a)
        self.color_b = QColor(color_b)
        self.update()

    def _draw_percent_label(self, painter, center_x, center_y, radius, angle_deg, text, color):
        rad = math.radians(angle_deg)
        x = center_x + math.cos(rad) * radius
        y = center_y - math.sin(rad) * radius
        label_rect = QRectSafe(x - 28, y - 14, 56, 28)
        painter.setPen(QPen(QColor(chart_ink(color)), 2))
        painter.setBrush(QBrush(QColor("white")))
        painter.drawRoundedRect(label_rect, 6, 6)
        painter.setPen(QColor("#111"))
        painter.setFont(QFont("Segoe UI", 12, QFont.Bold))
        painter.drawText(label_rect, Qt.AlignCenter, text)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect()
        painter.fillRect(rect, QColor("white"))

        painter.setPen(QColor("#222"))
        painter.setFont(QFont("Segoe UI", 15, QFont.Bold))
        painter.drawText(rect.adjusted(0, 8, 0, 0), Qt.AlignHCenter | Qt.AlignTop, self.title)

        total = self.value_a + self.value_b
        if total <= 0:
            painter.setFont(QFont("Segoe UI", 11))
            painter.drawText(rect, Qt.AlignCenter, "Aucune donnée")
            return

        size = min(rect.width(), rect.height()) - 95
        x = (rect.width() - size) // 2
        y = 58
        pie_rect = QRectSafe(x, y, size, size)
        cx = x + size / 2
        cy = y + size / 2
        radius = size * 0.62

        a_ratio = self.value_a / total
        angle_a_units = int(360 * a_ratio * 16)

        # Part A : démarre en haut et tourne dans le sens horaire.
        painter.setPen(QPen(QColor(chart_ink(self.color_a)), 1))
        painter.setBrush(QBrush(self.color_a))
        painter.drawPie(pie_rect, 90 * 16, -angle_a_units)

        # Part B : reste du camembert.
        painter.setPen(QPen(QColor(chart_ink(self.color_b)), 1))
        painter.setBrush(QBrush(self.color_b))
        painter.drawPie(pie_rect, 90 * 16 - angle_a_units, -(360 * 16 - angle_a_units))

        pct_a = int(round(100 * self.value_a / total))
        pct_b = 100 - pct_a

        # Angles milieu des parts, en degrés visuels.
        mid_a = 90 - (360 * a_ratio) / 2
        mid_b = 90 - (360 * a_ratio) - (360 * (1 - a_ratio)) / 2
        self._draw_percent_label(painter, cx, cy, radius, mid_a, f"{pct_a}%", self.color_a)
        self._draw_percent_label(painter, cx, cy, radius, mid_b, f"{pct_b}%", self.color_b)


class EventTimelineWidget(QWidget):
    def __init__(self, seek_callback=None, parent=None):
        super().__init__(parent)
        self.seek_callback = seek_callback
        self.total_seconds = 0.0
        self.items = []
        self.hitboxes = []
        self.home_team = "Domicile"
        self.away_team = "Extérieur"
        self.home_color = "#2563eb"
        self.away_color = "#dc2626"
        self.setMinimumHeight(92)
        self.setStyleSheet("background-color: white;")

    def set_data(self, events, score_events, total_seconds, home_color, away_color, home_team="Domicile", away_team="Extérieur"):
        self.total_seconds = max(1.0, float(total_seconds or 1.0))
        self.home_color = home_color
        self.away_color = away_color
        self.home_team = home_team
        self.away_team = away_team
        items = []

        for ev in events:
            if ev.get("event") == "mi_temps":
                label = "MT"
                team = "neutral"
                color = "#111827"
            else:
                mapping = {
                    "touche_gagnee": "T+",
                    "touche_obtenue": "To",
                    "touche_perdue": "T-",
                    "melee": "M",
                    "penalite": "P",
                }
                label = mapping.get(ev.get("event"), "E")
                team = ev.get("team")
                color = home_color if team == "home" else away_color if team == "away" else "#111827"
            items.append({"time": parse_mmss(ev.get("time_mmss", "00:00")), "label": label, "color": color, "team": team})

        for ev in score_events:
            pts = int(ev.get("points", 0))
            label = "E" if pts == 5 else "+3" if pts == 3 else "+2"
            team = ev.get("team")
            color = home_color if team == "home" else away_color
            items.append({"time": parse_mmss(ev.get("time_mmss", "00:00")), "label": label, "color": color, "team": team})

        self.items = sorted(items, key=lambda x: x["time"])
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect()
        painter.fillRect(rect, QColor("white"))
        self.hitboxes = []

        left_label_w = 90
        left = left_label_w + 12
        right = rect.width() - 18
        y_home = 36
        y_away = 70

        painter.setPen(QColor("#111"))
        painter.setFont(QFont("Segoe UI", 9, QFont.Bold))
        painter.drawText(QRectSafe(10, 4, 220, 18), Qt.AlignLeft, "Timeline événements")

        # Libellés équipes
        painter.setFont(QFont("Segoe UI", 9, QFont.Bold))
        painter.setPen(QColor(chart_ink(self.home_color)))
        painter.drawText(QRectSafe(8, y_home - 10, left_label_w, 22), Qt.AlignLeft | Qt.AlignVCenter, self.home_team)
        painter.setPen(QColor(chart_ink(self.away_color)))
        painter.drawText(QRectSafe(8, y_away - 10, left_label_w, 22), Qt.AlignLeft | Qt.AlignVCenter, self.away_team)

        # Deux lignes
        painter.setPen(QPen(QColor("#9ca3af"), 3))
        painter.drawLine(left, y_home, right, y_home)
        painter.drawLine(left, y_away, right, y_away)

        last_x_by_team = {"home": -999, "away": -999, "neutral": -999}
        offset_toggle = {"home": 1, "away": 1, "neutral": 1}

        for item in self.items:
            team = item.get("team") if item.get("team") in ("home", "away") else "neutral"

            if team == "home":
                base_y = y_home
            elif team == "away":
                base_y = y_away
            else:
                base_y = (y_home + y_away) // 2

            x = left + (right - left) * (item["time"] / self.total_seconds)

            # Si deux events sont très proches, on décale légèrement le marqueur
            # pour éviter la superposition et faciliter le clic.
            if abs(x - last_x_by_team[team]) < 26:
                y = base_y + (10 * offset_toggle[team])
                offset_toggle[team] *= -1
            else:
                y = base_y
                offset_toggle[team] = 1

            last_x_by_team[team] = x

            box = QRectSafe(x - 11, y - 11, 22, 22)
            painter.setPen(QPen(QColor(chart_ink(item["color"])), 1))
            painter.setBrush(QBrush(QColor(item["color"])))
            painter.drawRoundedRect(box, 5, 5)
            painter.setPen(QColor(contrast_text(item["color"])))
            painter.setFont(QFont("Segoe UI", 6, QFont.Bold))
            painter.drawText(box, Qt.AlignCenter, item["label"])
            # Hitbox volontairement un peu plus grande que le marqueur
            self.hitboxes.append((QRectSafe(x - 15, y - 15, 30, 30), item["time"]))

    def mousePressEvent(self, event):
        pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
        for box, seconds in self.hitboxes:
            if box.contains(pos):
                if self.seek_callback:
                    self.seek_callback(seconds)
                return


class ScoreEvolutionWidget(QWidget):
    def __init__(self, title="Évolution du score", parent=None):
        super().__init__(parent)
        self.title = title
        self.series = []
        self.home_color = QColor("#2563eb")
        self.away_color = QColor("#dc2626")
        self.setMinimumHeight(250)

    def set_data(self, series, home_color="#2563eb", away_color="#dc2626"):
        self.series = list(series or [])
        self.home_color = QColor(chart_ink(home_color))
        self.away_color = QColor(chart_ink(away_color))
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect()
        painter.fillRect(rect, QColor("#f8fafc"))

        painter.setPen(QColor("#111827"))
        painter.setFont(QFont("Segoe UI", 16, QFont.Bold))
        painter.drawText(rect.adjusted(0, 8, 0, 0), Qt.AlignHCenter | Qt.AlignTop, self.title)

        if not self.series:
            painter.setFont(QFont("Segoe UI", 12))
            painter.drawText(rect, Qt.AlignCenter, "Aucune donnée")
            return

        left = 55
        right = rect.width() - 60
        top = 45
        bottom = rect.height() - 42
        total_time = max(1.0, max(item["time"] for item in self.series))
        max_score = max(1, max(item["home"] for item in self.series), max(item["away"] for item in self.series))

        painter.setPen(QPen(QColor("#94a3b8"), 1))
        for i in range(0, max_score + 1):
            y = bottom - (i / max_score) * (bottom - top)
            painter.drawLine(left, int(y), right, int(y))
            painter.setFont(QFont("Segoe UI", 9))
            painter.drawText(QRectSafe(left - 28, int(y) - 8, 22, 18), Qt.AlignRight, str(i))

        painter.setPen(QPen(QColor("#cbd5e1"), 1))
        painter.drawLine(left, bottom, right, bottom)
        painter.drawLine(left, top, left, bottom)

        home_points = []
        away_points = []
        for item in self.series:
            x = left + (item["time"] / total_time) * (right - left)
            y_home = bottom - (item["home"] / max_score) * (bottom - top)
            y_away = bottom - (item["away"] / max_score) * (bottom - top)
            home_points.append((x, y_home))
            away_points.append((x, y_away))

        if len(home_points) >= 2:
            painter.setPen(QPen(self.home_color, 3))
            for i in range(len(home_points) - 1):
                x1, y1 = home_points[i]
                x2, y2 = home_points[i + 1]
                painter.drawLine(int(x1), int(y1), int(x2), int(y2))

        if len(away_points) >= 2:
            painter.setPen(QPen(self.away_color, 3))
            for i in range(len(away_points) - 1):
                x1, y1 = away_points[i]
                x2, y2 = away_points[i + 1]
                painter.drawLine(int(x1), int(y1), int(x2), int(y2))

        painter.setPen(QColor("#111827"))
        painter.setFont(QFont("Segoe UI", 10, QFont.Bold))
        painter.drawText(QRectSafe(right - 110, top + 4, 100, 18), Qt.AlignRight, "Temps")

        painter.setPen(self.home_color)
        painter.drawText(QRectSafe(right - 130, top + 22, 90, 18), Qt.AlignRight, "Domicile")
        painter.setPen(self.away_color)
        painter.drawText(QRectSafe(right - 130, top + 42, 90, 18), Qt.AlignRight, "Extérieur")

        # Ajout d'un point final sur chaque courbe pour mieux voir le score final
        if home_points:
            x, y = home_points[-1]
            painter.setPen(QPen(self.home_color, 2))
            painter.setBrush(QBrush(self.home_color))
            painter.drawEllipse(int(x) - 4, int(y) - 4, 8, 8)
            # draw final home score value
            painter.setFont(QFont("Segoe UI", 10, QFont.Bold))
            painter.setPen(self.home_color)
            painter.drawText(QRectSafe(int(x) + 6, int(y) - 10, 40, 20), Qt.AlignLeft, str(self.series[-1]["home"]))
        if away_points:
            x, y = away_points[-1]
            painter.setPen(QPen(self.away_color, 2))
            painter.setBrush(QBrush(self.away_color))
            painter.drawEllipse(int(x) - 4, int(y) - 4, 8, 8)
            # draw final away score value
            painter.setFont(QFont("Segoe UI", 10, QFont.Bold))
            painter.setPen(self.away_color)
            painter.drawText(QRectSafe(int(x) + 6, int(y) - 10, 40, 20), Qt.AlignLeft, str(self.series[-1]["away"]))

        # draw x-axis labels (start and end time)
        painter.setFont(QFont("Segoe UI", 9))
        painter.setPen(QColor("#111827"))
        # start time
        painter.drawText(QRectSafe(left - 10, bottom + 6, 40, 18), Qt.AlignLeft, "0:00")
        # end time formatted mm:ss
        end_seconds = int(total_time)
        mm = end_seconds // 60
        ss = end_seconds % 60
        painter.drawText(QRectSafe(right - 40, bottom + 6, 60, 18), Qt.AlignRight, f"{mm}:{ss:02d}")


class SequenceDistributionWidget(QWidget):
    def __init__(self, title="Répartition des séquences", parent=None):
        super().__init__(parent)
        self.title = title
        self.categories = []
        self.counts = []
        self.minutes = []
        self.bar_color = QColor("#ee6a32")
        self.line_color = QColor("#000000")
        self.setMinimumHeight(380)

    def set_data(self, categories, counts, minutes):
        self.categories = categories
        self.counts = [float(v or 0) for v in counts]
        self.minutes = [float(v or 0) for v in minutes]
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect()
        painter.fillRect(rect, QColor("#19279b"))

        painter.setPen(QColor("white"))
        painter.setFont(QFont("Segoe UI", 17, QFont.Bold))
        painter.drawText(rect.adjusted(0, 8, 0, 0), Qt.AlignHCenter | Qt.AlignTop, self.title)

        if not self.categories:
            painter.setFont(QFont("Segoe UI", 12))
            painter.drawText(rect, Qt.AlignCenter, "Aucune donnée")
            return

        left = 55
        right = rect.width() - 45
        top = 55
        bottom = rect.height() - 70
        chart_w = right - left
        chart_h = bottom - top

        max_count = max(self.counts + [1])
        max_min = max(self.minutes + [1])
        group_w = chart_w / len(self.categories)
        bar_w = min(95, group_w * 0.55)

        points = []
        painter.setFont(QFont("Segoe UI", 11, QFont.Bold))

        for i, cat in enumerate(self.categories):
            cx = left + group_w * i + group_w / 2

            bar_h = chart_h * self.counts[i] / max_count
            x = int(cx - bar_w / 2)
            y = int(bottom - bar_h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(self.bar_color))
            painter.drawRect(x, y, int(bar_w), int(bar_h))

            painter.setPen(QColor("#f97316"))
            painter.setBrush(QBrush(QColor("#dbe4ff")))
            label_rect = QRectSafe(cx - 18, y - 30, 36, 24)
            painter.drawRoundedRect(label_rect, 4, 4)
            painter.drawText(label_rect, Qt.AlignCenter, str(int(self.counts[i])))

            line_y = bottom - (chart_h * self.minutes[i] / max_min)
            points.append((int(cx), int(line_y)))

            painter.setPen(QColor("black"))
            painter.setFont(QFont("Segoe UI", 12))
            painter.drawText(QRectSafe(cx - group_w / 2, bottom + 10, group_w, 28), Qt.AlignCenter, cat)

        if len(points) >= 2:
            painter.setPen(QPen(self.line_color, 3))
            for i in range(len(points) - 1):
                painter.drawLine(points[i][0], points[i][1], points[i + 1][0], points[i + 1][1])

        painter.setFont(QFont("Segoe UI", 11, QFont.Bold))
        for i, (x, y) in enumerate(points):
            txt = f"{self.minutes[i]:.1f}".replace(".", ",")
            painter.setPen(QColor("black"))
            painter.setBrush(QBrush(QColor("#f5e7dd")))
            label_rect = QRectSafe(x - 22, y - 16, 44, 24)
            painter.drawRoundedRect(label_rect, 4, 4)
            painter.drawText(label_rect, Qt.AlignCenter, txt)

        # Légende
        legend_y = rect.height() - 30
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(self.bar_color))
        painter.drawEllipse(QRectSafe(rect.width() / 2 - 120, legend_y, 10, 10))
        painter.setBrush(QBrush(self.line_color))
        painter.drawEllipse(QRectSafe(rect.width() / 2 - 20, legend_y, 10, 10))
        painter.setPen(QColor("black"))
        painter.setFont(QFont("Segoe UI", 10))
        painter.drawText(QRectSafe(rect.width() / 2 - 105, legend_y - 4, 100, 20), Qt.AlignLeft, "Nb séquences")
        painter.drawText(QRectSafe(rect.width() / 2 - 5, legend_y - 4, 130, 20), Qt.AlignLeft, "Temps total min")


class BarCompareWidget(QWidget):
    def __init__(self, title="", parent=None):
        super().__init__(parent)
        self.title = title
        self.categories = []
        self.values_a = []
        self.values_b = []
        self.label_a = "Domicile"
        self.label_b = "Extérieur"
        self.color_a = QColor("#1f2aa0")
        self.color_b = QColor("#00f000")
        self.setMinimumHeight(300)

    def set_data(self, title, categories, label_a, values_a, color_a, label_b, values_b, color_b):
        self.title = title
        self.categories = categories
        self.label_a = label_a
        self.values_a = [float(v or 0) for v in values_a]
        self.color_a = QColor(color_a)
        self.label_b = label_b
        self.values_b = [float(v or 0) for v in values_b]
        self.color_b = QColor(color_b)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect()
        painter.fillRect(rect, QColor("white"))
        painter.setPen(QColor("#222"))
        painter.setFont(QFont("Segoe UI", 15, QFont.Bold))
        painter.drawText(rect.adjusted(0, 8, 0, 0), Qt.AlignHCenter | Qt.AlignTop, self.title)

        if not self.categories:
            painter.drawText(rect, Qt.AlignCenter, "Aucune donnée")
            return

        max_val = max(self.values_a + self.values_b + [1])
        chart_top = 60
        chart_bottom = rect.height() - 45
        chart_h = chart_bottom - chart_top
        group_w = rect.width() / max(1, len(self.categories))
        bar_w = min(46, group_w / 4)

        painter.setFont(QFont("Segoe UI", 10, QFont.Bold))
        for i, cat in enumerate(self.categories):
            cx = int(group_w * i + group_w / 2)
            h_a = int(chart_h * self.values_a[i] / max_val)
            h_b = int(chart_h * self.values_b[i] / max_val)
            x_a = int(cx - bar_w - 4)
            x_b = int(cx + 4)
            y_a = chart_bottom - h_a
            y_b = chart_bottom - h_b

            painter.setPen(QPen(QColor(chart_ink(self.color_a)), 1))
            painter.setBrush(QBrush(self.color_a))
            painter.drawRect(x_a, y_a, int(bar_w), h_a)
            painter.setPen(QPen(QColor(chart_ink(self.color_b)), 1))
            painter.setBrush(QBrush(self.color_b))
            painter.drawRect(x_b, y_b, int(bar_w), h_b)

            painter.setPen(QColor("#111"))
            painter.drawText(x_a, y_a - 18, int(bar_w), 18, Qt.AlignCenter, str(int(self.values_a[i])))
            painter.drawText(x_b, y_b - 18, int(bar_w), 18, Qt.AlignCenter, str(int(self.values_b[i])))
            painter.drawText(int(group_w * i), chart_bottom + 6, int(group_w), 22, Qt.AlignCenter, cat)


def QRectSafe(x, y, w, h):
    from PySide6.QtCore import QRect
    return QRect(int(x), int(y), int(w), int(h))


# ============================================================
# Application principale
# ============================================================
class RugbyAnalysisApp(IndividualMixin, QMainWindow):
    def __init__(self):
        super().__init__()

        self.setWindowTitle("Rugby Analytics - Desktop")
        self.resize(1500, 900)

        self.app_dir = os.path.join(os.getcwd(), "rugby_app_data")
        self.video_dir = os.path.join(os.getcwd(), "videos_importees")
        os.makedirs(self.app_dir, exist_ok=True)
        os.makedirs(self.video_dir, exist_ok=True)

        # Infos match
        self.match_name = "Aucun match"
        self.match_date = datetime.now().strftime("%d/%m/%Y")
        self.home_team = "Domicile"
        self.away_team = "Extérieur"
        self.home_color = "#2563eb"
        self.away_color = "#dc2626"
        self.left_team_first_half = "home"
        self.stats_period = "match"

        # Vidéo OpenCV
        self.video_path = None
        self.video_name = "match"
        self.cap = None
        self.fps = 25.0
        self.total_frames = 0
        self.current_frame = 0
        self.playing = False
        self.playback_speed = 1.0
        self.skip_seconds = 5

        # Données match
        self.action_segments = []
        self.current_sequence_start_frame = None
        self.action_segments = []
        self.current_sequence_start_frame = None
        self.action_segments = []
        self.current_sequence_start_frame = None
        self.events = []
        self.score_events = []
        self.score = {"home": 0, "away": 0}
        self.undo_stack = []
        self.current_possession_team = None
        self.possession_start_frame = None
        self.possession_segments = []
        self.neutral_active = False
        self.neutral_team = None
        self.neutral_start_frame = None
        self.neutral_segments = []
        self.last_zone = ""
        self.current_zone = None
        self.zone_start_frame = None
        self.zone_occ_segments = []
        self.halftime_mmss = None

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_frame)
        self.timer.start(40)

        self.autosave_timer = QTimer(self)
        self.autosave_timer.timeout.connect(self.autosave_session)
        self.autosave_timer.start(60000)  # autosave toutes les 60 secondes
        self.last_autosave_path = None
        self.undo_stack = []

        self.init_individual()
        self.build_menu()
        self.build_shell()
        self.build_shortcuts()
        self.go_home()

    # ========================================================
    # Menu + shell
    # ========================================================
    def build_menu(self):
        menu = self.menuBar()
        file_menu = menu.addMenu("Fichier")

        new_action = QAction("Nouvelle analyse", self)
        new_action.triggered.connect(self.new_analysis_flow)
        file_menu.addAction(new_action)

        load_action = QAction("Charger session JSON", self)
        load_action.triggered.connect(self.load_session_from_file)
        file_menu.addAction(load_action)

        teams_action = QAction("Modifier les équipes et couleurs…", self)
        teams_action.triggered.connect(self.edit_teams)
        file_menu.addAction(teams_action)

        recompute_action = QAction("Recompute snapshot", self)
        recompute_action.triggered.connect(self.recompute_and_refresh)
        file_menu.addAction(recompute_action)

        save_action = QAction("Sauvegarder session JSON", self)
        save_action.triggered.connect(self.save_session_as)
        file_menu.addAction(save_action)

        export_action = QAction("Exporter Excel", self)
        export_action.triggered.connect(self.export_excel)
        file_menu.addAction(export_action)

        self.toggle_sidebar_action = QAction("Masquer le bandeau latéral", self)
        self.toggle_sidebar_action.setShortcut(QKeySequence("Ctrl+B"))
        self.toggle_sidebar_action.setCheckable(True)
        self.toggle_sidebar_action.triggered.connect(self.toggle_sidebar)
        file_menu.addAction(self.toggle_sidebar_action)

    def build_shell(self):
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)

        self.sidebar = QFrame()
        self.sidebar.setFixedWidth(180)
        self.sidebar.setStyleSheet("""
            QFrame { background-color: #111827; }
            QLabel { color: white; }
            QPushButton {
                color: white;
                background-color: #1f2937;
                border: none;
                padding: 12px;
                text-align: left;
                font-size: 14px;
                border-radius: 6px;
            }
            QPushButton:hover { background-color: #374151; }
        """)

        side_layout = QVBoxLayout(self.sidebar)
        side_layout.setContentsMargins(14, 18, 14, 18)

        title = QLabel("Rugby\nAnalytics")
        title.setStyleSheet("font-size: 24px; font-weight: bold;")
        side_layout.addWidget(title)
        side_layout.addSpacing(18)

        self.btn_home = QPushButton("Accueil")
        self.btn_analysis = QPushButton("Analyse vidéo")
        self.btn_stats = QPushButton("Stats match")
        self.btn_history = QPushButton("Historique")
        self.btn_export = QPushButton("Export")

        self.btn_home.clicked.connect(self.go_home)
        self.btn_analysis.clicked.connect(self.go_analysis)
        self.btn_stats.clicked.connect(self.go_stats)
        self.btn_history.clicked.connect(self.go_history)
        self.btn_export.clicked.connect(self.go_export)

        for btn in [self.btn_home, self.btn_analysis, self.btn_stats, self.btn_history, self.btn_export]:
            side_layout.addWidget(btn)

        side_layout.addStretch()
        self.current_match_label = QLabel("Aucune analyse chargée")
        self.current_match_label.setWordWrap(True)
        self.current_match_label.setStyleSheet("font-size: 12px; color: #d1d5db;")
        side_layout.addWidget(self.current_match_label)

        root_layout.addWidget(self.sidebar)

        self.pages = QStackedWidget()
        root_layout.addWidget(self.pages)
        self.root_layout = root_layout

        self.sidebar_toggle_button = QPushButton("≡", central)
        self.sidebar_toggle_button.setFixedSize(36, 36)
        self.sidebar_toggle_button.move(8, 8)
        self.sidebar_toggle_button.setToolTip("Afficher le bandeau latéral (Ctrl+B)")
        self.sidebar_toggle_button.setStyleSheet("""
            QPushButton {
                background-color: #111827;
                color: white;
                border: 1px solid #4b5563;
                border-radius: 18px;
                font-size: 20px;
                font-weight: bold;
            }
            QPushButton:hover { background-color: #374151; }
        """)
        self.sidebar_toggle_button.clicked.connect(self.toggle_sidebar)
        self.sidebar_toggle_button.hide()

        self.home_page = self.build_home_page()
        self.analysis_page = self.build_analysis_page()
        self.stats_page = self.build_stats_page()
        self.history_page = self.build_history_page()
        self.export_page = self.build_export_page()

        self.pages.addWidget(self.home_page)
        self.pages.addWidget(self.analysis_page)
        self.pages.addWidget(self.stats_page)
        self.pages.addWidget(self.history_page)
        self.pages.addWidget(self.export_page)

        self.pages.setCurrentWidget(self.home_page)
        self.update_match_label()

    def page_title(self, text):
        label = QLabel(text)
        label.setStyleSheet("font-size: 28px; font-weight: bold; margin-bottom: 10px;")
        return label

    # ========================================================
    # Pages
    # ========================================================
    def build_home_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(30, 30, 30, 30)

        layout.addWidget(self.page_title("Accueil"))
        subtitle = QLabel("Lance une nouvelle analyse, importe une vidéo ou consulte les matchs déjà analysés.")
        subtitle.setStyleSheet("font-size: 15px; color: #4b5563;")
        layout.addWidget(subtitle)

        actions = QHBoxLayout()
        btn_new = QPushButton("Nouvelle analyse")
        btn_history = QPushButton("Historique")
        btn_load = QPushButton("Charger session JSON")

        for btn in [btn_new, btn_history, btn_load]:
            btn.setMinimumHeight(70)
            btn.setStyleSheet("font-size: 18px; font-weight: bold;")

        btn_new.clicked.connect(self.new_analysis_flow)
        btn_history.clicked.connect(self.go_history)
        btn_load.clicked.connect(self.load_session_from_file)

        actions.addWidget(btn_new)
        actions.addWidget(btn_history)
        actions.addWidget(btn_load)
        layout.addLayout(actions)

        help_box = QGroupBox("Workflow")
        help_layout = QVBoxLayout(help_box)
        help_text = QLabel(
            "1. Clique sur Nouvelle analyse\n"
            "2. Choisis une vidéo locale ou importe depuis YouTube\n"
            "3. Renseigne date, domicile, extérieur et couleurs\n"
            "4. Choisis qui commence à gauche\n"
            "5. Lance le tagging vidéo"
        )
        help_text.setStyleSheet("font-size: 15px;")
        help_layout.addWidget(help_text)
        layout.addWidget(help_box)
        layout.addStretch()
        return page

    def build_analysis_page(self):
        page = QWidget()
        page.setObjectName("analysisPage")
        page.setStyleSheet(CODING_STYLE)
        self.analysis_coding_page = page
        main_layout = QVBoxLayout(page)
        main_layout.setContentsMargins(12, 12, 12, 12)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        main_layout.addWidget(splitter, 1)

        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 10, 0)
        left_layout.setSpacing(8)
        self.video_label = QLabel("Ouvre une vidéo pour commencer")
        self.video_label.setAlignment(Qt.AlignCenter)
        self.video_label.setMinimumSize(360, 210)
        self.video_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.video_label.setStyleSheet("background: #0c1926; color: #94aabc; border-radius: 12px; font-size: 15px;")
        left_layout.addWidget(self.video_label, 1)
        controls = QHBoxLayout()
        self.time_label = QLabel("00:00")
        self.time_label.setStyleSheet("font-size: 22px; font-weight: bold; color: #e7f0ff;")
        controls.addWidget(self.time_label)
        self.btn_back = QPushButton("−5 s")
        self.btn_play = QPushButton("Lecture")
        self.btn_forward = QPushButton("+5 s")
        self.btn_back.clicked.connect(self.skip_back)
        self.btn_play.clicked.connect(self.toggle_play)
        self.btn_forward.clicked.connect(self.skip_forward)
        for button in (self.btn_back, self.btn_play, self.btn_forward):
            controls.addWidget(button)
        left_layout.addLayout(controls)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1)
        self.slider.sliderReleased.connect(self.seek_video)
        left_layout.addWidget(self.slider)
        self.zone_label = QLabel("Zone : aucune · Raccourcis A / Z / E / R")
        self.zone_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        left_layout.addWidget(self.zone_label)
        self.event_timeline = EventTimelineWidget(self.seek_to_seconds)
        self.event_timeline.setFixedHeight(88)

        self.tabs = QTabWidget()
        self.tabs.setFixedHeight(170)
        self.tabs.setUsesScrollButtons(True)
        self.events_table = QTableWidget()
        self.score_table = QTableWidget()
        self.score_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.score_table.setToolTip("Double-clique sur un score de Bidart pour l’attribuer au joueur sélectionné.")
        self.score_table.itemDoubleClicked.connect(self.attribute_existing_score)
        self.possession_table = QTableWidget()
        self.neutral_table = QTableWidget()
        self.individual_table = QTableWidget()
        self.action_history = ActionHistory(self.seek_to_seconds)
        self.action_history.edit = self.edit_history_action
        self.tabs.addTab(self.action_history, "Historique des actions")
        self.tabs.addTab(self.individual_table, "Joueurs")
        self.tabs.addTab(self.events_table, "Collectif")
        self.tabs.addTab(self.score_table, "Score")
        self.tabs.addTab(self.possession_table, "Possessions")
        self.tabs.addTab(self.neutral_table, "Pied")
        summary = QScrollArea()
        summary.setWidgetResizable(True)
        self.stats_label = QLabel("Aucune donnée pour le moment")
        self.stats_label.setWordWrap(True)
        summary.setWidget(self.stats_label)
        self.tabs.addTab(summary, "Résumé")
        self.tabs.addTab(self.event_timeline, "Vue globale")
        main_layout.addWidget(self.tabs)
        splitter.addWidget(left_widget)

        right_widget = QWidget()
        right_widget.setObjectName("codingCard")
        right_widget.setMinimumWidth(490)
        self.coding_card = right_widget
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(8, 6, 8, 4)
        right_layout.setSpacing(3)
        self.score_label = QLabel("Score")
        self.score_label.setAlignment(Qt.AlignCenter)
        self.score_label.setWordWrap(True)
        self.score_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.score_label.setFixedHeight(24)
        right_layout.addWidget(self.score_label)

        bip_layout = QGridLayout()
        bip_layout.setSpacing(4)
        self.btn_pos_home = QPushButton("Possession domicile")
        self.btn_pos_away = QPushButton("Possession extérieur")
        self.btn_end_action = QPushButton("Fin action")
        btn_end_action = self.btn_end_action
        for button in (self.btn_pos_home, self.btn_pos_away, self.btn_end_action):
            button.setCheckable(True)
        self.btn_neutral = QPushButton("Jeu au pied OFF")
        self.btn_pos_home.clicked.connect(lambda: self.start_possession("home"))
        self.btn_pos_away.clicked.connect(lambda: self.start_possession("away"))
        btn_end_action.clicked.connect(self.end_action)
        self.btn_neutral.clicked.connect(self.toggle_neutral)
        for i, button in enumerate((self.btn_pos_home, self.btn_pos_away, btn_end_action, self.btn_neutral)):
            button.setFixedHeight(24)
            button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            bip_layout.addWidget(button, i // 2, i % 2)
        right_layout.addLayout(bip_layout)

        event_box = QWidget()
        teams_grid = QHBoxLayout(event_box)
        teams_grid.setContentsMargins(0, 0, 0, 0)
        teams_grid.setSpacing(6)
        self.team_combo = QComboBox()
        self.team_combo.setVisible(False)
        self.team_combo.setParent(event_box)
        self.refresh_team_combo()
        self.home_tag_box = QGroupBox(self.home_team)
        self.away_tag_box = QGroupBox(self.away_team)
        self.home_tag_layout = QGridLayout(self.home_tag_box)
        self.away_tag_layout = QGridLayout(self.away_tag_box)
        for grid in (self.home_tag_layout, self.away_tag_layout):
            grid.setContentsMargins(6, 8, 6, 6)
            grid.setSpacing(4)
        self.build_team_tag_buttons(self.home_tag_layout, "home")
        self.build_team_tag_buttons(self.away_tag_layout, "away")
        teams_grid.addWidget(self.home_tag_box)
        teams_grid.addWidget(self.away_tag_box)
        buttons_bottom = QHBoxLayout()
        btn_ht = QPushButton("Mi-temps")
        btn_undo = QPushButton("Annuler la dernière action")
        btn_ht.clicked.connect(self.add_halftime)
        btn_undo.clicked.connect(self.undo_last_action)
        buttons_bottom.addWidget(btn_ht)
        buttons_bottom.addWidget(btn_undo)
        self.coding_panel = self.build_individual_panel(event_box, buttons_bottom)
        right_layout.addWidget(self.coding_panel)
        splitter.addWidget(right_widget)
        splitter.setSizes([800, 500])
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        return page

    def build_stats_page(self):
        page = QWidget()
        page.setStyleSheet("background-color: #19279b;")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 12, 18, 18)

        top = QHBoxLayout()
        title = QLabel("Stats match")
        title.setStyleSheet("color: white; font-size: 28px; font-weight: bold;")
        self.dashboard_header = QLabel("Aucun match chargé")
        self.dashboard_header.setStyleSheet("color: white; font-size: 15px;")
        top.addWidget(title)
        top.addStretch()

        period_label = QLabel("Période")
        period_label.setStyleSheet("color: white; font-size: 16px; font-weight: bold;")
        self.period_combo = QComboBox()
        self.period_combo.addItems(["Match complet", "Première mi-temps", "Deuxième mi-temps"])
        self.period_combo.setStyleSheet("background: white; color: #19279b; padding: 6px; font-weight: bold;")
        self.period_combo.currentIndexChanged.connect(self.on_period_changed)
        top.addWidget(period_label)
        top.addWidget(self.period_combo)

        top.addWidget(self.dashboard_header)
        layout.addLayout(top)

        self.stats_tabs = QTabWidget()
        self.stats_tabs.setStyleSheet("""
            QTabWidget::pane { border: none; }
            QTabBar::tab {
                background: #111f8a;
                color: white;
                padding: 10px 18px;
                font-weight: bold;
            }
            QTabBar::tab:selected { background: white; color: #19279b; }
        """)
        layout.addWidget(self.stats_tabs)

        self.stats_general_page = QWidget()
        self.stats_general_page.setStyleSheet("background-color: #19279b;")
        self.stats_zone_page = QWidget()
        self.stats_zone_page.setStyleSheet("background-color: #19279b;")
        self.stats_sequences_page = QWidget()
        self.stats_sequences_page.setStyleSheet("background-color: #19279b;")

        self.stats_tabs.addTab(self.stats_general_page, "Général")
        self.stats_tabs.addTab(self.stats_zone_page, "Territoire / 22m")
        self.stats_tabs.addTab(self.stats_sequences_page, "Séquences")
        self.individual_stats_table = QTableWidget()
        self.stats_tabs.addTab(self.individual_stats_table, "Joueurs Bidart")

        self.build_general_dashboard_tab()
        self.build_zone_dashboard_tab()
        self.build_sequences_dashboard_tab()
        return page

    def build_general_dashboard_tab(self):
        layout = QVBoxLayout(self.stats_general_page)
        layout.setContentsMargins(0, 14, 0, 0)

        # Create a top widget that will be scrollable (contains score cards, KPIs and charts)
        top_widget = QWidget()
        top_layout = QVBoxLayout(top_widget)
        top_layout.setContentsMargins(0, 0, 0, 0)

        score_row = QHBoxLayout()
        self.card_score = DashboardCard("Score", "0 - 0", "#111f8a")
        self.card_temps_effectif = DashboardCard("Temps de jeu effectif", "00:00", "#111f8a")
        self.card_pos_home = DashboardCard("Possession domicile", "00:00", self.home_color)
        self.card_pos_away = DashboardCard("Possession extérieur", "00:00", self.away_color)
        score_row.addWidget(self.card_score, 2)
        score_row.addWidget(self.card_temps_effectif, 2)
        score_row.addWidget(self.card_pos_home, 1)
        score_row.addWidget(self.card_pos_away, 1)
        top_layout.addLayout(score_row)

        kpi_row = QHBoxLayout()
        self.card_melees = DuoKpiCard("Nombre mêlées")
        self.card_touches = DuoKpiCard("Nombre touches")
        self.card_lineout_success = DuoKpiCard("Réussite en touche")
        self.card_penalites = DuoKpiCard("Pénalités concédées")
        self.card_kicks = DuoKpiCard("Jeux au pied")
        self.card_turnovers = DuoKpiCard("Turnovers obtenus")
        self.card_pen_offense = DuoKpiCard("Fautes offensives")
        self.card_pen_defense = DuoKpiCard("Fautes défensives")
        self.card_pen_unknown = DuoKpiCard("Fautes non classées")
        kpi_row.addWidget(self.card_melees)
        kpi_row.addWidget(self.card_touches)
        kpi_row.addWidget(self.card_lineout_success)
        kpi_row.addWidget(self.card_penalites)

        kpi_row_2 = QHBoxLayout()
        kpi_row_2.addWidget(self.card_kicks)
        kpi_row_2.addWidget(self.card_turnovers)
        kpi_row_2.addWidget(self.card_pen_offense)
        kpi_row_2.addWidget(self.card_pen_defense)
        kpi_row_2.addWidget(self.card_pen_unknown)
        kpi_row_2.addStretch()
        top_layout.addLayout(kpi_row)
        top_layout.addLayout(kpi_row_2)
        
        charts = QHBoxLayout()
        self.pie_possession = PieCompareWidget("Possession")
        self.pie_occupation = PieCompareWidget("Occupation")
        self.bar_faults = BarCompareWidget("Types de fautes")
        charts.addWidget(self.pie_possession)
        charts.addWidget(self.pie_occupation)
        charts.addWidget(self.bar_faults)
        top_layout.addLayout(charts)
        # Add the score evolution chart to the same top widget so the entire page scrolls together
        self.score_evolution_chart = ScoreEvolutionWidget("Évolution du score")
        top_layout.addWidget(self.score_evolution_chart)

        # Put top_widget into a scroll area so the whole stats page (including the chart) can scroll
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(top_widget)
        # allow the scroll area to expand to the page; no forced minimum so it behaves naturally
        layout.addWidget(scroll)

    def build_zone_dashboard_tab(self):
        layout = QVBoxLayout(self.stats_zone_page)
        layout.setContentsMargins(0, 14, 0, 0)

        top = QHBoxLayout()
        self.card_entries_22 = DuoKpiCard("Entrées dans les 22 adverses")
        self.card_time_22 = DuoKpiCard("Temps passé dans les 22 adverses")
        self.card_points_per_22 = DuoKpiCard("Points par entrée dans les 22")
        top.addWidget(self.card_entries_22)
        top.addWidget(self.card_time_22)
        top.addWidget(self.card_points_per_22)
        layout.addLayout(top)

        charts = QHBoxLayout()
        self.bar_possession_zones = BarCompareWidget("Possession par zone")
        self.bar_penalties_zones = BarCompareWidget("Pénalités concédées par zone")
        charts.addWidget(self.bar_possession_zones)
        charts.addWidget(self.bar_penalties_zones)
        layout.addLayout(charts)

    def build_sequences_dashboard_tab(self):
        layout = QVBoxLayout(self.stats_sequences_page)
        layout.setContentsMargins(0, 14, 0, 0)

        top = QHBoxLayout()
        self.card_total_playing_time = DashboardCard("Temps de jeu total", "00:00", "#111f8a")
        self.card_sequence_effective = DashboardCard("Temps de jeu effectif", "00:00", "#111f8a")
        self.card_effective_ratio = DashboardCard("Ratio TJE / TJT", "0,00", "#111f8a")
        self.card_avg_sequence = DashboardCard("Durée séquence moyenne", "00:00", "#111f8a")
        self.card_max_sequence = DashboardCard("Durée séquence max", "00:00", "#111f8a")
        top.addWidget(self.card_total_playing_time)
        top.addWidget(self.card_sequence_effective)
        top.addWidget(self.card_effective_ratio)
        top.addWidget(self.card_avg_sequence)
        top.addWidget(self.card_max_sequence)
        layout.addLayout(top)

        self.bar_sequences = SequenceDistributionWidget("Répartition des séquences de jeu")
        chart_row = QHBoxLayout()
        chart_row.addWidget(self.bar_sequences, 3)
        self.period_times_table = QTableWidget()
        self.period_times_table.setFixedHeight(150)
        self.period_times_table.setMinimumWidth(350)
        self.period_times_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.period_times_table.verticalHeader().hide()
        self.period_times_table.setStyleSheet("QTableWidget {background: #172793; color: #172d42; gridline-color: #6c78be; font-size: 14px;} QHeaderView::section {background: #172793; color: white; padding: 6px; font-size: 14px;}")
        chart_row.addWidget(self.period_times_table, 2, Qt.AlignTop)
        layout.addLayout(chart_row)

        self.stats_detail_table = QTableWidget()
        self.sequence_detail_table = QTableWidget()
        self.sequence_detail_table.setStyleSheet(
            "QTableWidget { background: white; color: #172d42; gridline-color: #dce3eb; }"
            "QHeaderView::section { background: #edf2f7; color: #172d42; padding: 5px; }")
        sequence_tables = QTabWidget()
        self.try_phases_table = QTableWidget()
        self.try_phases_table.setStyleSheet(self.sequence_detail_table.styleSheet())
        self.try_phases_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.try_phases_table.setToolTip("Une phase de jeu correspond à un ruck enregistré. Seule la dernière possession continue de Bidart est retenue ; arrêt au plus tard à la fin de séquence.")
        sequence_tables.addTab(self.try_phases_table, "Phases de jeu avant essai")
        sequence_tables.addTab(self.sequence_detail_table, "Durée de chaque séquence")
        sequence_tables.addTab(self.stats_detail_table, "Résumé")
        layout.addWidget(sequence_tables)

    def create_stat_card(self, title, value):
        box = QGroupBox(title)
        box.setMinimumHeight(100)
        layout = QVBoxLayout(box)
        label = QLabel(value)
        label.setAlignment(Qt.AlignCenter)
        label.setStyleSheet("font-size: 26px; font-weight: bold;")
        layout.addWidget(label)
        box.value_label = label
        return box

    def build_history_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(25, 25, 25, 25)
        layout.addWidget(self.page_title("Historique des matchs"))
        self.history_list = QListWidget()
        layout.addWidget(self.history_list)
        actions = QHBoxLayout()
        btn_refresh = QPushButton("Actualiser")
        btn_open = QPushButton("Reprendre le match sélectionné")
        btn_delete = QPushButton("Supprimer le match sélectionné")
        btn_refresh.clicked.connect(self.refresh_history)
        btn_open.clicked.connect(self.open_selected_history_match)
        btn_delete.clicked.connect(self.delete_selected_history_match)
        actions.addWidget(btn_refresh)
        actions.addWidget(btn_open)
        actions.addWidget(btn_delete)
        layout.addLayout(actions)
        return page

    def build_export_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(25, 25, 25, 25)
        layout.addWidget(self.page_title("Export / rapports"))
        text = QLabel("Exporte les données du match pour Excel, Power BI ou archivage.")
        text.setStyleSheet("font-size: 15px; color: #4b5563;")
        layout.addWidget(text)
        btn_save_internal = QPushButton("Sauvegarder dans l’historique")
        btn_save_json = QPushButton("Exporter session JSON")
        btn_excel = QPushButton("Exporter Excel")
        btn_save_internal.clicked.connect(self.save_to_history)
        btn_save_json.clicked.connect(self.save_session_as)
        btn_excel.clicked.connect(self.export_excel)
        for btn in [btn_save_internal, btn_save_json, btn_excel]:
            btn.setMinimumHeight(50)
            layout.addWidget(btn)
        layout.addStretch()
        return page

    # ========================================================
    # Nouveau workflow
    # ========================================================
    def new_analysis_flow(self):
        source = QMessageBox(self)
        source.setWindowTitle("Nouvelle analyse")
        source.setText("Comment veux-tu importer la vidéo ?")
        btn_file = source.addButton("Ouvrir une vidéo dans mes fichiers", QMessageBox.AcceptRole)
        btn_youtube = source.addButton("Importer depuis YouTube", QMessageBox.ActionRole)
        source.addButton("Annuler", QMessageBox.RejectRole)
        source.exec()

        clicked = source.clickedButton()
        if clicked == btn_file:
            video_path = self.choose_local_video()
        elif clicked == btn_youtube:
            video_path = self.import_youtube_video()
        else:
            return

        if not video_path:
            return

        default_name = os.path.splitext(os.path.basename(video_path))[0]
        dialog = MatchInfoDialog(self, default_name=default_name)
        if dialog.exec() != QDialog.Accepted:
            return

        info = dialog.data()
        self.match_name = info["match_name"]
        self.match_date = info["match_date"]
        self.home_team = info["home_team"]
        self.away_team = info["away_team"]
        self.home_color = info["home_color"]
        self.away_color = info["away_color"]

        self.reset_match_data()
        self.refresh_team_combo()
        self.open_video_path(video_path, autoplay=False)
        self.update_match_label()
        self.refresh_all()
        self.go_analysis()
        self.ask_left_team_popup()
        self.update_match_label()
        self.refresh_all()

    def edit_teams(self):
        if self.match_name in ("Aucun match", ""):
            QMessageBox.information(self, "Équipes", "Ouvre d’abord un match.")
            return
        was_playing = self.playing
        self.playing = False
        self.btn_play.setText("▶ Lecture")
        try:
            dialog = MatchInfoDialog(self, teams_only=True)
            dialog.setWindowTitle("Modifier les équipes et couleurs")
            dialog.home_input.setText(self.home_team)
            dialog.away_input.setText(self.away_team)
            dialog.home_color, dialog.away_color = self.home_color, self.away_color
            dialog.update_color_buttons()
            if dialog.exec() == QDialog.Accepted:
                self.apply_team_settings(dialog.data())
        finally:
            self.playing = was_playing
            self.reset_playback_clock()
            self.btn_play.setText("⏸ Pause" if self.playing else "▶ Lecture")

    def apply_team_settings(self, info):
        previous_bidart_side = self.bidart_side()
        self.home_team = info['home_team']
        self.away_team = info['away_team']
        self.home_color = info['home_color']
        self.away_color = info['away_color']
        self.bidart_team_override = previous_bidart_side

        def update_names(value):
            if isinstance(value, dict):
                if value.get('team') in ('home', 'away') and 'team_name' in value:
                    value['team_name'] = self.display_team(value['team'])
                for child in value.values():
                    update_names(child)
            elif isinstance(value, (list, tuple)):
                for child in value:
                    update_names(child)

        for rows in (self.events, self.score_events, self.individual_events,
                     self.possession_segments, self.neutral_segments, self.undo_stack):
            update_names(rows)
        self.update_match_label()
        self.refresh_all()
        self.autosave_session()

    def choose_local_video(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Choisir une vidéo de match",
            "",
            "Vidéos (*.mp4 *.avi *.mov *.mkv)"
        )
        return path or None

    def import_youtube_video(self):
        url, ok = QInputDialog.getText(self, "Importer YouTube", "Colle le lien YouTube :")
        if not ok or not url.strip():
            return None
        try:
            with tempfile.TemporaryDirectory(prefix="rugby-youtube-") as temp:
                manifest = os.path.join(temp, "downloaded.txt")
                cmd = youtube_download_command(url.strip(), self.video_dir, manifest)
                return self.run_youtube_download(cmd, manifest, os.path.join(temp, "download.log"))
        except Exception as error:
            QMessageBox.critical(self, "Erreur YouTube", str(error))
            return None

    def run_youtube_download(self, cmd, manifest, log_path):
        dialog = QProgressDialog("Connexion à YouTube…", "Annuler", 0, 0, self)
        dialog.setWindowTitle("Import YouTube")
        dialog.setWindowModality(Qt.ApplicationModal)
        dialog.setMinimumDuration(0)
        dialog.setAutoClose(False)
        loop = QEventLoop(self)
        timer = QTimer(self)
        timer.setInterval(300)
        cancelled = False
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            with open(log_path, "w", encoding="utf-8") as log:
                process = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT,
                                           creationflags=flags)
                def cancel():
                    nonlocal cancelled
                    cancelled = True
                    if process.poll() is None:
                        if os.name == "nt":
                            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                           creationflags=flags, timeout=10)
                        else:
                            process.terminate()
                def poll():
                    lines = Path(log_path).read_text(encoding="utf-8", errors="replace").splitlines()
                    if lines:
                        dialog.setLabelText(lines[-1][-220:])
                    if process.poll() is not None:
                        loop.quit()
                dialog.canceled.connect(cancel)
                timer.timeout.connect(poll)
                dialog.show()
                timer.start()
                if process.poll() is None:
                    loop.exec()
                code = process.wait()
            if cancelled:
                return None
            if code != 0:
                details = Path(log_path).read_text(encoding="utf-8", errors="replace")[-2200:]
                raise RuntimeError("Le téléchargement YouTube a échoué.\n\n" + details)
            return youtube_downloaded_path(manifest)
        finally:
            timer.stop()
            timer.deleteLater()
            loop.deleteLater()
            dialog.close()
            dialog.deleteLater()

    def reset_match_data(self):
        self.last_autosave_path = None
        self.action_segments = []
        self.current_sequence_start_frame = None
        self.stats_snapshot = {}
        self.score_evolution = []
        self.neutral_team = None
        self.init_individual()
        self.undo_stack = []
        self.events = []
        self.score_events = []
        self.score = {"home": 0, "away": 0}
        self.current_possession_team = None
        self.possession_start_frame = None
        self.possession_segments = []
        self.neutral_active = False
        self.neutral_start_frame = None
        self.neutral_segments = []
        self.last_zone = ""
        self.current_zone = None
        self.zone_start_frame = None
        self.zone_occ_segments = []
        self.halftime_mmss = None
        self.zone_label.setText("Zone actuelle : aucune")

    def build_team_tag_buttons(self, layout, team_key):
        buttons = [
            ("Touche", lambda: self.ask_lineout_type(team_key)),
            ("Maul", lambda: self.add_event_for_team("maul", team_key)),
            ("Mêlée", lambda: self.add_event_for_team("melee", team_key)),
            ("Pénalité", lambda: self.ask_penalty_type(team_key)),
            ("+5 Essai", lambda: self.add_score_for_team(5, team_key)),
            ("+3 Pénalité", lambda: self.add_score_for_team(3, team_key)),
            ("+2 Transfo", lambda: self.add_score_for_team(2, team_key)),
        ]
        for i, (label, callback) in enumerate(buttons):
            btn = QPushButton(label)
            btn.clicked.connect(callback)
            btn.setFixedHeight(27)
            btn.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            btn.setToolTip(label + " — " + self.display_team(team_key))
            layout.addWidget(btn, i // 4, i % 4)
            btn.setProperty('team_key', team_key)
            btn.setProperty('collective_label', label)
            if label in ('Pénalité', '+3 Pénalité', '+2 Transfo') and team_key == self.bidart_side():
                btn.hide()

    def refresh_tag_boxes(self):
        if hasattr(self, "home_tag_box"):
            self.home_tag_box.setTitle(self.home_team)
        if hasattr(self, "away_tag_box"):
            self.away_tag_box.setTitle(self.away_team)
        for box in (self.home_tag_box, self.away_tag_box):
            for button in box.findChildren(QPushButton):
                if button.property('collective_label') in ('Pénalité', '+3 Pénalité', '+2 Transfo'):
                    button.setVisible(button.property('team_key') != self.bidart_side())

    def ask_lineout_type(self, team_key):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Type de touche")
        dialog.setText(f"Touche pour {self.display_team(team_key)} :")
        btn_win = dialog.addButton("Gagnée", QMessageBox.AcceptRole)
        btn_obtained = dialog.addButton("Obtenue", QMessageBox.ActionRole)
        btn_lost = dialog.addButton("Perdue", QMessageBox.DestructiveRole)
        dialog.addButton("Annuler", QMessageBox.RejectRole)
        dialog.exec()

        clicked = dialog.clickedButton()
        if clicked == btn_win:
            self.add_event_for_team("touche_gagnee", team_key)
        elif clicked == btn_obtained:
            self.add_event_for_team("touche_obtenue", team_key)
        elif clicked == btn_lost:
            self.add_event_for_team("touche_perdue", team_key)

    def ask_penalty_type(self, team_key):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Type de faute")
        if team_key == self.bidart_side() and not self.require_player():
            return
        dialog.setText(f"Faute commise par {self.display_team(team_key)} :")
        buttons = {}
        for label in ["Discipline", "Ruck", "Maul", "Plaquage", "Hors-jeu"]:
            buttons[dialog.addButton(label, QMessageBox.ActionRole)] = label
        dialog.addButton("Annuler", QMessageBox.RejectRole)
        dialog.exec()

        clicked = dialog.clickedButton()
        if clicked in buttons:
            self.add_event_for_team("penalite", team_key, penalty_type=buttons[clicked])

    # ========================================================
    # Navigation
    # ========================================================
    def go_home(self):
        self.pages.setCurrentWidget(self.home_page)

    def go_analysis(self):
        self.pages.setCurrentWidget(self.analysis_page)

    def go_stats(self):
        self.refresh_dashboard()
        self.refresh_event_timeline()
        self.pages.setCurrentWidget(self.stats_page)

    def go_history(self):
        self.refresh_history()
        self.pages.setCurrentWidget(self.history_page)

    def go_export(self):
        self.pages.setCurrentWidget(self.export_page)

    # ========================================================
    # Raccourcis
    # ========================================================
    def build_shortcuts(self):
        QShortcut(QKeySequence("Space"), self).activated.connect(self.toggle_play)
        QShortcut(QKeySequence("Left"), self).activated.connect(self.frame_back)
        QShortcut(QKeySequence("Right"), self).activated.connect(self.frame_forward)
        QShortcut(QKeySequence("A"), self).activated.connect(lambda: self.set_zone("A"))
        QShortcut(QKeySequence("Z"), self).activated.connect(lambda: self.set_zone("Z"))
        QShortcut(QKeySequence("E"), self).activated.connect(lambda: self.set_zone("E"))
        QShortcut(QKeySequence("R"), self).activated.connect(lambda: self.set_zone("R"))

    # ========================================================
    # Équipes / zones
    # ========================================================
    def display_team(self, team_key):
        if team_key == "home":
            return self.home_team
        if team_key == "away":
            return self.away_team
        return ""

    def refresh_team_combo(self):
        if not hasattr(self, "team_combo"):
            return
        current_key = self.selected_team() if self.team_combo.count() else "home"
        self.team_combo.clear()
        self.team_combo.addItems([self.home_team, self.away_team])
        self.team_combo.setCurrentIndex(0 if current_key == "home" else 1)

    def selected_team(self):
        if not hasattr(self, "team_combo"):
            return "home"
        return "home" if self.team_combo.currentIndex() == 0 else "away"

    def ask_left_team_popup(self):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Setup terrain")
        dialog.setText("Qui commence à gauche sur la vidéo en 1re mi-temps ?")
        btn_home = dialog.addButton(self.home_team, QMessageBox.AcceptRole)
        btn_away = dialog.addButton(self.away_team, QMessageBox.RejectRole)
        dialog.exec()
        self.left_team_first_half = "home" if dialog.clickedButton() == btn_home else "away"

    def update_match_label(self):
        left_name = self.display_team(self.left_team_first_half)
        self.current_match_label.setText(
            f"Match courant :\n{self.match_name}\n{self.match_date}\n{self.home_team} vs {self.away_team}\nGauche MT1 : {left_name}"
        )

    def get_halftime_sec(self):
        return parse_mmss(self.halftime_mmss) if self.halftime_mmss else None

    def zone_for_team(self, team, zone_view, time_sec):
        if not zone_view:
            return ""
        halftime_sec = self.get_halftime_sec()
        if halftime_sec is None or time_sec <= halftime_sec:
            left_now = self.left_team_first_half
        else:
            left_now = "away" if self.left_team_first_half == "home" else "home"
        right_now = "away" if left_now == "home" else "home"
        inverse = {"A": "R", "Z": "E", "E": "Z", "R": "A"}
        if team == left_now:
            return zone_view
        if team == right_now:
            return inverse.get(zone_view, "")
        return ""

    # ========================================================
    # Vidéo OpenCV
    # ========================================================
    def open_video_path(self, path, autoplay=True):
        if self.cap is not None:
            self.cap.release()

        self.video_path = path
        self.video_name = os.path.splitext(os.path.basename(path))[0]
        self.cap = cv2.VideoCapture(path)
        if not self.cap.isOpened():
            QMessageBox.critical(self, "Erreur", "Impossible d'ouvrir la vidéo avec OpenCV.")
            return False

        # Older sessions still reference the large original. Use its coding
        # copy only when the frame timeline matches, to preserve every tag.
        original = Path(path)
        coding_copy = original.with_name(original.stem + " - codage-1080p.mp4")
        if coding_copy.is_file():
            candidate = cv2.VideoCapture(str(coding_copy))
            if (candidate.isOpened()
                    and self.cap.get(cv2.CAP_PROP_FRAME_COUNT) > 0
                    and candidate.get(cv2.CAP_PROP_FRAME_COUNT) == self.cap.get(cv2.CAP_PROP_FRAME_COUNT)
                    and abs(candidate.get(cv2.CAP_PROP_FPS) - self.cap.get(cv2.CAP_PROP_FPS)) < 0.001
                    and candidate.get(cv2.CAP_PROP_FRAME_WIDTH) < self.cap.get(cv2.CAP_PROP_FRAME_WIDTH)):
                self.cap.release()
                self.cap = candidate
                self.video_path = str(coding_copy)
            else:
                candidate.release()

        self.fps = float(self.cap.get(cv2.CAP_PROP_FPS) or 25.0)
        if self.fps <= 1:
            self.fps = 25.0
        self.total_frames = int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        self.current_frame = 0
        self.slider.setMaximum(max(1, self.total_frames - 1))
        self.slider.setValue(0)
        self.playing = autoplay
        self.update_timer_interval()
        self.btn_play.setText("⏸ Pause" if self.playing else "▶ Lecture")
        self.show_current_frame()
        return True

    def update_timer_interval(self):
        self.reset_playback_clock()
        interval = int(1000 / max(1.0, self.fps * self.playback_speed))
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.start(max(1, interval))

    def reset_playback_clock(self):
        self.playback_clock_start = time.monotonic()
        self.playback_clock_frame = self.current_frame

    def update_frame(self):
        if self.cap is None or not self.playing:
            return
        if self.current_frame >= self.total_frames:
            self.playing = False
            self.btn_play.setText("▶ Lecture")
            return
        elapsed = time.monotonic() - self.playback_clock_start
        target = min(self.total_frames, self.playback_clock_frame
                     + int(elapsed * self.fps * self.playback_speed))
        if target <= self.current_frame:
            return
        # Drop late display frames instead of accumulating slow motion.
        next_frame = int(self.cap.get(cv2.CAP_PROP_POS_FRAMES))
        if target - next_frame > max(1, int(self.fps * 2)):
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, target - 1)
        else:
            while next_frame < target - 1:
                if not self.cap.grab():
                    break
                next_frame += 1
        ret, frame = self.cap.read()
        if not ret:
            self.playing = False
            self.btn_play.setText("▶ Lecture")
            return
        self.current_frame = int(self.cap.get(cv2.CAP_PROP_POS_FRAMES))
        self.display_frame(frame)
        self.update_time_and_slider()

    def show_current_frame(self):
        if self.cap is None:
            return
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, self.current_frame)
        ret, frame = self.cap.read()
        if ret:
            self.display_frame(frame)
            self.update_time_and_slider()
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, self.current_frame)
        self.reset_playback_clock()

    def display_frame(self, frame):
        # Resize before RGB conversion and QPixmap creation, rather than moving
        # a full 4K image through Qt for a small video panel.
        height, width = frame.shape[:2]
        ratio = min(self.video_label.width() / width, self.video_label.height() / height, 1.0)
        if 0 < ratio < 1:
            frame = cv2.resize(frame, (max(1, int(width * ratio)), max(1, int(height * ratio))),
                               interpolation=cv2.INTER_AREA)
        frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        h, w, ch = frame_rgb.shape
        bytes_per_line = ch * w
        qimg = QImage(frame_rgb.data, w, h, bytes_per_line, QImage.Format_RGB888)
        pixmap = QPixmap.fromImage(qimg)
        pixmap = pixmap.scaled(self.video_label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.video_label.setPixmap(pixmap)

    def update_time_and_slider(self):
        self.time_label.setText(format_mmss(self.current_time_sec()))
        if not self.slider.isSliderDown():
            self.slider.setValue(self.current_frame)

    def seek_video(self):
        if self.cap is None:
            return
        self.current_frame = max(0, min(self.total_frames - 1, self.slider.value()))
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, self.current_frame)
        self.show_current_frame()

    def seek_to_seconds(self, seconds):
        if self.cap is None:
            return
        self.playing = False
        self.btn_play.setText("▶ Lecture")
        self.current_frame = max(0, min(self.total_frames - 1, int(seconds * self.fps)))
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, self.current_frame)
        self.show_current_frame()

    def toggle_play(self):
        if self.cap is None:
            return
        self.playing = not self.playing
        self.reset_playback_clock()
        self.btn_play.setText("⏸ Pause" if self.playing else "▶ Lecture")

    def set_speed(self, speed):
        self.playback_speed = float(speed)
        self.update_timer_interval()

    def skip_back(self):
        if self.cap is None:
            return
        self.current_frame = max(0, self.current_frame - int(self.skip_seconds * self.fps))
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, self.current_frame)
        self.show_current_frame()

    def skip_forward(self):
        if self.cap is None:
            return
        self.current_frame = min(max(0, self.total_frames - 1), self.current_frame + int(self.skip_seconds * self.fps))
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, self.current_frame)
        self.show_current_frame()

    def frame_back(self):
        if self.cap is None:
            return
        self.playing = False
        self.btn_play.setText("▶ Lecture")
        self.current_frame = max(0, self.current_frame - 1)
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, self.current_frame)
        self.show_current_frame()

    def frame_forward(self):
        if self.cap is None:
            return
        self.playing = False
        self.btn_play.setText("▶ Lecture")
        self.current_frame = min(max(0, self.total_frames - 1), self.current_frame + 1)
        self.cap.set(cv2.CAP_PROP_POS_FRAMES, self.current_frame)
        self.show_current_frame()

    def current_time_mmss(self):
        return format_mmss(self.current_time_sec())

    def current_time_sec(self):
        if self.cap is None:
            return 0.0
        return self.current_frame / self.fps

    # ========================================================
    # Tagging
    # ========================================================
    def ensure_zone_tracking(self):
        # A restored selection is still active when coding resumes. Start its
        # interval at the resumed playhead, never at the beginning of the video.
        if self.current_zone is None and self.last_zone in ('A', 'Z', 'E', 'R'):
            self.current_zone = self.last_zone
            self.zone_start_frame = self.current_frame

    def set_zone(self, zone):
        # On ferme la zone précédente pour pouvoir calculer ensuite
        # la possession par zone et les entrées dans les 22.
        if self.current_zone is not None and self.zone_start_frame is not None and self.current_zone != zone:
            self._end_zone_segment()

        if self.current_zone != zone:
            self.current_zone = zone
            self.zone_start_frame = self.current_frame

        self.last_zone = zone
        self.zone_label.setText(f"Zone actuelle : {zone}")

    def _end_zone_segment(self):
        if self.current_zone is None or self.zone_start_frame is None:
            return
        start_frame = self.zone_start_frame
        end_frame = self.current_frame
        duration_sec = max(0.0, (end_frame - start_frame) / self.fps)
        self.zone_occ_segments.append({
            "zone_view": self.current_zone,
            "start_mmss": format_mmss(start_frame / self.fps),
            "end_mmss": format_mmss(end_frame / self.fps),
            "duration_sec": duration_sec,
        })
        self.current_zone = None
        self.zone_start_frame = None

    def add_event(self, event_type):
        team = self.selected_team()
        return self.add_event_for_team(event_type, team)

    def add_event_for_team(self, event_type, team, penalty_type=""):
        metadata = {}
        if event_type == "penalite":
            if team == self.bidart_side():
                if not self.require_player():
                    return
                metadata = self.individual_metadata()
            metadata["penalty_basis"] = "committed"
        self.ensure_zone_tracking()
        time_str = self.current_time_mmss()
        time_sec = self.current_time_sec()
        zone_team = self.zone_for_team(team, self.last_zone, time_sec)
        if event_type == "penalite" and not penalty_type:
            penalty_type = "À préciser"
        ev = {
            "time_mmss": time_str,
            "event": event_type,
            "team": team,
            "team_name": self.display_team(team),
            "zone_view": self.last_zone,
            "zone_team": zone_team,
            "penalty_type": penalty_type,
        }
        ev.update(metadata)
        if event_type == "penalite":
            possession = self.neutral_team if self.neutral_active else self.current_possession_team
            if possession in ("home", "away"):
                ev["possession_team_at_fault"] = possession
        self.events.append(ev)
        self.undo_stack.append(("event", ev))
        if event_type == "penalite":
            offender = self.player_text(ev['player_number']) if ev.get('player_number') else self.display_team(team)
            self.individual_feedback.setText(time_str + " · " + offender + " · Faute commise")
            self.individual_feedback.setToolTip(self.individual_feedback.text())
        self.advance_player_selection(event_type)
        self.refresh_all()
        self.autosave_session()

    def add_score(self, points):
        team = self.selected_team()
        return self.add_score_for_team(points, team)

    def add_score_for_team(self, points, team, score_kind=None):
        metadata = {}
        if team == self.bidart_side():
            if not self.require_player():
                return
            metadata = self.individual_metadata()
        self.ensure_zone_tracking()
        score_kind = score_kind or {5: "essai", 3: "penalite", 2: "transformation"}.get(points, "")
        time_str = self.current_time_mmss()
        time_sec = self.current_time_sec()
        zone_team = self.zone_for_team(team, self.last_zone, time_sec)
        self.score[team] += points
        ev = {
            "time_mmss": time_str,
            "team": team,
            "team_name": self.display_team(team),
            "points": points,
            "score_home": self.score["home"],
            "score_away": self.score["away"],
            "zone_view": self.last_zone,
            "zone_team": zone_team,
        }
        ev.update(metadata)
        ev["score_kind"] = score_kind
        self.score_events.append(ev)
        self.undo_stack.append(("score", ev))
        self.advance_player_selection("score")
        self.refresh_all()
        self.autosave_session()

    def add_halftime(self):
        self.advance_player_selection("mi_temps")
        time_str = self.current_time_mmss()
        self.halftime_mmss = time_str
        if self.current_sequence_start_frame is not None:
            self.end_action()
        if self.current_possession_team is not None:
            self._end_possession()
        if self.neutral_active:
            self._end_neutral()
        ev = {
            "time_mmss": time_str,
            "event": "mi_temps",
            "team": "",
            "team_name": "",
            "zone_view": "",
            "zone_team": "",
            "penalty_type": "",
        }
        self.events.append(ev)
        self.undo_stack.append(("event", ev))
        self.refresh_all()
        self.autosave_session()

    def start_possession(self, team):
        self.ensure_zone_tracking()
        if self.current_sequence_start_frame is None:
            self.current_sequence_start_frame = self.current_frame

        if self.neutral_active:
            self._end_neutral()
        if self.current_possession_team is not None:
            self._end_possession()
        self.current_possession_team = team
        self.possession_start_frame = self.current_frame
        self.refresh_stats()

    def end_action(self):
        had_action = False
        if self.neutral_active:
            self._end_neutral()
            had_action = True
        if self.current_possession_team is not None:
            self._end_possession()
            had_action = True

        if self.current_sequence_start_frame is not None:
            start_frame = self.current_sequence_start_frame
            end_frame = self.current_frame
            duration_sec = max(0.0, (end_frame - start_frame) / self.fps)
            if duration_sec > 0:
                self.action_segments.append({
                    "start_mmss": format_mmss(start_frame / self.fps),
                    "end_mmss": format_mmss(end_frame / self.fps),
                    "duration_sec": duration_sec,
                    "duration_mmss": format_mmss(duration_sec),
                })
            self.current_sequence_start_frame = None
            had_action = True

        if not had_action:
            QMessageBox.information(self, "Fin action", "Aucune action en cours.")
        self.refresh_all()
        self.autosave_session()

    def _end_possession(self):
        if self.current_possession_team is None or self.possession_start_frame is None:
            return
        start_frame = self.possession_start_frame
        end_frame = self.current_frame
        duration_sec = max(0.0, (end_frame - start_frame) / self.fps)
        self.possession_segments.append({
            "team": self.current_possession_team,
            "team_name": self.display_team(self.current_possession_team),
            "start_mmss": format_mmss(start_frame / self.fps),
            "end_mmss": format_mmss(end_frame / self.fps),
            "duration_sec": duration_sec,
            "duration_mmss": format_mmss(duration_sec),
        })
        self.current_possession_team = None
        self.possession_start_frame = None

    def toggle_neutral(self):
        if not self.neutral_active:
            if self.current_possession_team not in ("home", "away"):
                QMessageBox.information(self, "Jeu au pied", "Sélectionne d’abord l’équipe en possession.")
                return
            self.neutral_team = self.current_possession_team
            if self.current_sequence_start_frame is None:
                self.current_sequence_start_frame = self.current_frame
            if self.current_possession_team is not None:
                self._end_possession()
            self.neutral_active = True
            self.neutral_start_frame = self.current_frame
            self.btn_neutral.setText("Jeu au pied ON")
        else:
            team = self.neutral_team
            self._end_neutral()
            if team in ("home", "away"):
                self.start_possession(team)
            self.btn_neutral.setText("Jeu au pied OFF")
        self.refresh_all()

    def _end_neutral(self):
        if not self.neutral_active or self.neutral_start_frame is None:
            return
        start_frame = self.neutral_start_frame
        end_frame = self.current_frame
        duration_sec = max(0.0, (end_frame - start_frame) / self.fps)
        self.neutral_segments.append({
            "team": self.neutral_team,
            "team_name": self.display_team(self.neutral_team) if self.neutral_team else "",
            "start_mmss": format_mmss(start_frame / self.fps),
            "end_mmss": format_mmss(end_frame / self.fps),
            "duration_sec": duration_sec,
            "duration_mmss": format_mmss(duration_sec),
        })
        self.neutral_active = False
        self.neutral_team = None
        self.neutral_start_frame = None
        self.btn_neutral.setText("Jeu au pied OFF")

    # ========================================================
    # Stats
    # ========================================================
    def on_period_changed(self, index):
        if index == 0:
            self.stats_period = "match"
        elif index == 1:
            self.stats_period = "mt1"
        else:
            self.stats_period = "mt2"
        self.refresh_dashboard()

    @batch_value
    def period_bounds(self):
        halftime = self.get_halftime_sec()
        # Use absolute last coded timestamp as match end (safer when coded times are absolute mm:ss)
        # fallback to total_playing_time_seconds() if no markers
        markers = []
        for ev in self.events + self.individual_events:
            t = parse_mmss(ev.get("time_mmss", "00:00"))
            if t >= 0:
                markers.append(t)
        for ev in self.score_events:
            t = parse_mmss(ev.get("time_mmss", "00:00"))
            if t >= 0:
                markers.append(t)
        for seg in self.possession_segments + self.neutral_segments + self.zone_occ_segments + self.action_segments:
            end = parse_mmss(seg.get("end_mmss", "00:00"))
            if end >= 0:
                markers.append(end)
        match_end = max(markers) if markers else self.total_playing_time_seconds()
        if self.current_possession_team is not None or self.neutral_active:
            match_end = max(match_end, self.current_frame / self.fps)

        if self.stats_period == "mt1":
            if halftime is None:
                return 0.0, match_end
            return 0.0, halftime

        if self.stats_period == "mt2":
            if halftime is None:
                return 0.0, match_end
            return halftime, match_end

        return 0.0, match_end

    def time_in_selected_period(self, time_mmss):
        t = parse_mmss(time_mmss or "00:00")
        start, end = self.period_bounds()
        if self.stats_period == "mt2":
            return start < t <= end or t >= start
        return start <= t <= end

    def filtered_events(self):
        return [ev for ev in self.events if self.time_in_selected_period(ev.get("time_mmss", "00:00"))]

    def filtered_score_events(self):
        return [ev for ev in self.score_events if self.time_in_selected_period(ev.get("time_mmss", "00:00"))]

    @batch_value
    def filtered_possession_segments(self):
        start, end = self.period_bounds()
        out = []
        for seg in self.possession_segments_snapshot():
            a = parse_mmss(seg.get("start_mmss", "00:00"))
            b = parse_mmss(seg.get("end_mmss", "00:00"))
            ov_start = max(a, start)
            ov_end = min(b, end) if end else b
            if ov_end > ov_start:
                copy = dict(seg)
                copy["duration_sec"] = ov_end - ov_start
                copy["start_mmss"] = format_mmss(ov_start)
                copy["end_mmss"] = format_mmss(ov_end)
                copy["duration_mmss"] = format_mmss(ov_end - ov_start)
                out.append(copy)
        return out

    def filtered_neutral_segments(self):
        start, end = self.period_bounds()
        out = []
        for seg in self.kick_segments_snapshot():
            a = parse_mmss(seg.get("start_mmss", "00:00"))
            b = parse_mmss(seg.get("end_mmss", "00:00"))
            ov_start = max(a, start)
            ov_end = min(b, end) if end else b
            if ov_end > ov_start:
                copy = dict(seg)
                copy["duration_sec"] = ov_end - ov_start
                copy["start_mmss"] = format_mmss(ov_start)
                copy["end_mmss"] = format_mmss(ov_end)
                copy["duration_mmss"] = format_mmss(ov_end - ov_start)
                out.append(copy)
        return out

    def selected_period_label(self):
        if self.stats_period == "mt1":
            return "Première mi-temps"
        if self.stats_period == "mt2":
            return "Deuxième mi-temps"
        return "Match complet"
    def team_event_count(self, event_type, team):
        return sum(1 for ev in self.filtered_events() if ev.get("event") == event_type and ev.get("team") == team)

    def lineout_stats(self, team):
        gagnees = self.team_event_count("touche_gagnee", team)
        obtenues = self.team_event_count("touche_obtenue", team)
        perdues = self.team_event_count("touche_perdue", team)
        total = gagnees + obtenues + perdues
        success = ((gagnees + obtenues) / total * 100) if total else 0.0
        return {
            "gagnees": gagnees,
            "obtenues": obtenues,
            "perdues": perdues,
            "total": total,
            "success": success,
        }

    def penalty_offender(self, event):
        # Existing sessions stored the beneficiary; new tags store the offender.
        if event.get("penalty_basis") == "committed":
            return event.get("team")
        return self.opponent_team(event.get("team"))

    def penalties_committed(self, team):
        return sum(ev.get("event") == "penalite" and self.penalty_offender(ev) == team
                   for ev in self.filtered_events())

    def penalty_context_counts(self):
        counts = {team: {key: 0 for key in ("offensive", "defensive", "unknown")}
                  for team in ("home", "away")}
        segments = self.possession_segments_snapshot()
        for ev in self.filtered_events():
            if ev.get("event") != "penalite":
                continue
            offender = self.penalty_offender(ev)
            if offender not in counts:
                continue
            possession = ev.get("possession_team_at_fault")
            if possession not in counts:
                t = parse_mmss(ev.get("time_mmss", "00:00"))
                candidates = [p for p in segments if p.get("team") in counts
                              and parse_mmss(p["start_mmss"]) < t <= parse_mmss(p["end_mmss"])]
                if not candidates:
                    candidates = [p for p in segments if p.get("team") in counts
                                  and parse_mmss(p["start_mmss"]) == t < parse_mmss(p["end_mmss"])]
                if not candidates:
                    # A penalty is often tagged after Fin action. Keep the last
                    # possession of that sequence until play restarts, never
                    # carrying it across halftime or into a new unknown sequence.
                    starts = [parse_mmss(s["start_mmss"]) for s in self.action_segments_snapshot()
                              if parse_mmss(s["start_mmss"]) <= t]
                    lower = max(starts) if starts else 0
                    halftime = self.get_halftime_sec()
                    if halftime is not None and t > halftime:
                        lower = max(lower, halftime)
                    previous = [p for p in segments if p.get("team") in counts
                                and lower < parse_mmss(p["end_mmss"]) <= t
                                and parse_mmss(p["start_mmss"]) < parse_mmss(p["end_mmss"])]
                    if previous:
                        last_end = max(parse_mmss(p["end_mmss"]) for p in previous)
                        candidates = [p for p in previous if parse_mmss(p["end_mmss"]) == last_end]
                teams = {p["team"] for p in candidates}
                possession = next(iter(teams)) if len(teams) == 1 else None
            category = "unknown" if possession not in counts else ("offensive" if possession == offender else "defensive")
            counts[offender][category] += 1
        return counts

    def penalty_counts_by_type(self):
        types = ["Discipline", "Ruck", "Maul", "Plaquage", "Hors-jeu", "À préciser"]
        data = {"home": {t: 0 for t in types}, "away": {t: 0 for t in types}}
        for ev in self.filtered_events():
            if ev.get("event") != "penalite":
                continue
            team = self.penalty_offender(ev)
            ptype = ev.get("penalty_type") or "À préciser"
            if ptype not in data.get(team, {}):
                data[team][ptype] = 0
            if team in data:
                data[team][ptype] += 1
        return data

    def opponent_team(self, team):
        return "away" if team == "home" else "home"

    def penalties_by_zone(self):
        zones = ["A", "Z", "E", "R"]
        data = {"home": {z: 0 for z in zones}, "away": {z: 0 for z in zones}}
        for ev in self.filtered_events():
            if ev.get("event") != "penalite":
                continue

            conceded_by = self.penalty_offender(ev)

            # On récupère la zone vue écran au moment du tag, puis on la convertit
            # dans le référentiel de l'équipe qui concède.
            zone_view = ev.get("zone_view") or ""
            t = parse_mmss(ev.get("time_mmss", "00:00"))
            zone_conceded_team = self.zone_for_team(conceded_by, zone_view, t)

            if conceded_by in data and zone_conceded_team in data[conceded_by]:
                data[conceded_by][zone_conceded_team] += 1
        return data

    def zone_segments_snapshot(self):
        segments = list(self.zone_occ_segments)
        if self.current_zone is not None and self.zone_start_frame is not None:
            start_frame = self.zone_start_frame
            end_frame = self.current_frame
            if end_frame > start_frame:
                segments.append({
                    "zone_view": self.current_zone,
                    "start_mmss": format_mmss(start_frame / self.fps),
                    "end_mmss": format_mmss(end_frame / self.fps),
                    "duration_sec": max(0.0, (end_frame - start_frame) / self.fps),
                })
        return segments

    def kick_segments_snapshot(self):
        segments = [dict(s) for s in self.neutral_segments]
        if self.neutral_active and self.neutral_start_frame is not None:
            start = self.neutral_start_frame / self.fps
            end = self.current_frame / self.fps
            if end > start:
                segments.append({"start_mmss": format_mmss(start), "end_mmss": format_mmss(end),
                                 "duration_sec": end - start, "duration_mmss": format_mmss(end - start),
                                 "team": self.neutral_team, "team_name": self.display_team(self.neutral_team)})
        for segment in segments:
            if segment.get("team") in ("home", "away"):
                continue
            start = parse_mmss(segment.get("start_mmss", "00:00"))
            previous = [p for p in self.possession_segments
                        if 0 <= start - parse_mmss(p.get("end_mmss", "00:00")) <= 5
                        and p.get("team") in ("home", "away")]
            if previous:
                latest = max(previous, key=lambda p: parse_mmss(p["end_mmss"]))
                segment["team"] = latest["team"]
                segment["team_name"] = self.display_team(latest["team"])
        return segments

    def unassigned_kick_seconds(self):
        return sum(s["duration_sec"] for s in self.filtered_neutral_segments() if s.get("team") not in ("home", "away"))

    @batch_value
    def possession_segments_snapshot(self):
        segments = list(self.possession_segments)
        if self.current_possession_team is not None and self.possession_start_frame is not None:
            start_frame = self.possession_start_frame
            end_frame = self.current_frame
            if end_frame > start_frame:
                segments.append({
                    "team": self.current_possession_team,
                    "team_name": self.display_team(self.current_possession_team),
                    "start_mmss": format_mmss(start_frame / self.fps),
                    "end_mmss": format_mmss(end_frame / self.fps),
                    "duration_sec": max(0.0, (end_frame - start_frame) / self.fps),
                    "duration_mmss": format_mmss(max(0.0, (end_frame - start_frame) / self.fps)),
                })
        # Add kicking time to its team, covering only gaps not already saved as possession.
        for kick in self.kick_segments_snapshot():
            if kick.get("team") not in ("home", "away"):
                continue
            gaps = [(parse_mmss(kick["start_mmss"]), parse_mmss(kick["end_mmss"]))]
            for existing in segments:
                a = parse_mmss(existing.get("start_mmss", "00:00"))
                b = parse_mmss(existing.get("end_mmss", "00:00"))
                rest = []
                for left, right in gaps:
                    if b <= left or a >= right:
                        rest.append((left, right))
                    else:
                        if left < a:
                            rest.append((left, a))
                        if b < right:
                            rest.append((b, right))
                gaps = rest
            for a, b in gaps:
                if b > a:
                    segments.append(dict(kick, kind="kick", start_mmss=format_mmss(a), end_mmss=format_mmss(b),
                                         duration_sec=b - a, duration_mmss=format_mmss(b - a)))
        return segments

    def infer_zone_segments_from_events(self, events, default_end=None):
        # Build zone segments from consecutive events that carry a zone_view
        evs = [e for e in sorted(events, key=lambda x: parse_mmss(x.get("time_mmss", "00:00"))) if e.get("zone_view")]
        segments = []
        if not evs:
            return segments
        for i, ev in enumerate(evs):
            start = parse_mmss(ev.get("time_mmss", "00:00"))
            if i + 1 < len(evs):
                end = parse_mmss(evs[i + 1].get("time_mmss", "00:00"))
            else:
                end = default_end or start
            if end <= start:
                end = start + 1.0
            segments.append({
                "zone_view": ev.get("zone_view"),
                "start_mmss": format_mmss(start),
                "end_mmss": format_mmss(end),
                "duration_sec": max(0.0, end - start),
            })
        return segments

    def infer_possession_segments_from_actions(self, action_segments, events):
        # For each action segment, infer possession team by majority of tagged events inside it.
        out = []
        for seg in action_segments:
            a = parse_mmss(seg.get("start_mmss", "00:00"))
            b = parse_mmss(seg.get("end_mmss", "00:00"))
            if b <= a:
                continue
            counts = {"home": 0, "away": 0}
            for ev in events:
                t = parse_mmss(ev.get("time_mmss", "00:00"))
                if a <= t <= b and ev.get("team") in counts:
                    counts[ev.get("team")] += 1
            team = None
            if counts["home"] > counts["away"]:
                team = "home"
            elif counts["away"] > counts["home"]:
                team = "away"
            else:
                # fallback: try to use team field on the first event in the interval
                for ev in events:
                    t = parse_mmss(ev.get("time_mmss", "00:00"))
                    if a <= t <= b and ev.get("team"):
                        team = ev.get("team")
                        break
            if team is None:
                continue
            duration = b - a
            out.append({
                "team": team,
                "team_name": self.display_team(team),
                "start_mmss": format_mmss(a),
                "end_mmss": format_mmss(b),
                "duration_sec": duration,
                "duration_mmss": format_mmss(duration),
            })
        return out

    def overlap_sec(self, a0, a1, b0, b1):
        return max(0.0, min(a1, b1) - max(a0, b0))

    @batch_value
    def possession_by_zone_team(self):
        zones = ["A", "Z", "E", "R"]
        res = {"home": {z: 0.0 for z in zones}, "away": {z: 0.0 for z in zones}}
        zone_segments = self.zone_segments_snapshot()
        poss_segments = self.filtered_possession_segments()

        for p in poss_segments:
            team = p.get("team")
            ps = parse_mmss(p.get("start_mmss", "00:00"))
            pe = parse_mmss(p.get("end_mmss", "00:00"))
            for zseg in zone_segments:
                zs = parse_mmss(zseg.get("start_mmss", "00:00"))
                ze = parse_mmss(zseg.get("end_mmss", "00:00"))
                ov = self.overlap_sec(ps, pe, zs, ze)
                if ov <= 0:
                    continue
                mid = (max(ps, zs) + min(pe, ze)) / 2
                zone_team = self.zone_for_team(team, zseg.get("zone_view", ""), mid)
                if team in res and zone_team in res[team]:
                    res[team][zone_team] += ov
        return res

    def occupation_seconds_by_team(self):
        """Live-ball time in each team's attacking half, regardless of possession."""
        result = {"home": 0.0, "away": 0.0}
        for sequence in self.filtered_action_segments():
            start = parse_mmss(sequence["start_mmss"])
            end = parse_mmss(sequence["end_mmss"])
            for zone in self.zone_segments_snapshot():
                a = max(start, parse_mmss(zone.get("start_mmss", "00:00")))
                b = min(end, parse_mmss(zone.get("end_mmss", "00:00")))
                if b <= a:
                    continue
                relative = self.zone_for_team("home", zone.get("zone_view", ""), (a + b) / 2)
                if relative in ("A", "Z", "E", "R"):
                    result["home" if relative in ("E", "R") else "away"] += b - a
        return result

    def entry_kick_intervals(self):
        """Intervals excluded only from entry counts, not possession time."""
        result = [(parse_mmss(k['start_mmss']), parse_mmss(k['end_mmss']), k.get('team'))
                  for k in self.kick_segments_snapshot()]
        possessions = self.possession_segments_snapshot()
        result += [(parse_mmss(p['start_mmss']), parse_mmss(p['end_mmss']), p.get('team'))
                   for p in possessions if p.get('kind') == 'kick']
        controls = {'passe', 'contact', 'ruck', 'franchissement', 'essai',
                    'maul', 'touche_gagnee', 'melee'}
        for kick in self.individual_events:
            if kick.get('event') != 'jeu_au_pied':
                continue
            a = parse_mmss(kick['time_mmss'])
            team = kick.get('team')
            if any(t == team and s <= a < e for s, e, t in result):
                continue
            # Individual kicks have no explicit end marker. End at the next
            # possession boundary, controlled action, sequence end or halftime.
            ends = [parse_mmss(p[key]) for p in possessions
                    for key in ('start_mmss', 'end_mmss') if parse_mmss(p[key]) > a]
            ends += [parse_mmss(s['end_mmss']) for s in self.action_segments_snapshot()
                     if parse_mmss(s['start_mmss']) <= a < parse_mmss(s['end_mmss'])]
            ends += [parse_mmss(e['time_mmss']) for e in self.individual_events + self.events + self.score_events
                     if (e.get('event') in controls or e.get('score_kind') == 'essai')
                     and parse_mmss(e['time_mmss']) > a]
            halftime = self.get_halftime_sec()
            if halftime is not None and halftime > a:
                ends.append(halftime)
            if ends:
                result.append((a, min(ends), team))
        return result

    @batch_value
    def entries_22_and_time(self):
        zones = self.possession_by_zone_team()
        time_22 = {"home": zones["home"].get("R", 0.0), "away": zones["away"].get("R", 0.0)}
        entries = {"home": 0, "away": 0}

        zone_segments = self.zone_segments_snapshot()
        poss_segments = sorted(self.filtered_possession_segments(),
                               key=lambda p: (parse_mmss(p.get("start_mmss", "00:00")),
                                              parse_mmss(p.get("end_mmss", "00:00"))))
        last_zone_by_team = {}
        halftime = self.get_halftime_sec()
        kick_intervals = self.entry_kick_intervals()
        sequence_ends = [parse_mmss(s['end_mmss']) for s in self.action_segments_snapshot()]
        previous_team, previous_end = None, None
        visited_halves = set()

        for p in poss_segments:
            team = p.get("team")
            ps = parse_mmss(p.get("start_mmss", "00:00"))
            pe = parse_mmss(p.get("end_mmss", "00:00"))
            if team not in entries or pe <= ps:
                continue
            # Adjacent segments of the same team can describe one possession.
            # A stoppage, a gap or an opponent possession starts a new one.
            if (team != previous_team or previous_end != ps
                    or ps in sequence_ends):
                visited_halves = set()
            previous_team, previous_end = team, pe
            parts = []
            for zseg in zone_segments:
                zs = parse_mmss(zseg.get("start_mmss", "00:00"))
                ze = parse_mmss(zseg.get("end_mmss", "00:00"))
                ov = self.overlap_sec(ps, pe, zs, ze)
                if ov <= 0:
                    continue
                s = max(ps, zs)
                e = min(pe, ze)
                cuts = {s, e}
                if halftime is not None and s < halftime < e:
                    cuts.add(halftime)
                for ks, ke, kt in kick_intervals:
                    if kt == team:
                        cuts.update(t for t in (ks, ke) if s < t < e)
                cuts = sorted(cuts)
                for a, b in zip(cuts, cuts[1:]):
                    mid = (a + b) / 2
                    zone_team = self.zone_for_team(team, zseg.get("zone_view", ""), mid)
                    half = 2 if halftime is not None and mid > halftime else 1
                    kicking = any(kt == team and ks <= mid < ke for ks, ke, kt in kick_intervals)
                    parts.append((a, b, zone_team, half, kicking))

            parts.sort(key=lambda x: x[0])
            for _, _, zt, half, kicking in parts:
                key = (team, half)
                prev = last_zone_by_team.get(key)
                if kicking and zt == 'R':
                    continue
                if zt == "R" and half not in visited_halves:
                    if prev != "R":
                        entries[team] += 1
                    # A restart in the same 22 also uses this possession's
                    # visit, even when zone memory avoids a second entry.
                    visited_halves.add(half)
                last_zone_by_team[key] = zt

        return entries, time_22

    def points_in_22(self):
        # On compte les points tagués dans la zone offensive R de l'équipe qui marque.
        pts = {"home": 0, "away": 0}
        for ev in self.filtered_score_events():
            team = ev.get("team")
            if ev.get("zone_team") == "R" and team in pts:
                pts[team] += int(ev.get("points", 0))
        return pts

    def points_for_team(self, team):
        return sum(int(ev.get("points", 0)) for ev in self.filtered_score_events() if ev.get("team") == team)

    def possession_seconds(self, team):
        return sum(s["duration_sec"] for s in self.filtered_possession_segments() if s["team"] == team)

    def effective_seconds(self):
        return sum(self.sequence_durations())

    def score_evolution_series(self):
        score_series = [{"time": 0.0, "home": 0, "away": 0}]
        home = 0
        away = 0
        for ev in self.filtered_score_events():
            team = ev.get("team")
            delta = int(ev.get("points", 0) or 0)
            if team == "home":
                home += delta
            elif team == "away":
                away += delta
            score_series.append({
                "time": parse_mmss(ev.get("time_mmss", "00:00")),
                "home": home,
                "away": away,
            })
        return score_series

    def build_stat_snapshot(self):
        possession_home = sum(s["duration_sec"] for s in self.filtered_possession_segments() if s["team"] == "home")
        possession_away = sum(s["duration_sec"] for s in self.filtered_possession_segments() if s["team"] == "away")
        neutral = sum(s["duration_sec"] for s in self.filtered_neutral_segments())
        effective = self.effective_seconds()
        total_playing_time = self.total_playing_time_seconds()
        ratio = (effective / total_playing_time) if total_playing_time else 0.0

        pos_zone = self.possession_by_zone_team()
        entries, time_22 = self.entries_22_and_time()
        points_22 = self.points_in_22()

        durations = self.sequence_durations()
        avg_seq = sum(durations) / len(durations) if durations else 0.0
        max_seq = max(durations) if durations else 0.0

        buckets = {"0_15": 0, "15_30": 0, "30_60": 0, "60_90": 0, "90_120": 0, "120_plus": 0}
        for d in durations:
            if d < 15:
                buckets["0_15"] += 1
            elif d < 30:
                buckets["15_30"] += 1
            elif d < 60:
                buckets["30_60"] += 1
            elif d < 90:
                buckets["60_90"] += 1
            elif d <= 120:
                buckets["90_120"] += 1
            else:
                buckets["120_plus"] += 1

        return {
            "general": {
                "penalties_by_context": self.penalty_context_counts(),
                "score": {"home": self.points_for_team("home"), "away": self.points_for_team("away")},
                "effective_seconds": effective,
                "possession_seconds": {"home": possession_home, "away": possession_away},
                "neutral_seconds": self.unassigned_kick_seconds(),
                "kick_seconds": neutral,
                "total_playing_time_seconds": total_playing_time,
                "ratio_tje_tjt": ratio,
                "team_names": {"home": self.home_team, "away": self.away_team},
            },
            "territory": {
                "occupation_seconds": self.occupation_seconds_by_team(),
                "possession_by_zone": pos_zone,
                "entries_22": entries,
                "time_in_22_seconds": time_22,
                "points_per_22_entry": {
                    "home": (points_22["home"] / entries["home"]) if entries["home"] else 0.0,
                    "away": (points_22["away"] / entries["away"]) if entries["away"] else 0.0,
                },
                "points_in_22": points_22,
            },
            "sequences": {
                "count": len(durations),
                "average_seconds": avg_seq,
                "max_seconds": max_seq,
                "distribution": buckets,
            },
            "score_evolution": self.score_evolution_series(),
        }

    def action_segments_snapshot(self):
        segments = list(self.action_segments)
        if self.current_sequence_start_frame is not None:
            a_frame = self.current_sequence_start_frame
            b_frame = self.current_frame
            if b_frame > a_frame:
                segments.append({
                    "start_mmss": format_mmss(a_frame / self.fps),
                    "end_mmss": format_mmss(b_frame / self.fps),
                    "duration_sec": max(0.0, (b_frame - a_frame) / self.fps),
                    "duration_mmss": format_mmss(max(0.0, (b_frame - a_frame) / self.fps)),
                })

        return segments

    def filtered_action_segments(self):
        start, end = self.period_bounds()
        out = []
        windows = self.playing_half_windows()
        halftime = self.get_halftime_sec()
        # Retain legacy periods without a coded kickoff; trim known periods to kickoff.
        ranges = [(0.0, end)] if halftime is None else [(0.0, halftime), (halftime, end)]
        ranges = [windows[i] or interval for i, interval in enumerate(ranges)]
        for seg in self.action_segments_snapshot():
            a = parse_mmss(seg.get("start_mmss", "00:00"))
            b = parse_mmss(seg.get("end_mmss", "00:00"))
            for half_start, half_end in ranges:
                ov_start = max(a, start, half_start)
                ov_end = min(b, end, half_end)
                if ov_end > ov_start:
                    copy = dict(seg)
                    copy["start_mmss"] = format_mmss(ov_start)
                    copy["end_mmss"] = format_mmss(ov_end)
                    copy["duration_sec"] = ov_end - ov_start
                    copy["duration_mmss"] = format_mmss(ov_end - ov_start)
                    out.append(copy)
        return out

    def sequence_durations(self):
        return [s["duration_sec"] for s in self.filtered_action_segments()]

    def try_phase_rows(self):
        team = self.bidart_side()
        possessions = sorted(self.possession_segments_snapshot(),
                             key=lambda p: (parse_mmss(p["start_mmss"]), parse_mmss(p["end_mmss"])))
        sequences = self.action_segments_snapshot()
        rows = []
        tries = sorted((e for e in self.filtered_score_events() if e.get("team") == team
                        and (e.get("score_kind") == "essai" or
                             (not e.get("score_kind") and e.get("points") == 5))),
                       key=lambda e: parse_mmss(e["time_mmss"]))
        for ev in tries:
            t = parse_mmss(ev["time_mmss"])
            row = {"Essai (vidéo)": ev["time_mmss"], "Marqueur": ev.get("player_name") or "Non attribué",
                   "Début possession": "—", "Fin retenue": "—", "Durée": "—",
                   "Phases de jeu": "—", "Note": "Possession ou séquence non identifiée"}
            # Allow a score tag one second after Fin action, as in Sare–Bidart.
            candidates = [s for s in sequences if parse_mmss(s["start_mmss"]) <= t
                          and t <= parse_mmss(s["end_mmss"]) + 1]
            if candidates:
                seq = max(candidates, key=lambda s: parse_mmss(s["start_mmss"]))
                lower = parse_mmss(seq["start_mmss"])
                upper = min(t, parse_mmss(seq["end_mmss"]))
                runs = []
                for p in possessions:
                    a = max(lower, parse_mmss(p["start_mmss"]))
                    b = min(upper, parse_mmss(p["end_mmss"]))
                    if b <= a:
                        continue
                    if runs and runs[-1][2] == p.get("team") and a <= runs[-1][1]:
                        runs[-1][1] = max(b, runs[-1][1])
                    else:
                        runs.append([a, b, p.get("team")])
                if runs and runs[-1][2] == team and runs[-1][1] == upper:
                    start, end, _ = runs[-1]
                    count = sum(e.get("event") == "ruck" and e.get("team") == team
                                and start <= parse_mmss(e.get("time_mmss", "00:00")) <= end
                                for e in self.individual_events)
                    row.update({"Début possession": format_mmss(start), "Fin retenue": format_mmss(end),
                                "Durée": format_mmss(end - start), "Phases de jeu": count,
                                "Note": "Fin de séquence 1 s avant le tag essai" if upper < t else ""})
            rows.append(row)
        return rows

    def effective_timeline(self):
        """
        Timeline chronologique des segments de jeu effectif.
        kind = possession ou kick.
        Pour les kicks, l'équipe est attribuée à la dernière possession juste avant le jeu au pied.
        """
        items = []
        for p in self.filtered_possession_segments():
            if p.get("kind") == "kick":
                continue
            items.append({
                "kind": "possession",
                "team": p.get("team"),
                "start": parse_mmss(p.get("start_mmss", "00:00")),
                "end": parse_mmss(p.get("end_mmss", "00:00")),
            })

        for n in self.filtered_neutral_segments():
            ns = parse_mmss(n.get("start_mmss", "00:00"))
            ne = parse_mmss(n.get("end_mmss", "00:00"))
            kicker = n.get("team")
            best_gap = 999999
            for p in self.filtered_possession_segments():
                pe = parse_mmss(p.get("end_mmss", "00:00"))
                gap = abs(ns - pe)
                if kicker is None and pe <= ns and gap < best_gap and gap <= 5.0:
                    best_gap = gap
                    kicker = p.get("team")
            items.append({
                "kind": "kick",
                "team": kicker,
                "start": ns,
                "end": ne,
            })

        items.sort(key=lambda x: (x["start"], x["end"]))
        return items

    def kick_counts_by_team(self):
        counts = {"home": 0, "away": 0}
        kicks = [ev for ev in self.individual_events if ev.get("event") == "jeu_au_pied"]
        matched = set()
        # Match at most one player action to each collective kicking interval.
        for segment in self.kick_segments_snapshot():
            team = segment.get("team")
            start = parse_mmss(segment.get("start_mmss", "00:00"))
            end = parse_mmss(segment.get("end_mmss", "00:00"))
            candidates = [i for i, ev in enumerate(kicks) if i not in matched
                          and ev.get("team") == team
                          and start <= parse_mmss(ev.get("time_mmss", "00:00")) <= end]
            if candidates:
                matched.add(candidates[0])
            elif team in counts and self.time_in_selected_period(segment.get("start_mmss")):
                counts[team] += 1
        for ev in kicks:
            if ev.get("team") in counts and self.time_in_selected_period(ev.get("time_mmss")):
                counts[ev["team"]] += 1
        return counts

    def turnover_counts_by_team(self):
        counts = {"home": 0, "away": 0}
        timeline = self.effective_timeline()
        previous_item = None

        for item in timeline:
            if item["kind"] != "possession":
                previous_item = item
                continue

            team = item.get("team")

            # Turnover uniquement si deux possessions adverses s'enchaînent directement.
            # Possession A -> Jeu au pied -> Possession B ne compte PAS.
            if (
                previous_item is not None
                and previous_item.get("kind") == "possession"
                and previous_item.get("team") in counts
                and team in counts
                and team != previous_item.get("team")
                and item["start"] == previous_item["end"]
                and item["start"] != self.get_halftime_sec()
                and not any(previous_item["start"] < parse_mmss(s.get("end_mmss", "00:00")) <= item["start"]
                            for s in self.action_segments)
                and not any(previous_item["start"] <= parse_mmss(ev.get("time_mmss", "00:00")) <= item["start"]
                            and ev.get("team") == previous_item["team"]
                            and ev.get("event") == "jeu_au_pied"
                            for ev in self.individual_events)
                and not any(parse_mmss(ev.get("time_mmss", "00:00")) == item["start"]
                            and ev.get("event") in ("penalite", "melee", "touche_obtenue", "touche_gagnee", "touche_perdue")
                            for ev in self.events)
            ):
                counts[team] += 1

            previous_item = item

        return counts

    def playing_half_windows(self):
        """Kickoff to halftime/end, excluding the interval between halves."""
        halftime = self.get_halftime_sec()
        kicks = [parse_mmss(s.get("start_mmss", "00:00"))
                 for s in self.kick_segments_snapshot()]
        kicks += [parse_mmss(e.get("time_mmss", "00:00"))
                  for e in self.individual_events if e.get("event") == "jeu_au_pied"]
        # An already coded live-ball sequence is evidence play has started,
        # even when the kickoff itself was not tagged as a kick.
        kicks += [parse_mmss(s.get("start_mmss", "00:00"))
                  for s in self.action_segments_snapshot()
                  if parse_mmss(s.get("end_mmss", "00:00")) > parse_mmss(s.get("start_mmss", "00:00"))]
        markers = [parse_mmss(e.get("time_mmss", "00:00"))
                   for e in self.events + self.score_events + self.individual_events]
        for segment in self.action_segments_snapshot() + self.possession_segments_snapshot() + self.kick_segments_snapshot():
            markers.append(parse_mmss(segment.get("end_mmss", "00:00")))
        last = max(markers + kicks, default=0.0)
        first = [t for t in kicks if halftime is None or t < halftime]
        second = [t for t in kicks if halftime is not None and t > halftime]
        return [(min(first), halftime if halftime is not None else last) if first else None,
                (min(second), last) if second else None]

    def total_playing_time_seconds(self):
        windows = self.playing_half_windows()
        selected = windows[:1] if self.stats_period == "mt1" else windows[1:] if self.stats_period == "mt2" else windows
        return sum(max(0.0, end - start) for window in selected if window
                   for start, end in [window])

    def build_summary(self):
        possession_home = sum(s["duration_sec"] for s in self.filtered_possession_segments() if s["team"] == "home")
        possession_away = sum(s["duration_sec"] for s in self.filtered_possession_segments() if s["team"] == "away")
        neutral = sum(s["duration_sec"] for s in self.filtered_neutral_segments())
        effective = self.effective_seconds()
        counts = Counter((ev.get("event"), ev.get("team")) for ev in self.filtered_events())
        score_home = self.points_for_team("home")
        score_away = self.points_for_team("away")
        return {
            "Match": f"{self.home_team} vs {self.away_team}",
            "Période": self.selected_period_label(),
            "Score": f"{score_home} - {score_away}",
            "Temps effectif": format_mmss(effective),
            "Temps total (hors pause)": format_mmss(self.total_playing_time_seconds()),
            "Nombre de séquences": len(self.sequence_durations()),
            "Ratio effectif / total": (f"{100 * effective / self.total_playing_time_seconds():.1f} %"
                                       if self.total_playing_time_seconds() else "Coup d’envoi à coder"),
            f"Possession {self.home_team}": format_mmss(possession_home),
            f"Possession {self.away_team}": format_mmss(possession_away),
            "Jeu au pied": format_mmss(neutral),
            f"Touches gagnées {self.home_team}": counts.get(("touche_gagnee", "home"), 0),
            f"Touches obtenues {self.home_team}": counts.get(("touche_obtenue", "home"), 0),
            f"Touches perdues {self.home_team}": counts.get(("touche_perdue", "home"), 0),
            f"Réussite touche {self.home_team}": f"{self.lineout_stats('home')['success']:.1f}%".replace(".", ","),
            f"Touches gagnées {self.away_team}": counts.get(("touche_gagnee", "away"), 0),
            f"Touches obtenues {self.away_team}": counts.get(("touche_obtenue", "away"), 0),
            f"Touches perdues {self.away_team}": counts.get(("touche_perdue", "away"), 0),
            f"Réussite touche {self.away_team}": f"{self.lineout_stats('away')['success']:.1f}%".replace(".", ","),
            f"Mauls {self.home_team}": counts.get(("maul", "home"), 0),
            f"Mauls {self.away_team}": counts.get(("maul", "away"), 0),
            f"Mêlées {self.home_team}": counts.get(("melee", "home"), 0),
            f"Mêlées {self.away_team}": counts.get(("melee", "away"), 0),
            f"Pénalités concédées {self.home_team}": self.penalties_committed("home"),
            f"Pénalités concédées {self.away_team}": self.penalties_committed("away"),
            f"Jeux au pied {self.home_team}": self.kick_counts_by_team()["home"],
            f"Jeux au pied {self.away_team}": self.kick_counts_by_team()["away"],
            f"Turnovers obtenus {self.home_team}": self.turnover_counts_by_team()["home"],
            f"Turnovers obtenus {self.away_team}": self.turnover_counts_by_team()["away"],
        }

    @calculation_batch
    def refresh_all(self):
        self.refresh_individual()
        self.refresh_team_combo()
        self.refresh_tag_boxes()
        self.score_label.setText(f"Score : {self.home_team} {self.score['home']} - {self.score['away']} {self.away_team}")
        self.score_label.setStyleSheet("font-size: 15px; font-weight: 700; color: #e7f0ff;")
        self.btn_pos_home.setText(f"Possession · {self.home_team}")
        self.btn_pos_away.setText(f"Possession · {self.away_team}")
        self.refresh_stats()
        self.refresh_tables()
        if self.pages.currentWidget() == self.stats_page:
            self.refresh_dashboard()
        self.refresh_event_timeline()
        self.refresh_action_history()

    def edit_history_action(self, row):
        source, index = row['key']
        collections = {'collectif': self.events, 'joueur': self.individual_events, 'score': self.score_events}
        if source not in collections or not 0 <= index < len(collections[source]):
            return
        original = dict(collections[source][index])
        frame = self.current_frame
        tracking = (self.current_zone is not None or self.current_possession_team is not None
                    or self.neutral_active or self.current_sequence_start_frame is not None)
        autosaving = self.autosave_timer.isActive()
        self.autosave_timer.stop()
        try:
            self.seek_to_seconds(row['seconds'])
            dialog = ActionEditor(self, source, original)
            accepted = dialog.exec() == QDialog.Accepted
            result = dialog.value() if accepted else None
        finally:
            # Looking back must not shorten live intervals on autosave.
            if tracking:
                self.seek_to_seconds(frame / self.fps)
                self.current_frame = frame
            if autosaving:
                self.autosave_timer.start()
        if result is not None:
            self.apply_history_edit(source, index, *result)

    def apply_history_edit(self, source, index, target_source, event):
        collections = {'collectif': self.events, 'joueur': self.individual_events, 'score': self.score_events}
        if collections[source][index] == event and source == target_source:
            return
        before = deepcopy(dict(events=self.events, individual_events=self.individual_events,
                               score_events=self.score_events, halftime_mmss=self.halftime_mmss))
        if source == target_source:
            collections[source][index] = dict(event)
        else:
            collections[source].pop(index)
            collections[target_source].append(dict(event))
        self.undo_stack.append(('history_edit', before))
        self.recompute_score()
        self.refresh_all()
        self.autosave_session()

    def refresh_action_history(self):
        if not hasattr(self, 'action_history'):
            return
        labels = dict(LABELS, touche_gagnee='Touche réussie', touche_perdue='Touche perdue',
                      touche_obtenue='Touche obtenue', melee='Mêlée', maul='Maul', mi_temps='Mi-temps')
        rows = []
        for source, events in [('collectif', self.events), ('joueur', self.individual_events), ('score', self.score_events)]:
            for index, event in enumerate(events):
                action = event.get('event') or event.get('score_kind') or 'score'
                label = labels.get(action, action.replace('_', ' ').capitalize())
                if source == 'score':
                    label = f"+{event.get('points', 0)} · {label}"
                number = event.get('player_number')
                detail = (f"N° {number} · " + event.get('player_name', '')) if number else 'Action collective'
                zone = {'A':'0–22 m', 'Z':'22–50 m', 'E':'50–22 m adverses', 'R':'22 m adverses'}.get(event.get('zone_team'), 'Zone non précisée')
                rows.append(dict(key=(source,index), action=(source+':'+action), label=label,
                                 time=event['time_mmss'], seconds=parse_mmss(event['time_mmss']),
                                 team=event.get('team',''), team_name=event.get('team_name',''),
                                 number=number, detail=detail, zone=zone))
        rows.sort(key=lambda r:r['seconds'])
        self.action_history.set_rows(rows)

    def refresh_stats(self):
        possession = self.neutral_team if self.neutral_active else self.current_possession_team
        self.btn_pos_home.setChecked(possession == "home")
        self.btn_pos_away.setChecked(possession == "away")
        self.btn_end_action.setChecked(self.current_sequence_start_frame is None and possession is None)
        summary = self.build_summary()
        active = ""
    
        if self.current_possession_team:
            active = f"\n\nAction en cours : possession {self.display_team(self.current_possession_team)}"
    
        if self.neutral_active:
            active = f"\n\nAction en cours : jeu au pied · possession {self.display_team(self.neutral_team)}"
    
        self.stats_label.setText(
            "\n".join([f"{k} : {v}" for k, v in summary.items()]) + active
        )

    def refresh_event_timeline(self):
        if not hasattr(self, "event_timeline"):
            return
        total_seconds = self.total_frames / self.fps if self.total_frames and self.fps else 1.0
        self.event_timeline.set_data(
            self.events,
            self.score_events,
            total_seconds,
            self.home_color,
            self.away_color,
            self.home_team,
            self.away_team,
        )

    @calculation_batch
    def refresh_dashboard(self):
        self.refresh_individual_stats()
        summary = self.build_summary()
        self.dashboard_header.setText(f"{self.match_name} | {self.match_date} | {self.home_team} vs {self.away_team} | {self.selected_period_label()}")

        pos_home = self.possession_seconds("home")
        pos_away = self.possession_seconds("away")
        neutral = sum(s["duration_sec"] for s in self.filtered_neutral_segments())
        effective = self.effective_seconds()

        melees_home = self.team_event_count("melee", "home")
        melees_away = self.team_event_count("melee", "away")
        lineout_home = self.lineout_stats("home")
        lineout_away = self.lineout_stats("away")
        touches_home = lineout_home["total"]
        touches_away = lineout_away["total"]
        pens_home = self.penalties_committed("home")
        pens_away = self.penalties_committed("away")
        kicks = self.kick_counts_by_team()
        turnovers = self.turnover_counts_by_team()

        self.card_score.set_data("Score", f"{self.points_for_team('home')} - {self.points_for_team('away')}")
        self.card_temps_effectif.set_data("Temps de jeu effectif", format_mmss(effective))
        self.card_pos_home.set_color(self.home_color)
        self.card_pos_away.set_color(self.away_color)
        self.card_pos_home.set_data(f"Possession {self.home_team}", format_mmss(pos_home))
        self.card_pos_away.set_data(f"Possession {self.away_team}", format_mmss(pos_away))
        self.card_melees.set_data("Nombre mêlées", melees_home, melees_away, self.home_color, self.away_color)
        self.card_touches.set_data(
            "Nombre touches",
            f"{touches_home}\nG:{lineout_home['gagnees']} O:{lineout_home['obtenues']} P:{lineout_home['perdues']}",
            f"{touches_away}\nG:{lineout_away['gagnees']} O:{lineout_away['obtenues']} P:{lineout_away['perdues']}",
            self.home_color,
            self.away_color,
        )
        self.card_lineout_success.set_data(
            "Réussite en touche",
            f"{lineout_home['success']:.1f}%".replace(".", ","),
            f"{lineout_away['success']:.1f}%".replace(".", ","),
            self.home_color,
            self.away_color,
        )
        self.card_penalites.set_data("Pénalités concédées", pens_home, pens_away, self.home_color, self.away_color)
        self.card_kicks.set_data("Jeux au pied", kicks["home"], kicks["away"], self.home_color, self.away_color)
        self.card_turnovers.set_data("Turnovers obtenus", turnovers["home"], turnovers["away"], self.home_color, self.away_color)
        contexts = self.penalty_context_counts()
        for card, title, key in ((self.card_pen_offense, "Fautes offensives", "offensive"),
                                 (self.card_pen_defense, "Fautes défensives", "defensive"),
                                 (self.card_pen_unknown, "Fautes non classées", "unknown")):
            card.set_data(title, contexts["home"][key], contexts["away"][key], self.home_color, self.away_color)
            card.setToolTip("Selon la possession au moment de la faute. Pendant un arrêt, la dernière possession de la séquence est conservée jusqu’à la reprise. Non classée si aucune possession n’est identifiable.")

        self.pie_possession.set_data("Possession", self.home_team, pos_home, self.home_color, self.away_team, pos_away, self.away_color)
        occupation = self.occupation_seconds_by_team()
        self.pie_occupation.set_data("Occupation", self.home_team, occupation["home"], self.home_color,
                                     self.away_team, occupation["away"], self.away_color)
        self.pie_occupation.setToolTip("Temps de ballon en vie dans la moitié adverse, sans condition de possession. Zones non renseignées exclues.")
        self.score_evolution_chart.set_data(self.score_evolution_series(), self.home_color, self.away_color)

        ptypes = self.penalty_counts_by_type()
        fault_categories = list(ptypes["home"].keys())
        self.bar_faults.set_data(
            "Types de fautes",
            fault_categories,
            self.home_team,
            [ptypes["home"].get(c, 0) for c in fault_categories],
            self.home_color,
            self.away_team,
            [ptypes["away"].get(c, 0) for c in fault_categories],
            self.away_color,
        )

        # Onglet zones : utiliser le snapshot calculé pour alimenter l'UI (plus robuste)
        snapshot = self.build_stat_snapshot()
        zones = ["A", "Z", "E", "R"]
        terr = snapshot.get("territory", {})
        pos_zone = terr.get("possession_by_zone", {"home": {z: 0 for z in zones}, "away": {z: 0 for z in zones}})
        # convertir en pourcentages (par équipe)
        total_zone_home = sum(pos_zone.get("home", {}).values()) or 1
        total_zone_away = sum(pos_zone.get("away", {}).values()) or 1
        zone_counts_home = [round(pos_zone["home"].get(z, 0) / total_zone_home * 100) for z in zones]
        zone_counts_away = [round(pos_zone["away"].get(z, 0) / total_zone_away * 100) for z in zones]

        pen_zones = self.penalties_by_zone()

        entries = terr.get("entries_22", {"home": 0, "away": 0})
        time_22 = terr.get("time_in_22_seconds", {"home": 0.0, "away": 0.0})
        pts_22 = terr.get("points_in_22", {"home": 0, "away": 0})
        entries_home = entries.get("home", 0)
        entries_away = entries.get("away", 0)
        pts22_home = (pts_22.get("home", 0) / entries_home) if entries_home else 0
        pts22_away = (pts_22.get("away", 0) / entries_away) if entries_away else 0

        self.card_entries_22.set_data("Entrées dans les 22 adverses", entries_home, entries_away, self.home_color, self.away_color)
        self.card_time_22.set_data("Temps passé dans les 22 adverses", format_mmss(time_22.get("home", 0.0)), format_mmss(time_22.get("away", 0.0)), self.home_color, self.away_color)
        self.card_points_per_22.set_data("Points par entrée dans les 22", f"{pts22_home:.2f}".replace(".", ","), f"{pts22_away:.2f}".replace(".", ","), self.home_color, self.away_color)
        self.bar_possession_zones.set_data("Possession par zone (%)", zones, self.home_team, zone_counts_home, self.home_color, self.away_team, zone_counts_away, self.away_color)
        self.bar_penalties_zones.set_data("Pénalités concédées par zone", zones, self.home_team, [pen_zones["home"][z] for z in zones], self.home_color, self.away_team, [pen_zones["away"][z] for z in zones], self.away_color)

        durations = self.sequence_durations()
        avg_seq = sum(durations) / len(durations) if durations else 0
        max_seq = max(durations) if durations else 0
        total_playing_time = self.total_playing_time_seconds()
        ratio = effective / total_playing_time if total_playing_time else 0
        self.card_total_playing_time.set_data("Temps de jeu total", format_mmss(total_playing_time))
        self.card_sequence_effective.set_data("Temps de jeu effectif", format_mmss(sum(durations)))
        self.card_effective_ratio.set_data("Ratio TJE / TJT", (f"{ratio * 100:.1f} %".replace(".", ",") if total_playing_time else "—"))
        self.card_avg_sequence.set_data("Durée séquence moyenne", format_mmss(avg_seq))
        self.card_max_sequence.set_data("Durée séquence max", format_mmss(max_seq))

        buckets = ["0-15s", "15-30s", "30-60s", "1′–1′30", "1′30–2′"]
        if any(d > 120 for d in durations):
            buckets.append("2′ et +")
        counts = [0] * len(buckets)
        totals = [0.0] * len(buckets)
        for d in durations:
            if d < 15:
                idx = 0
            elif d < 30:
                idx = 1
            elif d < 60:
                idx = 2
            elif d < 90:
                idx = 3
            elif d <= 120:
                idx = 4
            else:
                idx = 5
            counts[idx] += 1
            totals[idx] += d / 60
        self.bar_sequences.set_data(buckets, counts, totals)
        timing_rows = [{"Type": "Tps de jeu"}, {"Type": "TJ effectif"}, {"Type": "Ratio TJE/TJT"}]
        selected = self.stats_period
        try:
            for period, title in (("all", "Match"), ("mt1", "MT1"), ("mt2", "MT2")):
                self.stats_period = period
                total = self.total_playing_time_seconds()
                live = self.effective_seconds()
                timing_rows[0][title] = format_mmss(total)
                timing_rows[1][title] = format_mmss(live)
                timing_rows[2][title] = f"{live / total:.2f}".replace(".", ",") if total else "—"
        finally:
            self.stats_period = selected
        self.fill_table(self.period_times_table, timing_rows, ["Type", "Match", "MT1", "MT2"])
        for row in (0, 2):
            for col in range(4):
                self.period_times_table.item(row, col).setBackground(QColor("#ed702c"))
        self.period_times_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for row in range(3):
            for col in range(4):
                self.period_times_table.item(row, col).setTextAlignment(Qt.AlignCenter)

        rows = [{"Stat": k, "Valeur": v} for k, v in summary.items()]
        self.fill_table(self.stats_detail_table, rows, ["Stat", "Valeur"])
        self.fill_table(self.sequence_detail_table,
                        [{"Séquence": i, "Début": s["start_mmss"], "Fin": s["end_mmss"],
                          "Durée": s["duration_mmss"]}
                         for i, s in enumerate(self.filtered_action_segments(), 1)],
                        ["Séquence", "Début", "Fin", "Durée"])
        self.fill_table(self.try_phases_table, self.try_phase_rows(),
                        ["Essai (vidéo)", "Marqueur", "Début possession", "Fin retenue", "Durée", "Phases de jeu", "Note"])

    def fill_table(self, table, rows, headers):
        table.clear()
        table.setRowCount(len(rows))
        table.setColumnCount(len(headers))
        captions = {"time_mmss": "Temps", "event": "Action", "team": "Équipe",
                    "team_name": "Nom équipe", "player_number": "N°", "player_name": "Joueur",
                    "player_in_number": "N° entrant", "player_in_name": "Entrant", "action": "Action",
                    "points": "Points", "score_kind": "Type", "score_home": "Score dom.", "score_away": "Score ext.",
                    "zone_view": "Zone vidéo", "zone_team": "Zone équipe", "penalty_type": "Faute",
                    "start_mmss": "Début", "end_mmss": "Fin", "duration_sec": "Durée (s)", "duration_mmss": "Durée"}
        table.setHorizontalHeaderLabels([captions.get(h, h) for h in headers])
        for r_idx, row in enumerate(rows):
            for c_idx, h in enumerate(headers):
                item = QTableWidgetItem(str(row.get(h, "")))
                table.setItem(r_idx, c_idx, item)
        table.resizeColumnsToContents()

    def refresh_tables(self):
        self.fill_table(self.events_table, self.events, ["time_mmss", "event", "team", "team_name", "player_number", "player_name", "zone_view", "zone_team", "penalty_type"])
        self.fill_table(self.score_table, self.score_events, ["time_mmss", "team", "team_name", "points", "score_kind", "player_number", "player_name", "score_home", "score_away", "zone_view", "zone_team"])
        self.fill_table(self.possession_table, self.possession_segments_snapshot(), ["team", "team_name", "start_mmss", "end_mmss", "duration_sec", "duration_mmss"])
        self.fill_table(self.neutral_table, self.kick_segments_snapshot(), ["team_name", "start_mmss", "end_mmss", "duration_sec", "duration_mmss"])

    def undo_last_action(self):
        if not self.undo_stack:
            QMessageBox.information(self, "Annuler", "Aucun tag à supprimer.")
            return

        kind, value = self.undo_stack.pop()
        if kind == 'history_edit':
            for name in ('events', 'individual_events', 'score_events', 'halftime_mmss'):
                setattr(self, name, deepcopy(value[name]))
            self.recompute_score()
            self.refresh_all()
            self.autosave_session()
            return
        if kind == "individual":
            if value in self.individual_events:
                self.individual_events.remove(value)
            self.individual_feedback.setText("Dernière action individuelle annulée.")
            self.refresh_all()
            self.autosave_session()
            return

        if kind == "event":
            if value in self.events:
                self.events.remove(value)
            if value.get("event") == "mi_temps":
                self.halftime_mmss = None
                for ev in self.events:
                    if ev.get("event") == "mi_temps":
                        self.halftime_mmss = ev.get("time_mmss")
            self.refresh_all()
            self.autosave_session()
            return

        if kind == "score":
            if value in self.score_events:
                self.score_events.remove(value)
            self.recompute_score()
            self.refresh_all()
            self.autosave_session()
            return

    def recompute_score(self):
        self.score = {"home": 0, "away": 0}
        for ev in self.score_events:
            team = ev.get("team")
            pts = int(ev.get("points", 0))
            if team in self.score:
                self.score[team] += pts
            ev["score_home"] = self.score["home"]
            ev["score_away"] = self.score["away"]

    # ========================================================
    # Sauvegarde / historique / export
    # ========================================================
    @calculation_batch
    def session_data(self):
        selected_period = self.stats_period
        period_snapshots = {}
        try:
            for period, key in (("all", "match"), ("mt1", "mt1"), ("mt2", "mt2")):
                self.stats_period = period
                period_snapshots[key] = self.build_stat_snapshot()
            self.stats_period = "all"
            score_evolution = self.score_evolution_series()
        finally:
            self.stats_period = selected_period
        return {
            **self.individual_session_data(),
            "match_name": self.match_name,
            "match_date": self.match_date,
            "home_team": self.home_team,
            "away_team": self.away_team,
            "home_color": self.home_color,
            "away_color": self.away_color,
            "left_team_first_half": self.left_team_first_half,
            "video_path": self.video_path,
            "events": self.events,
            "score_events": self.score_events,
            "score": self.score,
            "score_evolution": score_evolution,
            "stats_snapshot": period_snapshots["match"],
            "stats_snapshot_periods": period_snapshots,
            "action_segments": self.action_segments_snapshot(),
            "current_sequence_start_frame": None,
            "possession_segments": self.possession_segments_snapshot(),
            "neutral_segments": self.kick_segments_snapshot(),
            "zone_occ_segments": self.zone_segments_snapshot(),
            "last_zone": self.last_zone,
            "halftime_mmss": self.halftime_mmss,
            "undo_stack": self.undo_stack,
            "autosave_path": self.last_autosave_path,
        }

    def current_session_filename(self):
        base = safe_filename(f"{self.match_name}_{self.match_date}")
        return os.path.join(self.app_dir, f"autosave_{base}.json")

    def autosave_session(self):
        if self.match_name in ("Aucun match", ""):
            return
        try:
            path = self.last_autosave_path or self.current_session_filename()
            self.last_autosave_path = path
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.session_data(), f, ensure_ascii=False, indent=2)
        except Exception as e:
            print("Erreur autosave :", e)

    def save_to_history(self):
        path = self.last_autosave_path or self.current_session_filename()
        self.last_autosave_path = path
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.session_data(), f, ensure_ascii=False, indent=2)
        QMessageBox.information(self, "Historique", "Match sauvegardé dans l’historique.")
        self.refresh_history()

    def refresh_history(self):
        self.history_list.clear()
        files = [f for f in os.listdir(self.app_dir) if f.endswith(".json")]
        files.sort(reverse=True)
        for file in files:
            path = os.path.join(self.app_dir, file)
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                name = data.get("match_name", file)
                date = data.get("match_date", "")
                home = data.get("home_team", "Domicile")
                away = data.get("away_team", "Extérieur")
                score = data.get("score", {"home": 0, "away": 0})
                text = f"{name} | {date} | {home} {score.get('home', 0)} - {score.get('away', 0)} {away}"
            except Exception:
                text = file
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, path)
            self.history_list.addItem(item)

    def open_selected_history_match(self):
        item = self.history_list.currentItem()
        if item is None:
            QMessageBox.information(self, "Historique", "Sélectionne un match.")
            return
        self.load_session_path(item.data(Qt.UserRole))
        self.go_analysis()

    def delete_selected_history_match(self):
        item = self.history_list.currentItem()
        if item is None:
            QMessageBox.information(self, "Historique", "Sélectionne un match à supprimer.")
            return

        path = item.data(Qt.UserRole)
        confirm = QMessageBox.question(
            self,
            "Supprimer",
            "Supprimer définitivement cette analyse de l’historique ?",
            QMessageBox.Yes | QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return

        try:
            if os.path.exists(path):
                os.remove(path)
            if self.last_autosave_path == path:
                self.last_autosave_path = None
            self.refresh_history()
        except Exception as e:
            QMessageBox.critical(self, "Erreur suppression", str(e))

    def save_session_as(self):
        path, _ = QFileDialog.getSaveFileName(self, "Sauvegarder session", f"session_{safe_filename(self.match_name)}.json", "JSON (*.json)")
        if not path:
            return
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.session_data(), f, ensure_ascii=False, indent=2)
        QMessageBox.information(self, "Sauvegarde", "Session sauvegardée.")

    def load_session_from_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Charger session", "", "JSON (*.json)")
        if path:
            self.load_session_path(path)

    def load_session_path(self, path):
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        match_info = data.get("match", {}) if isinstance(data.get("match"), dict) else {}

        self.match_name = data.get("match_name", match_info.get("name", "Match chargé"))
        self.match_date = data.get("match_date", match_info.get("date", ""))
        self.home_team = data.get("home_team", match_info.get("home_team", "Domicile"))
        self.away_team = data.get("away_team", match_info.get("away_team", "Extérieur"))
        self.home_color = data.get("home_color", match_info.get("home_color", "#2563eb"))
        self.away_color = data.get("away_color", match_info.get("away_color", "#dc2626"))

        self.left_team_first_half = data.get("left_team_first_half", "home")
        self.events = data.get("events", [])
        self.score_events = data.get("score_events", [])
        self.load_individual(data)

        score_root = data.get("score")
        if not isinstance(score_root, dict):
            score_root = match_info.get("score_current")
        if not isinstance(score_root, dict):
            score_root = data.get("score_current", {"home": 0, "away": 0})
        self.score = score_root if isinstance(score_root, dict) else {"home": 0, "away": 0}
        if self.score_events:
            self.recompute_score()

        self.action_segments = data.get("action_segments", [])
        self.current_sequence_start_frame = data.get("current_sequence_start_frame", None)
        self.undo_stack = data.get("undo_stack", [])
        self.last_autosave_path = data.get("autosave_path", path)
        self.possession_segments = data.get("possession_segments", [])
        self.neutral_segments = data.get("neutral_segments", [])
        self.current_possession_team = None
        self.possession_start_frame = None
        self.neutral_active = False
        self.neutral_start_frame = None
        self.neutral_team = None
        self.btn_neutral.setText("Jeu au pied OFF")
        self.zone_occ_segments = data.get("zone_occ_segments", [])
        self.last_zone = data.get("last_zone", "")
        self.current_zone = None
        self.zone_start_frame = None

        self.halftime_mmss = data.get("halftime_mmss", match_info.get("halftime_mmss"))
        # If zone or possession segments are missing in legacy export, try to infer them
        if not data.get("zone_occ_segments"):
            # use action_segments end or last event as default end
            default_end = None
            try:
                all_times = []
                for seg in data.get("action_segments", []):
                    all_times.append(parse_mmss(seg.get("end_mmss", "00:00")))
                for ev in data.get("events", []):
                    all_times.append(parse_mmss(ev.get("time_mmss", "00:00")))
                default_end = max(all_times) if all_times else None
            except Exception:
                default_end = None
            self.zone_occ_segments = self.infer_zone_segments_from_events(data.get("events", []), default_end)
        else:
            self.zone_occ_segments = data.get("zone_occ_segments", [])

        if not data.get("possession_segments"):
            self.possession_segments = self.infer_possession_segments_from_actions(data.get("action_segments", []), data.get("events", []))
        else:
            self.possession_segments = data.get("possession_segments", [])

        # Recompute stats snapshot on load to avoid using stale embedded snapshots
        # (legacy exports sometimes contain zeroed territory KPIs).
        try:
            self.stats_snapshot = self.build_stat_snapshot()
        except Exception:
            # Fallback to provided snapshot if recompute fails
            self.stats_snapshot = data.get("stats_snapshot") or {}
        if data.get("score_evolution"):
            self.score_evolution = data.get("score_evolution", [])

        video_path = data.get("video_path")
        if video_path and os.path.exists(video_path):
            self.open_video_path(video_path, autoplay=False)
        self.zone_label.setText(f"Zone actuelle : {self.last_zone or 'aucune'}")
        self.refresh_team_combo()
        self.update_match_label()
        # Rafraîchir entièrement l'UI pour afficher immédiatement les infos du match chargé
        try:
            self.refresh_all()
        except Exception:
            pass
        self.refresh_all()
        QMessageBox.information(self, "Chargement", "Session chargée.")

    def export_excel(self):
        path, _ = QFileDialog.getSaveFileName(self, "Exporter Excel", f"stats_{safe_filename(self.match_name)}.xlsx", "Excel (*.xlsx)")
        if not path:
            return
        wb = Workbook()
        ws = wb.active
        ws.title = "SUMMARY"
        summary = self.build_summary()
        ws.append(["Stat", "Valeur"])
        for k, v in summary.items():
            ws.append([k, v])

        def write_sheet(name, rows, headers):
            sheet = wb.create_sheet(name)
            sheet.append(headers)
            for row in rows:
                sheet.append([row.get(h, "") for h in headers])

        write_sheet("EVENTS", self.events, ["time_mmss", "event", "team", "team_name", "player_number", "player_name", "zone_view", "zone_team", "penalty_type", "penalty_basis"])
        write_sheet("SCORE", self.score_events, ["time_mmss", "team", "team_name", "points", "score_kind", "player_number", "player_name", "score_home", "score_away", "zone_view", "zone_team"])
        individual_stats = self.individual_stats()
        write_sheet("JOUEURS_BIDART", individual_stats, list(individual_stats[0]) if individual_stats else ["N°", "Joueur"])
        write_sheet("ACTIONS_BIDART", self.individual_rows(), ["time_mmss", "event", "player_number", "player_name", "player_in_number", "player_in_name", "points", "zone_view", "zone_team"])
        write_sheet("EFFECTIF_BIDART", [{"numero": n, "nom": name} for n, name in self.bidart_roster.items()], ["numero", "nom"])
        write_sheet("POSSESSION", self.possession_segments_snapshot(), ["team", "team_name", "start_mmss", "end_mmss", "duration_sec", "duration_mmss", "kind"])
        write_sheet("JEU_AU_PIED", self.kick_segments_snapshot(), ["team", "team_name", "start_mmss", "end_mmss", "duration_sec", "duration_mmss"])
        write_sheet("SEQUENCES", self.filtered_action_segments(), ["start_mmss", "end_mmss", "duration_sec", "duration_mmss"])
        try:
            wb.save(path)
            QMessageBox.information(self, "Export", f"Excel généré :\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "Erreur export", str(e))

    def recompute_and_refresh(self):
        try:
            self.stats_snapshot = self.build_stat_snapshot()
            # also recompute score evolution and score if possible
            if self.score_events:
                try:
                    self.recompute_score()
                except Exception:
                    pass
            self.refresh_all()
            QMessageBox.information(self, "Recompute", "Snapshot recalculé et UI rafraîchie.")
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Échec recompute: {e}")

    def closeEvent(self, event):
        if self.cap is not None:
            self.cap.release()
        event.accept()

    def toggle_sidebar(self, checked=None):
        if not hasattr(self, "sidebar"):
            return

        visible = not self.sidebar.isHidden()
        self.sidebar.setVisible(not visible)
        QTimer.singleShot(0, self.refresh_video_after_sidebar_toggle)

        if hasattr(self, "sidebar_toggle_button"):
            self.sidebar_toggle_button.setVisible(visible)
            self.sidebar_toggle_button.raise_()

        if hasattr(self, "toggle_sidebar_action"):
            self.toggle_sidebar_action.setChecked(visible)
            self.toggle_sidebar_action.setText(
                "Afficher le bandeau latéral" if visible else "Masquer le bandeau latéral"
            )

    def refresh_video_after_sidebar_toggle(self):
        if not self.playing:
            self.show_current_frame()

    def show_sidebar(self):
        if hasattr(self, "sidebar"):
            self.sidebar.show()
        if hasattr(self, "sidebar_toggle_button"):
            self.sidebar_toggle_button.hide()
        if hasattr(self, "toggle_sidebar_action"):
            self.toggle_sidebar_action.setChecked(False)
            self.toggle_sidebar_action.setText("Masquer le bandeau latéral")


if __name__ == "__main__":
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    window = RugbyAnalysisApp()
    window.show()
    if not getattr(app, "_rugby_app_exec_started", False):
        app._rugby_app_exec_started = True
        sys.exit(app.exec())
