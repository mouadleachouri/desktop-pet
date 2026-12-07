#!/usr/bin/env python3
"""A tiny desktop pet that walks on the screen floor, window tops, and contrast edges.

Runs as a small, frameless, always-on-top, transparent window sized to the
sprite itself (not a fullscreen overlay), so it never intercepts clicks
outside its own bounding box. Click-and-drag to pick it up; right-click to
quit.

Beyond the screen floor, the pet can stand on the visible top edge of any
window (live geometry pushed by a KWin script, see kwin_bridge.py) and on
horizontal contrast edges *inside* windows -- toolbars, dividers, tops of
images -- found by screenshotting a small strip below it while it falls
(see contrast.py). It rides windows that get dragged, follows edges that
scroll, and tumbles off when its footing vanishes or it walks past the end.

Must run under XWayland (QT_QPA_PLATFORM=xcb) on Wayland sessions, since
Wayland forbids clients from positioning their own top-level windows. Forced
below, before QApplication is constructed, so this holds regardless of how
the script is launched (run.sh, the desktop entry, a terminal, ...).
"""

import html
import os
import random
import signal
import sys
from enum import Enum, auto

os.environ.setdefault("QT_QPA_PLATFORM", "xcb")

from PySide6.QtCore import QPoint, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QActionGroup, QIcon, QPixmap, QTransform
from PySide6.QtMultimedia import QSoundEffect
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSystemTrayIcon,
    QWidget,
)

import contrast
import pets
import surfaces
from kwin_bridge import KWinBridge
from mpris_watcher import MprisWatcher

SPEED = 2  # px per tick while walking
FALL_SPEED = 10  # px per tick while falling
ANIM_TICK_MS = 150
STEP_TICK_MS = 33
GROUND_MARGIN = 0  # px above the bottom of the available screen area
MIN_SURFACE_WIDTH = 24  # window-top segments narrower than this aren't walkable
DROP_GRACE = 18  # px above the feet a surface may be and still catch a dropped pet
WALK_GRACE = 2  # same, for falls the pet caused itself (walk-offs, lost footing)
SURFACE_SNAP = 4  # px within which a contrast edge is assumed to be a window top
CONTRAST_LOOKAHEAD = 110  # px scanned left/right of the pet when tracking a contrast surface
SUPPORT_SCAN_WALK_MS = 160  # contrast-surface recheck cadence while walking...
SUPPORT_SCAN_IDLE_MS = 400  # ...and while idling on it
FLIP_TRANSFORM = QTransform().scale(-1, 1)
BUBBLE_DURATION_MS = 6000
BUBBLE_MAX_WIDTH = 240
ART_SIZE = 48
REACTION_IMAGE_SIZE = 130
IGNORE_DRAG_PROBABILITY = 0.25
IGNORE_DRAG_IMAGE = os.path.join(os.path.dirname(__file__), "assets", "dog_ignoring.png")
APP_ICON = os.path.join(os.path.dirname(__file__), "assets", "icon.png")


