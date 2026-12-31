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
        # TYPE2: each lit LED's own motion when not still (the app's per-LED mode)
        self._paint_led_motions: dict[int, str] = {}
        # Set when a TYPE2 light fails the bulk upload twice in a row: paint
        # LED by LED from then on (until the entry is reloaded)
        self._paint_bulk_unsupported = False
        self._paint_bulk_failures = 0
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
        # Each advert format numbers its device types its own way, so the MT
        # ones are looked up in their own table (issue #86)
        device_type = (self._advert or {}).get("device_type")
        if self.uses_mt_commands:
            return paint.TYPE1_MT_GRIDS.get(device_type, paint.TYPE1_DEFAULT_GRID)
        return paint.TYPE1_GRIDS.get(device_type, paint.TYPE1_DEFAULT_GRID)

    @property
    def paint_grid(self) -> dict[str, Any] | None:
        """The fixed matrix of a TYPE1 light, for the card; None for strips."""
        if self._command_type != "TYPE1":
            return None
        columns, rows = self._paint_type1_grid
        advert = self._advert or {}
        # TYPE1_MIRRORED_TYPES is the usual format's numbering: an MT light
        # with the same byte is a different light (issue #86)
        mirrored = (
            advert.get("format") in (None, "TR")
            and advert.get("device_type") in paint.TYPE1_MIRRORED_TYPES
        )
        return {
            "columns": columns,
            "rows": rows,
            "column_major": True,
            "mirror": mirrored,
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
    def per_led_motion(self) -> bool:
        """TYPE2 lights take a motion per LED; TYPE1 one MODE for the picture."""
        return self.supports_paint and self._command_type != "TYPE1"

    @property
    def paint_led_motions(self) -> dict[int, str]:
        """Each LED's own motion; empty on lights with one motion for the picture."""
        return dict(self._paint_led_motions) if self.per_led_motion else {}

    def check_led_motions(self, led_motions: Mapping[int, str]) -> None:
        """ValueError unless every name is a per-LED motion of this light."""
        if led_motions and not self.per_led_motion:
            raise ValueError("this light has one motion for the whole picture, not one per LED")
        for led, name in led_motions.items():
            if name not in self.paint_protocol.motions:
                raise ValueError(f"unknown motion {name!r} for LED {led}")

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

    def restore_paint(
        self, pixels: Mapping[int, Colour], motion: Motion,
        led_motions: Mapping[int, str] | None = None,
    ) -> None:
        """Load the stored picture at start-up.  Sends nothing."""
        # Not cut to the LED count: at start-up the advert (and so the grid
        # or count) may not be known yet.  Sends only use LEDs that exist.
        self._paint_pixels = dict(pixels)
        self._paint_led_motions = {
            led: name for led, name in (led_motions or {}).items()
            if led in self._paint_pixels and name in paint.TYPE2_MOTIONS and name != "still"
        }
        if (
            self.per_led_motion and not self._paint_led_motions
            and motion.name in paint.TYPE2_MOTIONS and motion.name != "still"
        ):
            # Stored before motions were per LED: the picture's motion was every LED's
            self._paint_led_motions = {led: motion.name for led in self._paint_pixels}
        if self.per_led_motion:
            motion = paint.Motion(speed=motion.speed)
        if motion.name not in self.paint_protocol.motions:
            motion = paint.Motion(speed=motion.speed)
        self._paint_motion = motion

    def set_paint_motion_only(self, motion: Motion) -> bool:
        """Keep a motion without sending anything.  True when it changed.

        For a light with nothing painted: uploading the picture to carry the
        motion would upload an empty one and blank the light (and turn it on
        to do it).  The motion goes out with the next picture instead.
        """
        if self.per_led_motion:
            # Their names live per LED; only the speed is the picture's
            motion = paint.Motion(speed=motion.speed)
        if motion == self._paint_motion:
            return False
        self._paint_motion = motion
        # The motion is part of the whole upload, so the next send is a full one
        self._paint_dirty_full = True
        self._paint_changed()
        return True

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
        led_motions: Mapping[int, str] | None = None,
        all_motion: str | None = None,
    ) -> bool:
        """Apply changes to the picture and show it.  Returns False if a send failed.

        led_motions sets the motion of single LEDs (TYPE2; check them with
        check_led_motions first).  A lit LED not in it keeps its motion.
        all_motion gives every lit LED that motion (TYPE2, the whole-picture
        motion of set_paint_motion).

        The picture is updated at once, so the card and storage follow it even
        when the light is out of reach; the next send is then a full one.
        Calls that queue up behind a slow send (a long drag on the card) are
        merged: only the last one waiting sends, with everything changed since.
        """
        # The grid and the LED count come from the command set, so make sure
        # the advert has been read before the picture is laid out (issue #69)
        self.refresh_command_type()
        self.gallery_stop()
        self._paint_update_state(
            changes, full=full, replace=replace, motion=motion, led_motions=led_motions,
            all_motion=all_motion,
        )
        # An MT- tree showing a preset picture moves it with MODE on its own,
        # and that is the same motion (issue #86).  Changing only the motion
        # therefore sends MODE alone: re-uploading the picture here would pull
        # the painted one onto a light the user had just put a preset on.  The
        # picture stays dirty, so the next real paint still sends it all.
        if motion is not None and not changes and self.showing_mt_image:
            async with self.command_lock:
                await self._write(paint.type1_mode_packet(self._paint_motion))
            return True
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
        led_motions: Mapping[int, str] | None = None,
        all_motion: str | None = None,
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
        dirty = set(effective)
        if motion is not None and self.per_led_motion:
            # Per-LED lights keep only the speed here; names live per LED
            motion = paint.Motion(speed=motion.speed)
        if motion is not None and motion != self._paint_motion:
            # The speed is part of every LED's command (TYPE2) or the upload
            full = True
            self._paint_motion = motion
        if all_motion is not None and self.per_led_motion:
            # A motion for the whole picture: every lit LED takes it
            self._paint_led_motions = (
                {led: all_motion for led in new_pixels} if all_motion != "still" else {}
            )
            full = True
        # LEDs turned off lose their motion
        for led in list(self._paint_led_motions):
            if led not in new_pixels:
                del self._paint_led_motions[led]
        if self.per_led_motion:
            for led, name in (led_motions or {}).items():
                if led not in new_pixels:
                    continue
                if self._paint_led_motions.get(led, "still") != name:
                    dirty.add(led)
                if name == "still":
                    self._paint_led_motions.pop(led, None)
                else:
                    self._paint_led_motions[led] = name
        self._paint_pixels = new_pixels
        self._paint_dirty.update(dirty)
        self._paint_dirty_full = self._paint_dirty_full or full
        self._paint_changed()

    async def _paint_send(self, effective: Mapping[int, Colour | None], *, full: bool) -> None:
        """Bring the light to the stored picture.  Caller holds command_lock."""
        if not self._is_on or self.state_source != "command":
            # Restored or worked out: the light may be off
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
        """Send a TYPE2 picture: one bulk upload, or DOOD per LED, whichever is fewer messages.

        Tested on ISP-ABE09B:
        - Bulk (DOOT, frames of whole runs on ...960a, DOOTCP, DTARTCY 01)
          shows the whole picture at once, each run with its own motion,
          through an MTU of 23 when each frame holds whole runs.
        - DEN 00 blanks the light; DOOD is acked DOODOK; DSTOP 01 keeps the
          drawing, also across off and on, and DOODs after a bulk upload
          change just their LEDs.
        - After a plain colour the light still holds its old drawing and
          shows the colour through LEDs never painted, so a repaint sends
          every LED (black for off), after DEN when not by bulk.
        """
        await self.strip_part()
        count = self.paint_led_count or 0
        blank = self._paint_stale
        leds = paint.type2_leds_to_send(
            self._paint_pixels, effective, count, full=full or blank
        )
        if not leds and not blank:
            return
        scale = (self._brightness if self._brightness is not None else 255) / 255
        if not self._paint_bulk_unsupported:
            runs = paint.type2_bulk_runs(
                self._paint_pixels, self._paint_led_motions, count, self._paint_motion,
                scale, self._gamma,
            )
            frames = paint.type2_bulk_frames(runs, getattr(self._client, "mtu_size", None))
            # DOOT, the frames, DOOTCP, DTARTCY against DEN?, the DOODs, DSTOP
            if len(frames) + 3 < len(leds) + (1 if blank else 0) + 1:
                if await self._paint_send_type2_bulk(frames):
                    LOGGER.debug(
                        "%s: painted %s LEDs in one upload (%s runs, %s frames)",
                        self.name, count, len(runs), len(frames),
                    )
                    return
        if blank:
            await self._write(paint.type2_enter_packet())
        acked = True
        for led in leds:
            packet = paint.type2_pixel_packet(
                led, self._paint_pixels.get(led), self._paint_motion, scale, self._gamma,
                led_motion=self._paint_led_motions.get(led),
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

    async def _paint_send_type2_bulk(self, frames: list[bytearray]) -> bool:
        """The bulk upload.  False (nothing shown) when the light doesn't take it.

        No DOOTOK: False, and the caller paints LED by LED.  Errors after
        DOOTOK raise, as a failed send.  Two failures in a row and the light
        is painted LED by LED from then on (_paint_bulk_failed).
        """
        start = self._expect_ack("DOOTOK", _ack_named(b"DOOTOK"))
        await self._write(paint.type2_bulk_start_packet(len(frames)))
        if not await self._wait_ack(start):
            self._paint_bulk_failed("no reply to DOOT")
            return False
        try:
            await self._paint_send_type2_bulk_frames(frames)
        except Exception as err:
            self._paint_bulk_failed(str(err))
            raise
        self._paint_bulk_failures = 0
        return True

    def _paint_bulk_failed(self, why: str) -> None:
        """Count a failed bulk upload; after two in a row, paint LED by LED."""
        self._paint_bulk_failures += 1
        if self._paint_bulk_failures >= 2 and not self._paint_bulk_unsupported:
            LOGGER.info(
                "%s: the bulk picture upload failed twice (%s), painting LED by LED from now on",
                self.name, why,
            )
            self._paint_bulk_unsupported = True
        else:
            LOGGER.debug("%s: bulk picture upload failed: %s", self.name, why)

    async def _paint_send_type2_bulk_frames(self, frames: list[bytearray]) -> None:
        """The frames, DOOTCP and DTARTCY of a bulk upload, after DOOTOK."""
        for index, frame in enumerate(frames):
            ack = self._expect_ack(f"DOOTREOK {index}", self._upload_ack_or_error(b"DOOTREOK"))
            await self._write_colour_data(frame)
            if not await self._wait_ack(ack) or self._upload_error:
                raise RuntimeError(f"no DOOTREOK after picture frame {index + 1}/{len(frames)}")
        done = self._expect_ack("DOOTCPOK", self._upload_ack_or_error(b"DOOTCPOK"))
        await self._write(paint.type2_bulk_end_packet())
        if not await self._wait_ack(done) or self._upload_error:
            raise RuntimeError("the light did not finish the picture upload (DOOTCPOK)")
        await self._write(paint.type2_bulk_show_packet())

    async def _paint_send_type1(self) -> None:
        """DATS, the frames on ...960a, DATCP, then MODE, SPEED and LIGHT (issue #48).

        A TYPE1 light takes the whole picture at once, so every change sends
        it all (1200 bytes for 20 x 20, under a second).
        """
        columns, rows = self._paint_type1_grid
        data = paint.type1_frame_data(self._paint_pixels, columns, rows, 1.0, self._gamma)
        await self._type1_upload(
            paint.type1_upload_start_packet(len(data)), b"DATSOK", data, b"REOK",
            paint.type1_upload_end_packet(), b"DATCPOK",
        )
        await asyncio.sleep(TYPE1_AFTER_UPLOAD_GAP)
        await self._write(paint.type1_mode_packet(self._paint_motion))
        await asyncio.sleep(TYPE1_AFTER_UPLOAD_GAP)
        await self._write(self._speed_packet_type1(self._paint_motion.speed))
        await asyncio.sleep(TYPE1_AFTER_UPLOAD_GAP)
        await self._write_light_type1(self._brightness if self._brightness is not None else 255)

    async def _type1_upload(
        self, start: bytearray, started: bytes, data: bytes, acked: bytes, end: bytearray,
        finished: bytes, progress: Callable[[int, int], None] | None = None,
    ) -> None:
        """Announce, send the data in frames on ...960a, finish; every step waits for its ack.

        progress(frames sent, frames in all) runs before every frame and may raise to stop.
        """
        ack = self._expect_ack(started.decode(), self._upload_ack_or_error(started))
        await self._write(start)
        if not await self._wait_ack(ack) or self._upload_error:
            raise RuntimeError(f"the light did not answer {started.decode()}")
        frames = paint.upload_frames(data, getattr(self._client, "mtu_size", None))
        for index, frame in enumerate(frames):
            if progress:
                progress(index, len(frames))
            ack = self._expect_ack(f"{acked.decode()} {index}", self._upload_ack_or_error(acked))
            await self._write_colour_data(frame)
            if not await self._wait_ack(ack):
                raise RuntimeError(f"no {acked.decode()} after frame {index + 1}/{len(frames)}")
            if self._upload_error:
                raise RuntimeError("the light replied ERROR to the upload")
        ack = self._expect_ack(finished.decode(), self._upload_ack_or_error(finished))
        await self._write(end)
        if not await self._wait_ack(ack) or self._upload_error:
            raise RuntimeError(f"the light did not finish the upload ({finished.decode()})")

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
