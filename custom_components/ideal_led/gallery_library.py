"""The effects behind the gallery card: thumbnails and own effects, in <config>/ideal_led_gallery.

- builtin/<id>.webp: what a built-in animation looks like.  Not part of this
  repository (the pictures are the app maker's); without them the card shows ids.
- own/<key>.json: an own effect, {name, step, night, frames (base64)}.

Everything here blocks: call it in the executor.
"""
from __future__ import annotations

import base64
import json
import logging
import uuid
from pathlib import Path

from . import gallery, gallery_effects, gallery_patterns
from .gallery import OwnEffect

_LOGGER = logging.getLogger(__name__)

MAX_OWN = 60
MAX_NAME = 40


def _data_url(webp: bytes) -> str:
    return "data:image/webp;base64," + base64.b64encode(webp).decode()


class GalleryLibrary:
    """Own effects by key, and thumbnails by item."""

    def __init__(self, folder: Path) -> None:
        self._own_folder = folder / "own"
        self._builtin_folder = folder / "builtin"
        self.own = gallery_patterns.OwnEffects()
        self.thumbnails: dict[str, str] = {}

    def load(self) -> None:
        for key, effect in gallery_effects.generated_effects().items():
            self._add(key, effect)
        for anim_id in gallery.BUILTIN_IDS:
            file = self._builtin_folder / f"{anim_id}.webp"
            if file.is_file():
                self.thumbnails[str(anim_id)] = _data_url(file.read_bytes())
        for file in sorted(self._own_folder.glob("*.json")):
            try:
                self._add(file.stem, self._read(file))
            except (OSError, ValueError, KeyError, TypeError) as err:
                _LOGGER.warning("Skipping the damaged own effect %s: %s", file, err)

    def _add(self, key: str, effect: OwnEffect) -> None:
        self.thumbnails[gallery.OWN_PREFIX + key] = _data_url(gallery_effects.thumbnail(effect))
        # A new dict: the lights read it while this runs in the executor
        self.own = gallery_patterns.OwnEffects({**self.own, key: effect})

    @staticmethod
    def _read(file: Path) -> OwnEffect:
        data = json.loads(file.read_text(encoding="utf-8"))
        raw = base64.b64decode(data["frames"], validate=True)
        size = gallery.FRAME_BYTES
        frames = tuple(raw[at:at + size] for at in range(0, len(raw), size))
        if not 1 <= len(frames) <= gallery.MAX_FRAMES or len(raw) % size:
            raise ValueError("wrong frame data")
        return OwnEffect(
            str(data["name"]), frames, max(1, min(10, int(data["step"]))), bool(data.get("night")),
            removable=True, kinds=tuple(data.get("kinds") or (gallery.CURTAIN, gallery.TREE)),
        )

    def add_gif(self, name: str, gif: bytes) -> str:
        """Convert and store a GIF.  Returns its key; ValueError when it can't be used."""
        name = name.strip()[:MAX_NAME]
        if not name:
            raise ValueError("The effect needs a name")
        if sum(effect.removable for effect in self.own.values()) >= MAX_OWN:
            raise ValueError(f"Too many own effects: {MAX_OWN} at most")
        effect = gallery_effects.effect_from_gif(gif, name)
        key = f"gif_{uuid.uuid4().hex[:8]}"
        self._own_folder.mkdir(parents=True, exist_ok=True)
        (self._own_folder / f"{key}.json").write_text(json.dumps({
            "name": effect.name, "step": effect.step, "night": effect.night,
            "frames": base64.b64encode(b"".join(effect.frames)).decode(),
        }, ensure_ascii=False), encoding="utf-8")
        self._add(key, effect)
        return key

    def patterns(self, palette: str) -> list[dict[str, str]]:
        """Every pattern in a palette, with its thumbnail."""
        out = []
        for pattern in gallery_patterns.PATTERNS:
            item = f"{gallery.OWN_PREFIX}{pattern}.{palette}"
            effect = gallery_patterns.make(f"{pattern}.{palette}")
            if item not in self.thumbnails:
                self.thumbnails[item] = _data_url(gallery_effects.thumbnail(effect))
            out.append({"item": item, "name": gallery_patterns.PATTERNS[pattern][0], "thumbnail": self.thumbnails[item]})
        return out

    def delete(self, key: str) -> None:
        """ValueError unless key is a stored effect."""
        effect = self.own.get(key)
        if effect is None or not effect.removable:
            raise ValueError("This effect can not be deleted")
        (self._own_folder / f"{key}.json").unlink(missing_ok=True)
        self.own = gallery_patterns.OwnEffects(
            {other: value for other, value in self.own.items() if other != key}
        )
        self.thumbnails.pop(gallery.OWN_PREFIX + key, None)
