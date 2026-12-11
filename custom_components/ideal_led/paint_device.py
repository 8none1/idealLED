"""Pixel painting for IDEALLEDInstance (a mixin; see paint.py for the protocols).

The picture lives here: LED number -> colour, plus the motion.  paint_leds
sends changes to the light under command_lock, which the light entity, the
second colour light and the speed slider also take, so a picture is never
interleaved with a colour or effect command.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from typing import Any

from homeassistant.components.light import ColorMode

from . import paint
from .paint import Colour, Motion, PaintProtocol

LOGGER = logging.getLogger(__name__)

# Without DOODOK (a light that does not ack drawing), leave this long between
# LEDs: the app throttles drawing to one LED per 60 ms.
TYPE2_UNACKED_GAP = 0.06
# How long to wait for each DOODOK before falling back to the fixed gap
TYPE2_PIXEL_ACK_TIMEOUT = 0.5
# Pauses after a TYPE1 upload, as the app leaves them before MODE, SPEED, LIGHT
TYPE1_AFTER_UPLOAD_GAP = 0.05


def _ack_named(name: bytes):
    """Match an ack by its name after the length byte, ignoring the length.

    The app checks only the name for the upload acks (DATSOK, REOK, DATCPOK),
    so the length byte is not relied on either.
    """
    return lambda data: data[1:1 + len(name)] == name


class PaintMixin:
    """Paint state and commands.  Mixed into IDEALLEDInstance."""

    def _init_paint(self, led_count_override: int = 0) -> None:
        self._paint_pixels: dict[int, Colour] = {}
        self._paint_motion = Motion()
        self._paint_listeners: list[Callable[[], None]] = []
        # True when the light may be showing something other than the
        # picture: at start-up, after any colour or effect, after a failed send.
        self._paint_stale = True
        self._upload_error = False
        # LEDs changed but not sent yet, and whether every LED has to go
        self._paint_dirty: set[int] = set()
        self._paint_dirty_full = False
        # Counts paint_leds calls, so queued ones can be merged
        self._paint_generation = 0
        self._paint_led_count_override = max(0, int(led_count_override or 0))
        self.command_lock = asyncio.Lock()

    # -- what the card and the services ask ---------------------------------

    @property
    def supports_paint(self) -> bool:
        return self._command_type in ("TYPE1", "TYPE2", "TYPE2_LEGACY")

    @property
    def paint_protocol(self) -> PaintProtocol:
        return paint.TYPE1_FRAME if self._command_type == "TYPE1" else paint.TYPE2_DOOD

    @property
    def _paint_type1_grid(self) -> tuple[int, int]:
        device_type = (self._advert or {}).get("device_type")
        return paint.TYPE1_GRIDS.get(device_type, paint.TYPE1_DEFAULT_GRID)

    @property
    def paint_grid(self) -> dict[str, Any] | None:
        """The fixed matrix of a TYPE1 light, for the card; None for strips."""
        if self._command_type != "TYPE1":
            return None
        columns, rows = self._paint_type1_grid
        device_type = (self._advert or {}).get("device_type")
        return {
            "columns": columns,
            "rows": rows,
            "column_major": True,
            "mirror": device_type in paint.TYPE1_MIRRORED_TYPES,
        }

    @property
    def paint_led_count(self) -> int | None:
        """How many LEDs the picture has.

        TYPE1: the grid of the advert type.  TYPE2: the option, else the
        advert's LED count, else 100 as the app assumes.
        """
        if not self.supports_paint:
            return None
        if self._command_type == "TYPE1":
            columns, rows = self._paint_type1_grid
            return columns * rows
        if self._paint_led_count_override:
            return min(self._paint_led_count_override, paint.TYPE2_MAX_LEDS)
        advert_count = (self._advert or {}).get("led_count")
        if advert_count:
            return min(advert_count, paint.TYPE2_MAX_LEDS)
        return paint.TYPE2_DEFAULT_LED_COUNT

    async def async_ensure_paint_led_count(self) -> int | None:
        """The LED count never needs a query here (advert, grid or option)."""
        return self.paint_led_count

    @property
    def paint_pixels(self) -> dict[int, Colour]:
        return dict(self._paint_pixels)

    @property
    def paint_motion(self) -> Motion:
        return self._paint_motion

    @property
    def paint_motion_names(self) -> list[str]:
        return self.paint_protocol.motion_names

    @property
    def paint_directional_motions(self) -> frozenset[str]:
        return self.paint_protocol.directional

    @property
    def paint_uses_density(self) -> bool:
        return self.paint_protocol.uses_density

    @property
    def picture_showing(self) -> bool:
        return self._effect == paint.PAINT_EFFECT

    def updated_paint_motion(self, settings: Mapping[str, Any]) -> Motion:
        """The current motion with settings merged.  ValueError for a bad one."""
        return self._paint_motion.updated(settings, self.paint_protocol)

    def restore_paint(self, pixels: Mapping[int, Colour], motion: Motion) -> None:
        """Load the stored picture at start-up.  Sends nothing."""
        # Not cut to the LED count: at start-up the advert (and so the grid
        # or count) may not be known yet.  Sends only use LEDs that exist.
        self._paint_pixels = dict(pixels)
        if motion.name not in self.paint_protocol.motions:
            motion = paint.Motion(speed=motion.speed)
        self._paint_motion = motion

    def add_paint_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._paint_listeners.append(listener)

        def remove() -> None:
            if listener in self._paint_listeners:
                self._paint_listeners.remove(listener)

        return remove

    def _paint_changed(self) -> None:
        for listener in list(self._paint_listeners):
            try:
                listener()
            except Exception:  # noqa: BLE001 - one listener must not stop the others
                LOGGER.exception("%s: error in a paint listener", self.name)

    def _paint_mark_stale(self) -> None:
        """Something other than the picture was sent to the light."""
        self._paint_stale = True

    # -- sending -----------------------------------------------------------

    async def paint_leds(
        self,
        changes: Mapping[int, Colour | None],
        *,
        full: bool = False,
        replace: bool = False,
        motion: Motion | None = None,
    ) -> bool:
        """Apply changes to the picture and show it.  Returns False if a send failed.

        The picture is updated at once, so the card and storage follow it even
        when the light is out of reach; the next send is then a full one.
        Calls that queue up behind a slow send (a long drag on the card) are
        merged: only the last one waiting sends, with everything changed since.
        """
        self._paint_update_state(changes, full=full, replace=replace, motion=motion)
        self._paint_generation += 1
        generation = self._paint_generation
        async with self.command_lock:
            if generation != self._paint_generation:
                # A later call is waiting and will send these changes too
                return True
            dirty, self._paint_dirty = self._paint_dirty, set()
            dirty_full, self._paint_dirty_full = self._paint_dirty_full, False
            try:
                await self._paint_send(
                    {led: self._paint_pixels.get(led) for led in dirty}, full=dirty_full
                )
            except Exception as err:  # noqa: BLE001 - reported to the caller
                LOGGER.warning("%s: could not send the picture: %s", self.name, err)
                self._paint_stale = True
                return False
            return True

    def _paint_update_state(
        self,
        changes: Mapping[int, Colour | None],
        *,
        full: bool = False,
        replace: bool = False,
        motion: Motion | None = None,
    ) -> None:
        """Change the stored picture and note what has to be sent."""
        count = self.paint_led_count or 0
        changes = {led: colour for led, colour in changes.items() if 1 <= led <= count}
        if replace:
            changes = {
                **{led: None for led in self._paint_pixels if led not in changes},
                **changes,
            }
        new_pixels, effective = paint.apply_changes(self._paint_pixels, changes)
        if motion is not None and motion != self._paint_motion:
            # The motion is part of every LED's command (TYPE2) or the upload
            full = True
            self._paint_motion = motion
        self._paint_pixels = new_pixels
        self._paint_dirty.update(effective)
        self._paint_dirty_full = self._paint_dirty_full or full
        self._paint_changed()

    async def _paint_send(self, effective: Mapping[int, Colour | None], *, full: bool) -> None:
        """Bring the light to the stored picture.  Caller holds command_lock."""
        if not self._is_on:
            await self.turn_on()
        if self._command_type == "TYPE1":
            await self._paint_send_type1()
        else:
            await self._paint_send_type2(effective, full=full)
        self._paint_stale = False
        self._effect = paint.PAINT_EFFECT
        self._color_mode = ColorMode.BRIGHTNESS
        self._notify_update()

    async def _paint_send_type2(self, effective: Mapping[int, Colour | None], *, full: bool) -> None:
        """DEN 00 (only when the light shows something else), DOOD per LED, DSTOP 01.

        Tested on ISP-ABE09B: DEN 00 blanks the light; DOOD is acked DOODOK
        (30 LEDs in 0.9 s); DSTOP 01 keeps the drawing, also across off and on.
        After a plain colour the light still holds its old drawing and shows
        the colour through LEDs never painted, so after DEN every LED is sent,
        black for off.
        """
        count = self.paint_led_count or 0
        blank = self._paint_stale
        leds = paint.type2_leds_to_send(
            self._paint_pixels, effective, count, full=full or blank
        )
        if not leds and not blank:
            return
        scale = (self._brightness if self._brightness is not None else 255) / 255
        if blank:
            await self._write(paint.type2_enter_packet())
        acked = True
        for led in leds:
            packet = paint.type2_pixel_packet(
                led, self._paint_pixels.get(led), self._paint_motion, scale, self._gamma
            )
            if acked:
                waiter = self._expect_ack("DOODOK", b"DOODOK")
                await self._write(packet)
                if not await self._wait_ack_for(waiter, TYPE2_PIXEL_ACK_TIMEOUT):
                    LOGGER.debug(
                        "%s: no DOODOK, painting the rest %s ms apart", self.name,
                        int(TYPE2_UNACKED_GAP * 1000),
                    )
                    acked = False
            else:
                await self._write(packet)
                await asyncio.sleep(TYPE2_UNACKED_GAP)
        await self._write(paint.type2_exit_packet(keep=True))
        LOGGER.debug(
            "%s: painted %s LED(s)%s", self.name, len(leds), " after DEN" if blank else ""
        )

    async def _paint_send_type1(self) -> None:
        """DATS, the frames on ...960a, DATCP, then MODE, SPEED and LIGHT (issue #48).

        A TYPE1 light takes the whole picture at once, so every change sends
        it all (1200 bytes for 20 x 20, under a second).
        """
        columns, rows = self._paint_type1_grid
        data = paint.type1_frame_data(self._paint_pixels, columns, rows, 1.0, self._gamma)
        frames = paint.upload_frames(data, getattr(self._client, "mtu_size", None))
        start = self._expect_ack("DATSOK", _ack_named(b"DATSOK"))
        await self._write(paint.type1_upload_start_packet(len(data)))
        if not await self._wait_ack(start):
            raise RuntimeError("the light did not answer DATS (DATSOK)")
        for index, frame in enumerate(frames):
            ack = self._expect_ack(f"REOK {index}", self._upload_ack_or_error(b"REOK"))
            await self._write_colour_data(frame)
            if not await self._wait_ack(ack):
                raise RuntimeError(f"no REOK after picture frame {index + 1}/{len(frames)}")
            if self._upload_error:
                raise RuntimeError("the light replied ERROR to the picture upload")
        done = self._expect_ack("DATCPOK", self._upload_ack_or_error(b"DATCPOK"))
        await self._write(paint.type1_upload_end_packet())
        if not await self._wait_ack(done) or self._upload_error:
            raise RuntimeError("the light did not finish the picture upload (DATCPOK)")
        await asyncio.sleep(TYPE1_AFTER_UPLOAD_GAP)
        await self._write(paint.type1_mode_packet(self._paint_motion))
        await asyncio.sleep(TYPE1_AFTER_UPLOAD_GAP)
        await self._write(self._speed_packet_type1(self._paint_motion.speed))
        await asyncio.sleep(TYPE1_AFTER_UPLOAD_GAP)
        await self._write_light_type1(self._brightness if self._brightness is not None else 255)

    def _upload_ack_or_error(self, name: bytes):
        """Match the ack `name` or ERROR (which ends an upload, as in the app)."""
        self._upload_error = False
        matches_name = _ack_named(name)

        def test(data) -> bool:
            if data[1:6] == b"ERROR":
                self._upload_error = True
                return True
            return matches_name(data)

        return test

    async def _wait_ack_for(self, waiter: tuple, timeout: float) -> bool:
        """_wait_ack with its own timeout."""
        _label, _test, event = waiter
        try:
            await asyncio.wait_for(event.wait(), timeout)
            return True
        except asyncio.TimeoutError:
            return False
        finally:
            if waiter in self._ack_waiters:
                self._ack_waiters.remove(waiter)

    async def show_picture(self) -> None:
        """Show the stored picture again (the "Picture" effect).  Caller holds command_lock."""
        try:
            await self._paint_send({}, full=True)
        except Exception:
            # Part of the picture may be missing: send it all next time
            self._paint_stale = True
            raise
        self._paint_dirty.clear()
        self._paint_dirty_full = False

    def paint_layout_changed(self, before: tuple) -> None:
        """Tell the card when the LED count or grid changed (a late advert or firmware read)."""
        if before != (self.paint_led_count, self.paint_grid):
            self._paint_changed()

    @property
    def paint_layout(self) -> tuple:
        return (self.paint_led_count, self.paint_grid)
