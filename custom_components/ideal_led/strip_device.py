"""Strips (TYPE2): effects in chosen colours, and several strips running as one.

From the app's code (smartlights BleProtocol.sendCNTSort, "multi screen mode"):
0E 'CT' mode count index num_hi num_lo, then the LED counts of strips 1-4 (16
bit, big-endian).  mode 0 joins the strips in the order of index, 1 parts them.
The controllers keep it, and adverts carry the index ([5] in the data).
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence

from homeassistant.components.light import ColorMode

LOGGER = logging.getLogger(__name__)

MAX_COLOURS = 7  # as many as the app sends
MAX_CHAIN = 4

Rgb = tuple[int, int, int]


def chain_packet(joined: bool, index: int, counts: Sequence[int]) -> bytearray:
    """Strip `index` (from 0) of a chain with these LED counts."""
    packet = bytearray(b"\x0eCT") + bytes((0 if joined else 1, len(counts), index))
    for count in (counts[index], *counts, *(0,) * (MAX_CHAIN - len(counts))):
        packet += count.to_bytes(2, "big")
    return packet


class StripMixin:
    """Mixed into IDEALLEDInstance."""

    def _init_strip(self) -> None:
        # The colours of the multicolour effects; None for the app's rainbow
        self.effect_colours: tuple[Rgb, ...] | None = None
        # Running as part of a longer strip; None: not known (the strip keeps it
        # over a restart of Home Assistant)
        self._joined: bool | None = None

    @property
    def supports_strip(self) -> bool:
        return self._command_type == "TYPE2"


    async def strip_part(self) -> None:
        """Make the strip count its LEDs from its own first one again, as a picture needs."""
        count = (self._advert or {}).get("led_count")
        if self._joined is False or not count:
            return
        await self._write(chain_packet(False, 0, (count,)))
        await asyncio.sleep(0.1)
        self._joined = False


async def play_together(
    strips: Sequence, effect: str, colours: tuple[Rgb, ...] | None, speed: int | None, brightness: int | None
) -> None:
    """Show one effect on all strips, in order as one long strip when there are several.

    All are connected first, so they start as close together as Bluetooth allows.
    """
    ordered = sorted(strips, key=lambda strip: strip.mac)  # one order for everyone: no deadlock
    for strip in ordered:
        await strip.command_lock.acquire()
    try:
        await asyncio.gather(*(strip._ensure_connected() for strip in strips))
        for strip in strips:
            if not strip.is_on or strip.state_source != "command":
                await strip.turn_on()
        if len(strips) > 1:
            counts = [strip.paint_led_count or 100 for strip in strips]
            await asyncio.gather(*(
                strip._write(chain_packet(True, index, counts)) for index, strip in enumerate(strips)
            ))
            await asyncio.sleep(0.1)
            for strip in strips:
                strip._joined = True
        else:
            await strips[0].strip_part()
        for strip in strips:
            strip.effect_colours = colours
            if speed is not None:
                strip._effect_speed = speed
            strip._color_mode = ColorMode.BRIGHTNESS
        await asyncio.gather(*(strip.set_effect(effect, brightness) for strip in strips))
    finally:
        for strip in ordered:
            strip.command_lock.release()
