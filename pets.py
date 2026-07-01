"""Registry of switchable pets: sprite frames, sound, and the last-picked pet.

Each pet lives in pets/<key>/ as sprites/<state>_<n>.png (states: idle, walk,
fall, drag) plus a sound.wav. Frame counts are discovered by globbing, so
adding a new pet is just dropping a new pets/<key>/ folder in -- no code
change needed here.
"""

import glob
import json
import os
import re

PETS_DIR = os.path.join(os.path.dirname(__file__), "pets")
STATES = ("idle", "walk", "fall", "drag")

DISPLAY_NAMES = {
    "cat": "Cat",
    "bunny": "Bunny",
    "duck": "Duck",
    "penguin": "Penguin",
    "polarbear": "Polar Bear",
    "teddy": "Teddy Bear",
}

CONFIG_DIR = os.path.expanduser("~/.config/desktop-pet")
CONFIG_PATH = os.path.join(CONFIG_DIR, "state.json")
DEFAULT_PET = "cat"


def _frame_index(path):
    match = re.search(r"_(\d+)\.png$", path)
    return int(match.group(1)) if match else 0


def available_pets():
    """Pet keys with a sprites/ dir, in DISPLAY_NAMES order (unlisted ones appended)."""
    found = {
        entry for entry in os.listdir(PETS_DIR) if os.path.isdir(os.path.join(PETS_DIR, entry, "sprites"))
    }
    ordered = [key for key in DISPLAY_NAMES if key in found]
    ordered += sorted(found - set(ordered))
    return ordered


def display_name(key):
    return DISPLAY_NAMES.get(key, key.title())


def sprite_paths(key):
    """{state: [sorted frame paths]} for the given pet."""
    sprite_dir = os.path.join(PETS_DIR, key, "sprites")
    frames = {}
    for state in STATES:
        paths = glob.glob(os.path.join(sprite_dir, f"{state}_*.png"))
        frames[state] = sorted(paths, key=_frame_index)
    return frames


def sound_path(key):
    return os.path.join(PETS_DIR, key, "sound.wav")


def load_last_pet():
    try:
        with open(CONFIG_PATH) as f:
            key = json.load(f).get("pet", DEFAULT_PET)
    except (OSError, ValueError):
        return DEFAULT_PET
    return key if key in available_pets() else DEFAULT_PET


def save_last_pet(key):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        json.dump({"pet": key}, f)