class SpeechBubble(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.X11BypassWindowManagerHint
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)

        # the container (not `self`) carries the visible chrome -- QFrame reliably
        # paints stylesheet backgrounds/borders, which a bare translucent QWidget doesn't
        self.container = QFrame(self)
        self.container.setStyleSheet(
            "background-color: rgb(123, 123, 125);"  # matches the cat sprite's body gray
            "border: 3px solid black; border-radius: 10px;"
        )

        self.art_label = QLabel(self.container)
        self.art_label.setFixedSize(ART_SIZE, ART_SIZE)
        self.art_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.art_label.setStyleSheet(
            "border: 2px solid black; border-radius: 4px; background: rgb(90, 90, 92);"
        )
        self.art_label.hide()

        self.text_label = QLabel(self.container)
        self.text_label.setWordWrap(True)
        self.text_label.setMaximumWidth(BUBBLE_MAX_WIDTH)
        self.text_label.setStyleSheet("color: black; font-size: 12px; border: none; background: transparent;")

        self.image_label = QLabel(self.container)
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setStyleSheet("border: none; background: transparent;")
        self.image_label.hide()

        container_layout = QHBoxLayout(self.container)
        container_layout.setContentsMargins(10, 8, 10, 8)
        container_layout.setSpacing(8)
        container_layout.addWidget(self.art_label)
        container_layout.addWidget(self.text_label)
        container_layout.addWidget(self.image_label)

        outer_layout = QHBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.addWidget(self.container)

        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self.hide)

        self._network_manager = QNetworkAccessManager(self)
        self._art_request_id = 0

        self._anchor_x = 0
        self._anchor_y = 0

    def show_text(self, text, anchor_x, anchor_y, art_url=""):
        self.image_label.hide()
        self.text_label.show()
        self.text_label.setText(text)
        self._load_art(art_url)
        self.adjustSize()
        self._anchor_x, self._anchor_y = anchor_x, anchor_y
        self.reposition(anchor_x, anchor_y)
        self.show()
        self.hide_timer.start(BUBBLE_DURATION_MS)

    def show_image(self, path, anchor_x, anchor_y):
        self.art_label.hide()
        self.text_label.hide()
        pix = QPixmap(path)
        if not pix.isNull():
            scaled = pix.scaled(
                REACTION_IMAGE_SIZE,
                REACTION_IMAGE_SIZE,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.image_label.setFixedSize(scaled.size())
            self.image_label.setPixmap(scaled)
            self.image_label.show()
        self.adjustSize()
        self._anchor_x, self._anchor_y = anchor_x, anchor_y
        self.reposition(anchor_x, anchor_y)
        self.show()
        self.hide_timer.start(BUBBLE_DURATION_MS)

    def reposition(self, anchor_x, anchor_y):
        self._anchor_x, self._anchor_y = anchor_x, anchor_y
        if not self.isVisible():
            return
        screen = QApplication.primaryScreen().geometry()
        x = int(anchor_x - self.width() / 2)
        x = max(screen.x(), min(x, screen.x() + screen.width() - self.width()))
        y = max(screen.y(), int(anchor_y - self.height() - 12))
        self.move(x, y)

    # ---- album art ----
    def _load_art(self, art_url):
        self._art_request_id += 1
        request_id = self._art_request_id

        if not art_url:
            self.art_label.hide()
            return

        url = QUrl(art_url)
        if url.isLocalFile():
            self._set_art_pixmap(QPixmap(url.toLocalFile()))
            return

        reply = self._network_manager.get(QNetworkRequest(url))
        reply.finished.connect(lambda: self._on_art_downloaded(reply, request_id))

    def _on_art_downloaded(self, reply, request_id):
        pix = QPixmap()
        if request_id == self._art_request_id and reply.error() == QNetworkReply.NetworkError.NoError:
            pix.loadFromData(reply.readAll())
        reply.deleteLater()
        if request_id == self._art_request_id:
            self._set_art_pixmap(pix)

    def _set_art_pixmap(self, pix):
        if pix.isNull():
            self.art_label.hide()
        else:
            scaled = pix.scaled(
                ART_SIZE,
                ART_SIZE,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.art_label.setPixmap(scaled)
            self.art_label.show()
        self.adjustSize()
        self.reposition(self._anchor_x, self._anchor_y)


class State(Enum):
    WALK = auto()
    IDLE = auto()
    FALL = auto()
    DRAGGED = auto()


class Pet(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.X11BypassWindowManagerHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)

        self.label = QLabel(self)
        self.frame_index = 0
        self.facing_right = True

        self.screen_rect = QApplication.primaryScreen().geometry()
        available = QApplication.primaryScreen().availableGeometry()
        self.floor_bottom = available.y() + available.height() - GROUND_MARGIN

        self.state = State.IDLE
        self.state_timer = 0
        self.drag_offset = QPoint()

        self.walk_on_windows = pets.load_setting("walk_on_windows", True)
        self.walk_on_contrast = pets.load_setting("walk_on_contrast", True)

        self.floor_surface = surfaces.Surface(
            surfaces.FLOOR,
            self.floor_bottom,
            self.screen_rect.x(),
            self.screen_rect.x() + self.screen_rect.width(),
        )
        self.support = self.floor_surface  # what the pet is standing on
        self.fall_target = self.floor_surface  # where the current fall will land
        self.window_stack = []  # raw window dicts from KWin, bottom -> top
        self.windows = {}  # id -> window dict
        self.win_surfaces = []
        self._capture_token = 0
        self._landing_token = None
        self._landing_strip = (0, 0)
        self._support_token = None
        self._support_req = None

        self.scan_timer = QTimer(self)  # rechecks contrast surfaces, which can vanish under us
        self.scan_timer.timeout.connect(self.request_support_scan)

        self.bridge = KWinBridge()
        self.bridge.windows_changed.connect(self.on_windows_changed)
        self.bridge.capture_ready.connect(self.on_capture_ready)
        self.bridge.start()

        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self.advance_frame)
        self.anim_timer.start(ANIM_TICK_MS)

        self.step_timer = QTimer(self)
        self.step_timer.timeout.connect(self.tick)
        self.step_timer.start(STEP_TICK_MS)

        self.bubble = SpeechBubble()

        self.click_sound = QSoundEffect(self)
        self.click_sound.setVolume(0.7)

        self.mpris = MprisWatcher()
        self.mpris.track_changed.connect(self.say)
        self.mpris.start()

        self.pet_key = pets.load_last_pet()
        self.pos_x = random.randint(self.screen_rect.x(), self.screen_rect.x() + self.screen_rect.width())
        self._apply_pet(self.pet_key)

        self.setup_tray()
        self.show()

    def switch_pet(self, key):
        if key == self.pet_key:
            return
        self.pet_key = key
        pets.save_last_pet(key)
        self._apply_pet(key)

    def _apply_pet(self, key):
        frame_paths = pets.sprite_paths(key)
        self.frames = {state: [QPixmap(p) for p in paths] for state, paths in frame_paths.items()}

        idle_frame = self.frames["idle"][0]
        self.sprite_w, self.sprite_h = idle_frame.width(), idle_frame.height()
        self.setFixedSize(self.sprite_w, self.sprite_h)
        self.label.setFixedSize(self.sprite_w, self.sprite_h)

        self.left_x = self.screen_rect.x()
        self.right_x = self.screen_rect.x() + self.screen_rect.width() - self.sprite_w
        self.pos_x = max(self.left_x, min(self.pos_x, self.right_x))
        if self.state not in (State.FALL, State.DRAGGED):
            self.pos_y = self.support.y - self.sprite_h
        self.move(int(self.pos_x), int(self.pos_y))

        self.click_sound.setSource(QUrl.fromLocalFile(pets.sound_path(key)))

        self.enter_state(State.IDLE)

    def say(self, title, artist, art_url):
        lines = [f'<div align="center" style="margin:0"><b>{html.escape(title)}</b></div>']
        if artist:
            lines.append(
                f'<div align="center" style="margin:0">'
                f'<b style="font-weight:900">♫</b> <b>{html.escape(artist)}</b> '
                f'<b style="font-weight:900">♫</b></div>'
            )
        self.bubble.show_text("".join(lines), self.pos_x + self.sprite_w / 2, self.pos_y, art_url)

    # ---- animation ----
    def current_frames(self):
        return {
            State.WALK: self.frames["walk"],
            State.IDLE: self.frames["idle"],
            State.FALL: self.frames["fall"],
            State.DRAGGED: self.frames["drag"],
        }[self.state]

    def advance_frame(self):
        frames = self.current_frames()
        self.frame_index = (self.frame_index + 1) % len(frames)
        pix = frames[self.frame_index]
        if self.facing_right:
            pix = pix.transformed(FLIP_TRANSFORM)
        self.label.setPixmap(pix)

    # ---- state machine ----
    def enter_state(self, state):
        self.state = state
        self.frame_index = 0
        self.state_timer = 0
        if state == State.IDLE:
            self.state_duration = random.randint(30, 90)  # ticks
        elif state == State.WALK:
            self.state_duration = random.randint(60, 180)
            self.facing_right = random.choice([True, False])
        self._update_scan_timer()

    def contrast_active(self):
        return self.walk_on_contrast and self.bridge.capture_ok

    def active_surfaces(self):
        return self.win_surfaces if self.walk_on_windows else []

    def _next_token(self):
        self._capture_token += 1
        return self._capture_token

    def _update_scan_timer(self):
        standing = self.state in (State.IDLE, State.WALK)
        if standing and self.support.kind == surfaces.CONTRAST and self.contrast_active():
            self.scan_timer.start(SUPPORT_SCAN_WALK_MS if self.state == State.WALK else SUPPORT_SCAN_IDLE_MS)
        else:
            self.scan_timer.stop()

    def start_fall(self, grace=WALK_GRACE):
        feet = self.pos_y + self.sprite_h
        center = self.pos_x + self.sprite_w / 2
        self.fall_target = surfaces.find_landing(
            self.active_surfaces(), center, feet, self.floor_surface, grace
        )
        self.enter_state(State.FALL)
        # scan the strip we're about to fall through: a contrast edge in it
        # beats the geometric target (which the scan strip stops short of,
        # so the target's own top edge can't re-catch us)
        self._landing_token = None
        if self.contrast_active():
            strip_x = int(max(self.left_x, min(self.pos_x, self.right_x)))
            strip_y = int(feet) + 2
            strip_h = self.fall_target.y - strip_y
            if strip_h >= 4:
                self._landing_token = self._next_token()
                self._landing_strip = (strip_x, strip_y)
                self.bridge.request_capture(self._landing_token, strip_x, strip_y, self.sprite_w, strip_h)

    def land(self):
        self.support = self.fall_target
        self.enter_state(State.IDLE)
        if self.support.kind == surfaces.CONTRAST:
            self.request_support_scan()  # establish the real extent right away

    def tick(self):
        self._advance_state()
        self.bubble.reposition(self.pos_x + self.sprite_w / 2, self.pos_y)

    def _advance_state(self):
        self.state_timer += 1

        if self.state == State.DRAGGED:
            return  # position driven by mouse events

        if self.state == State.IDLE:
            if self.state_timer >= self.state_duration:
                self.enter_state(State.WALK)
            return

        if self.state == State.WALK:
            self.pos_x += SPEED if self.facing_right else -SPEED
            hit_wall = False
            if self.pos_x <= self.left_x:
                self.pos_x = self.left_x
                hit_wall = True
            elif self.pos_x >= self.right_x:
                self.pos_x = self.right_x
                hit_wall = True
            self.move(int(self.pos_x), int(self.pos_y))

            center = self.pos_x + self.sprite_w / 2
            if self.support.kind != surfaces.FLOOR and not self.support.contains(center):
                self.start_fall()  # stepped past the end of the surface
            elif hit_wall:
                # turn around at the screen edge instead of climbing it
                self.facing_right = not self.facing_right
                if random.random() < 0.4:
                    self.enter_state(State.IDLE)
            elif self.state_timer >= self.state_duration:
                self.enter_state(State.IDLE)
            return

        if self.state == State.FALL:
            # target above us means a grace catch: snap up onto it
            target_y = self.fall_target.y - self.sprite_h
            self.pos_y = min(self.pos_y + FALL_SPEED, target_y) if self.pos_y < target_y else target_y
            self.move(int(self.pos_x), int(self.pos_y))
            if self.pos_y >= target_y:
                self.land()
            return

    # ---- surfaces ----
    def on_windows_changed(self, wins):
        old_windows = self.windows
        self.window_stack = wins
        self.windows = {w["id"]: w for w in wins}
        self.win_surfaces = surfaces.window_surfaces(
            wins,
            self.screen_rect.x(),
            self.screen_rect.x() + self.screen_rect.width(),
            self.floor_bottom,
            MIN_SURFACE_WIDTH,
        )

        if self.state == State.DRAGGED:
            return

        if self.support.kind == surfaces.WINDOW:
            win = self.windows.get(self.support.window_id)
            if win is None or not self.walk_on_windows:
                self.start_fall()  # footing closed, minimized, or left the desktop
                return
            prev = old_windows.get(self.support.window_id)
            if prev is not None:  # ride along with a moving window
                self.pos_x += win["x"] - prev["x"]
                self.pos_x = max(self.left_x, min(self.pos_x, self.right_x))
            center = self.pos_x + self.sprite_w / 2
            seg = next(
                (
                    s
                    for s in self.win_surfaces
                    if s.window_id == self.support.window_id and s.contains(center)
                ),
                None,
            )
            if seg is None:
                self.start_fall()  # our spot got covered by another window
                return
            self.support = seg
            self.pos_y = seg.y - self.sprite_h
            self.move(int(self.pos_x), int(self.pos_y))
        elif self.state == State.FALL and self.fall_target.kind != surfaces.CONTRAST:
            # the geometry below us changed mid-fall; re-aim
            feet = self.pos_y + self.sprite_h
            center = self.pos_x + self.sprite_w / 2
            self.fall_target = surfaces.find_landing(self.active_surfaces(), center, feet, self.floor_surface)

    def request_support_scan(self):
        if (
            self.support.kind != surfaces.CONTRAST
            or not self.contrast_active()
            or self.state not in (State.IDLE, State.WALK)
        ):
            self.scan_timer.stop()
            return
        if self._support_token is not None:
            return  # previous scan still in flight
        feet_y = int(self.pos_y + self.sprite_h)
        pet_x1, pet_x2 = int(self.pos_x), int(self.pos_x + self.sprite_w)
        strip_x = max(self.screen_rect.x(), pet_x1 - CONTRAST_LOOKAHEAD)
        strip_right = min(self.screen_rect.x() + self.screen_rect.width(), pet_x2 + CONTRAST_LOOKAHEAD)
        strip_y = max(self.screen_rect.y(), feet_y - contrast.ROW_TOLERANCE - 2)
        strip_bottom = min(
            self.screen_rect.y() + self.screen_rect.height(), feet_y + contrast.ROW_TOLERANCE + 2
        )
        self._support_token = self._next_token()
        self._support_req = (strip_x, strip_y, feet_y, pet_x1, pet_x2)
        self.bridge.request_capture(
            self._support_token, strip_x, strip_y, strip_right - strip_x, strip_bottom - strip_y
        )

    def on_capture_ready(self, token, meta):
        edge_map = contrast.edges_from_capture(meta)
        if token == self._landing_token:
            self._landing_token = None
            if edge_map is None or self.state != State.FALL:
                return
            strip_x, strip_y = self._landing_strip
            row_y = contrast.find_landing_row(edge_map, strip_y)
            if row_y is None:
                return
            feet = self.pos_y + self.sprite_h
            if row_y < feet + 2 or row_y >= self.fall_target.y:
                return  # already fell past it, or no better than the current target
            # a contrast edge right on a window's top edge IS that window: snap
            # to the geometric surface so the pet gains riding/occlusion smarts
            snap = next(
                (
                    s
                    for s in self.active_surfaces()
                    if abs(s.y - row_y) <= SURFACE_SNAP and s.contains(strip_x + self.sprite_w / 2)
                ),
                None,
            )
            self.fall_target = snap or surfaces.Surface(
                surfaces.CONTRAST, row_y, strip_x, strip_x + self.sprite_w
            )
        elif token == self._support_token:
            self._support_token = None
            if self.support.kind != surfaces.CONTRAST or self.state not in (State.IDLE, State.WALK):
                return
            if edge_map is None or self._support_req is None:
                return  # capture hiccup; keep standing, retry next tick of the timer
            found = contrast.track_support(edge_map, *self._support_req)
            if found is None:
                self.start_fall()  # the edge under us is gone
                return
            new_feet, x1, x2 = found
            self.support = surfaces.Surface(surfaces.CONTRAST, new_feet, x1, x2)
            self.pos_y = new_feet - self.sprite_h  # follows scrolling content
            self.move(int(self.pos_x), int(self.pos_y))
            if not self.support.contains(self.pos_x + self.sprite_w / 2):
                self.start_fall()

    # ---- mouse interaction ----
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if random.random() < IGNORE_DRAG_PROBABILITY:
                self.bubble.show_image(IGNORE_DRAG_IMAGE, self.pos_x + self.sprite_w / 2, self.pos_y)
                return
            self.enter_state(State.DRAGGED)
            self.drag_offset = event.globalPosition().toPoint() - self.pos()
        elif event.button() == Qt.MouseButton.RightButton:
            self.show_context_menu(event.globalPosition().toPoint())

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.click_sound.play()

    def mouseMoveEvent(self, event):
        if self.state == State.DRAGGED:
            new_pos = event.globalPosition().toPoint() - self.drag_offset
            self.pos_x, self.pos_y = new_pos.x(), new_pos.y()
            self.move(new_pos)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.state == State.DRAGGED:
            self.start_fall(DROP_GRACE)

    def show_context_menu(self, pos):
        menu = QMenu(self)
        self.populate_menu(menu)
        menu.exec(pos)

    def populate_menu(self, menu):
        """Fills (or refills) a QMenu with the pet's actions; shared by the
        right-click menu and the tray icon's context menu."""
        menu.clear()

        switch_menu = menu.addMenu("Switch pet")
        group = QActionGroup(switch_menu)
        group.setExclusive(True)
        for key in pets.available_pets():
            action = QAction(pets.display_name(key), switch_menu, checkable=True)
            action.setChecked(key == self.pet_key)
            action.triggered.connect(lambda _checked, k=key: self.switch_pet(k))
            group.addAction(action)
            switch_menu.addAction(action)

        walk_menu = menu.addMenu("Walk on")
        windows_action = QAction("Window tops", walk_menu, checkable=True)
        windows_action.setChecked(self.walk_on_windows)
        windows_action.setEnabled(self.bridge.windows_ok)
        windows_action.toggled.connect(self.set_walk_on_windows)
        walk_menu.addAction(windows_action)
        edges_action = QAction("Contrast edges", walk_menu, checkable=True)
        edges_action.setChecked(self.walk_on_contrast)
        edges_action.setEnabled(self.bridge.capture_ok)
        if not self.bridge.capture_ok:
            edges_action.setText("Contrast edges (no screenshot access)")
        edges_action.toggled.connect(self.set_walk_on_contrast)
        walk_menu.addAction(edges_action)

        menu.addSeparator()
        visibility_action = QAction("Hide pet" if self.isVisible() else "Show pet", self)
        visibility_action.triggered.connect(self.toggle_visible)
        menu.addAction(visibility_action)

        menu.addSeparator()
        quit_action = QAction("Quit pet", self)
        quit_action.triggered.connect(QApplication.quit)
        menu.addAction(quit_action)

    def toggle_visible(self):
        self.setVisible(not self.isVisible())

    def setup_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = None
            return
        self.tray = QSystemTrayIcon(QIcon(APP_ICON), self)
        self.tray.setToolTip("Desktop Pet")
        self.tray_menu = QMenu()
        self.tray_menu.aboutToShow.connect(lambda: self.populate_menu(self.tray_menu))
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self.on_tray_activated)
        self.tray.show()

    def on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.toggle_visible()

    def set_walk_on_windows(self, enabled):
        self.walk_on_windows = enabled
        pets.save_setting("walk_on_windows", enabled)
        if not enabled and self.support.kind == surfaces.WINDOW:
            self.start_fall()

    def set_walk_on_contrast(self, enabled):
        self.walk_on_contrast = enabled
        pets.save_setting("walk_on_contrast", enabled)
        if not enabled and self.support.kind == surfaces.CONTRAST:
            self.start_fall()
        self._update_scan_timer()


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)
    app.setWindowIcon(QIcon(APP_ICON))
    pet = Pet()
    app.aboutToQuit.connect(pet.bridge.stop)  # unload the KWin script

    # quit gracefully on Ctrl-C / kill, so aboutToQuit still runs; the idle
    # timer hands control to the Python interpreter so signals get processed
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    sig_timer = QTimer()
    sig_timer.timeout.connect(lambda: None)
    sig_timer.start(250)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
