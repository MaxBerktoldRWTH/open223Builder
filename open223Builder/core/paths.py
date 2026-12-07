"""Locations of the bundled data files (no Qt)."""
import os

PACKAGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # .../open223Builder
REPO_ROOT = os.path.dirname(PACKAGE_DIR)
DATA_DIR = os.path.join(PACKAGE_DIR, "data")        # 223p.ttl, Brick.ttl, qudt/, shapes/, *.json
ICONS_DIR = os.path.join(DATA_DIR, "icons")         # app_icon.svg / .png / .ico


def data_path(*parts: str) -> str:
    """Absolute path of a bundled data file, e.g. ``data_path("qudt")``."""
    return os.path.join(DATA_DIR, *parts)
