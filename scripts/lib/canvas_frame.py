"""Canvas geometry single source of truth for planners-board (default 1920x1080)."""
from dataclasses import dataclass
import json
from pathlib import Path

FRAME_W_INT = 1920
FRAME_H_INT = 1080


@dataclass(frozen=True)
class Canvas:
    width: int = FRAME_W_INT
    height: int = FRAME_H_INT

    def __post_init__(self):
        for value in (self.width, self.height):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError("Canvas width and height must be positive integers")

    @property
    def viewbox(self):
        return f"0 0 {self.width} {self.height}"

    def as_dict(self):
        return {"width": self.width, "height": self.height}


def frame_from_manifest(manifest):
    value = manifest.get("canvas")
    if value is None:
        return Canvas()
    if not isinstance(value, dict) or set(value) != {"width", "height"}:
        raise ValueError("canvas must contain width and height")
    return Canvas(**value)


def project_frame(root):
    path = Path(root) / "_internal" / "manifest.json" if root else None
    return frame_from_manifest(json.loads(path.read_text(encoding="utf-8"))) if path and path.is_file() else Canvas()
