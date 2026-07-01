#!/usr/bin/env python3
"""A tiny desktop pet that walks back and forth along the bottom of your screen.

Runs as a small, frameless, always-on-top, transparent window sized to the
sprite itself (not a fullscreen overlay), so it never intercepts clicks
outside its own bounding box. Click-and-drag to pick it up; right-click to
quit.

Must run under XWayland (QT_QPA_PLATFORM=xcb) on Wayland sessions, since
Wayland forbids clients from positioning their own top-level windows -- see
run.sh.
"""

import html
import os
import random
import sys
from enum import Enum, auto

from PySide6.QtCore import QPoint, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QActionGroup, QPixmap, QTransform
from PySide6.QtMultimedia import QSoundEffect
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QWidget

import pets
from mpris_watcher import MprisWatcher

SPEED = 2  # px per tick while walking
FALL_SPEED = 10  # px per tick while falling
ANIM_TICK_MS = 150
STEP_TICK_MS = 33
GROUND_MARGIN = 0  # px above the bottom of the available screen area
FLIP_TRANSFORM = QTransform().scale(-1, 1)
BUBBLE_DURATION_MS = 6000
BUBBLE_MAX_WIDTH = 240
ART_SIZE = 48
REACTION_IMAGE_SIZE = 130
IGNORE_DRAG_PROBABILITY = 0.25
IGNORE_DRAG_IMAGE = os.path.join(os.path.dirname(__file__), "assets", "dog_ignoring.png")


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

        self.floor_y = self.floor_bottom - self.sprite_h
        self.left_x = self.screen_rect.x()
        self.right_x = self.screen_rect.x() + self.screen_rect.width() - self.sprite_w
        self.pos_x = max(self.left_x, min(self.pos_x, self.right_x))
        self.pos_y = self.floor_y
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

            if hit_wall:
                # turn around at the screen edge instead of climbing it
                self.facing_right = not self.facing_right
                if random.random() < 0.4:
                    self.enter_state(State.IDLE)
            elif self.state_timer >= self.state_duration:
                self.enter_state(State.IDLE)
            return

        if self.state == State.FALL:
            self.pos_y += FALL_SPEED
            if self.pos_y >= self.floor_y:
                self.pos_y = self.floor_y
                self.enter_state(State.IDLE)
            self.move(int(self.pos_x), int(self.pos_y))
            return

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
            self.enter_state(State.FALL)

    def show_context_menu(self, pos):
        menu = QMenu(self)

        switch_menu = menu.addMenu("Switch pet")
        group = QActionGroup(switch_menu)
        group.setExclusive(True)
        for key in pets.available_pets():
            action = QAction(pets.display_name(key), switch_menu, checkable=True)
            action.setChecked(key == self.pet_key)
            action.triggered.connect(lambda _checked, k=key: self.switch_pet(k))
            group.addAction(action)
            switch_menu.addAction(action)

        menu.addSeparator()
        quit_action = QAction("Quit pet", self)
        quit_action.triggered.connect(QApplication.quit)
        menu.addAction(quit_action)
        menu.exec(pos)


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)
    pet = Pet()  # noqa: F841 -- kept alive for the run, app.exec() blocks until quit
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
