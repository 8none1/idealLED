"""The gallery and the night light for IDEALLEDInstance (a mixin; see gallery.py).

A show with an interval is one background loop per light.  It is stopped by an
event and not by cancelling the task, so a connection being made is never torn
down half way; an upload checks the event before every frame.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping

from homeassistant.components.light import ColorMode
from bluetooth_data_tools import monotonic_time_coarse

from . import gallery, gallery_effects, paint
from .gallery import GALLERY_EFFECT, NIGHT_EFFECT, GalleryError, GalleryShow, OwnEffect

LOGGER = logging.getLogger(__name__)

# An effect starts to run 1.5-2 s after it is asked for, and the controller also
# starts its last one again after a connection and after LEDON.  An upload running
# at that moment is acked but stored mixed with the frames of that effect.
UPLOAD_SETTLE = 3.0
RESTARTING_COMMANDS = (b"LEDON", b"ANIM", b"PLACP", b"EFF")
RETRY_PAUSE = 1.0
MAX_FAILURES = 3
SPEED_REST = 1.5
NIGHT_BRIGHTNESS = 38  # 15 %
FAST_INTERVAL = 6  # x 1.25 ms, the shortest Bluetooth allows
# What Home Assistant itself sets once a connection is up (habluetooth MEDIUM_*).
# There is no way to ask for the current values.
NORMAL_INTERVAL = (7, 9)
INTERVAL_TIMEOUT = 800  # x 10 ms


class GalleryInterrupted(Exception):
    """Another command took over."""


class _Run:
    """One show being played."""

    def __init__(self, show: GalleryShow, index: int = 0) -> None:
        self.show = show
        self.index = index
        self.stopped = asyncio.Event()
        # Home Assistant may be wrong about the light being on
        self.force_on = False
        self.failures = 0

    @property
    def switching(self) -> bool:
        return len(self.show.items) > 1 and self.show.interval is not None

    @property
    def automatic(self) -> bool:
        return len(self.show.items) > 1 and self.show.interval is None

    @property
    def item(self) -> str:
        return self.show.items[self.index % len(self.show.items)]

    def check(self) -> None:
        if self.stopped.is_set():
            raise GalleryInterrupted


class GalleryMixin:
    """Gallery state and commands.  Mixed into IDEALLEDInstance."""

    def _init_gallery(self) -> None:
        # GALLERY_EFFECT, NIGHT_EFFECT or None; kept while the light is off, so
        # a plain turn_on continues it
        self.gallery_mode: str | None = None
        self.gallery_shows: dict[str, GalleryShow] = {}
        self.night_brightness = NIGHT_BRIGHTNESS
        self.day_brightness = 255
        # Percent of the upload in progress, or None
        self.gallery_progress: int | None = None
        # The own effects by key; set by gallery_api
        self.own_effects: Mapping[str, OwnEffect] = {}
        # Draws and reads them, once; set by gallery_api
        self.load_own_effects: Callable[[], Awaitable[None]] | None = None
        self._gallery_run: _Run | None = None
        self._gallery_speed_timer: asyncio.TimerHandle | None = None
        self._gallery_listeners: list[Callable[[], None]] = []
        # When the controller last (re)started an effect
        self._effect_restarted_at: float | None = None

    @property
    def gallery_kind(self) -> str | None:
        """gallery.CURTAIN, gallery.TREE, or None without a gallery."""
        if self._command_type != "TYPE1":
            return None
        return gallery.GALLERY_TYPES.get((self._advert or {}).get("device_type"))

    @property
    def supports_gallery(self) -> bool:
        return gallery_effects.HAS_PILLOW and self.gallery_kind is not None

    @property
    def gallery_active(self) -> bool:
        return self.gallery_mode is not None and bool(self._is_on)

    @property
    def gallery_show(self) -> GalleryShow | None:
        return self.gallery_shows.get(self.gallery_mode)

    @property
    def gallery_item(self) -> str | None:
        """What is showing, when Home Assistant knows it."""
        run = self._gallery_run
        return run.item if self.gallery_active and run and not run.automatic else None

    async def gallery_load(self, show: GalleryShow | None) -> None:
        """Have the own effects ready when the show needs any."""
        if self.load_own_effects and show and any(map(gallery.is_own, show.items)):
            await self.load_own_effects()

    def add_gallery_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._gallery_listeners.append(listener)
        return lambda: self._gallery_listeners.remove(listener)

    def gallery_state_changed(self) -> None:
        """The light was turned off: tell the card and the storage."""
        if self.gallery_mode:
            self._gallery_changed()

    def _gallery_changed(self) -> None:
        for listener in list(self._gallery_listeners):
            listener()

    # -- control -----------------------------------------------------------

    async def gallery_play(
        self, mode: str, show: GalleryShow | None = None, brightness: int | None = None,
        force_on: bool = False,
    ) -> None:
        """Play a show, or continue the last one of this mode.  Takes command_lock.

        GalleryError when it can't be played; a newer command ends it silently.
        """
        self.refresh_command_type()
        if not self.supports_gallery:
            raise GalleryError(f"{self.name} has no gallery")
        await self.gallery_load(show or self.gallery_shows.get(mode))
        previous = self._gallery_run
        index = previous.index if previous and show is None and self.gallery_mode == mode else 0
        show = show or self.gallery_shows.get(mode)
        if show is None:
            raise GalleryError("Choose effects for the gallery first")
        gallery.check_show(show, self.own_effects)
        self.gallery_halt()
        self.gallery_shows[mode] = show
        self._gallery_set_mode(mode)
        if brightness is not None:
            self._brightness = brightness
            self.gallery_brightness_changed(brightness)
        run = self._gallery_run = _Run(show, index % len(show.items))
        run.force_on = force_on
        self._gallery_changed()
        try:
            async with self.command_lock:
                await self._gallery_send(run, first=True)
        except GalleryInterrupted:
            return
        except Exception as err:  # noqa: BLE001 - reported to the caller
            if self._gallery_run is run:
                self.gallery_stop()
            LOGGER.debug("%s: could not show %s", self.name, run.item, exc_info=True)
            raise GalleryError(
                f"{self.name}: could not show the effect. The light is busy or out of reach ({err})"
            ) from err
        self._gallery_start_loop(run)
        self._notify_update()
        self._gallery_changed()

    def gallery_continue(self) -> None:
        """The light was turned on again with something else than a plain turn_on."""
        run = self._gallery_run
        if self.gallery_mode and run and run.stopped.is_set():
            run = self._gallery_run = _Run(run.show, run.index)
            self._gallery_start_loop(run)
            self._gallery_changed()

    def gallery_halt(self) -> None:
        """Stop switching and any upload.  The mode is kept for the next turn_on."""
        if self._gallery_speed_timer:
            # Unloading the entry halts the light, and this timer would
            # otherwise send an own effect again from the instance that was
            # just unloaded, behind whichever one replaced it
            self._gallery_speed_timer.cancel()
            self._gallery_speed_timer = None
        if self._gallery_run:
            self._gallery_run.stopped.set()

    def gallery_stop(self) -> None:
        """Something else is shown from now on."""
        self.gallery_halt()
        if self.gallery_mode is None:
            return
        self._gallery_run = None
        self._gallery_set_mode(None)
        self._gallery_changed()

    async def gallery_finish(self) -> None:
        """Stop switching but keep showing one effect."""
        run = self._gallery_run
        self.gallery_halt()
        if run and run.automatic and self._is_on:
            async with self.command_lock:
                await self._write(gallery.anim_packet(int(run.show.items[0])))
        self.gallery_stop()
        self._notify_update()

    def restore_gallery(self, mode: str | None, was_on: bool) -> None:
        """After a restart: go on where the light still is.  Sends nothing now."""
        show = self.gallery_shows.get(mode)
        if show is None or not self.supports_gallery:
            return
        self._gallery_set_mode(mode)
        run = self._gallery_run = _Run(show)
        if was_on:
            self._set_state(True, "restored")
            self._gallery_start_loop(run)
        else:
            run.stopped.set()
        self._notify_update()

    def gallery_speed_changed(self) -> None:
        """An own effect has its speed in the upload: send it again once the slider rests."""
        run = self._gallery_run
        if self._gallery_speed_timer:
            self._gallery_speed_timer.cancel()
            self._gallery_speed_timer = None
        if self.gallery_mode != GALLERY_EFFECT or not run or not self._is_on or not gallery.is_own(run.item):
            return

        def restart() -> None:
            self._gallery_speed_timer = None
            if self._gallery_run is run:
                self._hass.async_create_background_task(self._gallery_again(), f"ideal_led speed {self.name}")

        self._gallery_speed_timer = self.loop.call_later(SPEED_REST, restart)

    async def _gallery_again(self) -> None:
        try:
            await self.gallery_play(self.gallery_mode)
        except GalleryError as err:
            LOGGER.warning("%s", err)

    def gallery_brightness_changed(self, brightness: int) -> None:
        if self.gallery_mode == NIGHT_EFFECT:
            self.night_brightness = brightness
            self._gallery_changed()

    def _gallery_set_mode(self, mode: str | None) -> None:
        """Switch the effect name and between the day and the night brightness."""
        if mode == NIGHT_EFFECT and self.gallery_mode != NIGHT_EFFECT:
            self.day_brightness = self._brightness
            self._brightness = self.night_brightness
        elif mode != NIGHT_EFFECT and self.gallery_mode == NIGHT_EFFECT:
            self._brightness = self.day_brightness
        self.gallery_mode = mode
        self._effect = mode
        self._color_mode = ColorMode.HS if mode is None else ColorMode.BRIGHTNESS
        self._paint_mark_stale()

    # -- sending -----------------------------------------------------------

    def _gallery_start_loop(self, run: _Run) -> None:
        if run.switching and not run.stopped.is_set():
            self._hass.async_create_background_task(
                self._gallery_loop(run), f"ideal_led gallery {self.name}"
            )

    async def _gallery_loop(self, run: _Run) -> None:
        while True:
            try:
                await asyncio.wait_for(run.stopped.wait(), run.show.interval)
                return
            except asyncio.TimeoutError:
                pass
            if not self._is_on:
                continue  # silent: no power or out of range
            run.index = (run.index + 1) % len(run.show.items)
            try:
                async with self.command_lock:
                    await self._gallery_send(run, first=False)
            except GalleryInterrupted:
                return
            except Exception as err:  # noqa: BLE001 - try the next item
                run.failures += 1
                LOGGER.debug("%s: could not show %s: %s", self.name, run.item, err)
                if run.failures >= MAX_FAILURES and self._gallery_run is run:
                    LOGGER.warning("%s: gallery stopped after %s failures: %s", self.name, run.failures, err)
                    self.gallery_stop()
                    self._notify_update()
                    return
            else:
                run.failures = 0
            self._notify_update()
            self._gallery_changed()

    async def _gallery_send(self, run: _Run, *, first: bool) -> None:
        """Show the current item, twice if needed.  Under command_lock."""
        try:
            await self._gallery_send_once(run, first)
        except (GalleryInterrupted, GalleryError):
            raise
        except Exception as err:  # noqa: BLE001 - one more try
            LOGGER.debug("%s: showing %s failed, once more: %s", self.name, run.item, err)
            await asyncio.sleep(RETRY_PAUSE)
            await self._gallery_send_once(run, first)

    async def _gallery_send_once(self, run: _Run, first: bool) -> None:
        run.check()
        if first:
            # Turning on costs own effects the settle time, so not when it surely is on
            if run.force_on or not self._is_on or self.state_source != "command":
                await self.turn_on()
            await self._write_light_type1(self._brightness)
        run.check()
        if run.automatic:
            await self._gallery_upload(
                run, "PLAY", gallery.play_start_packet(len(run.show.items)),
                bytes(int(item) for item in run.show.items), b"PLAREOK", gallery.play_end_packet(),
            )
        elif gallery.is_own(run.item):
            await self.gallery_load(run.show)
            # May have to be drawn first
            effect = await self._hass.async_add_executor_job(
                self.own_effects.get, run.item[len(gallery.OWN_PREFIX):]
            )
            if effect is None:
                raise GalleryError(f"The own effect {run.item} is gone")
            effect = gallery.paced(effect, self._effect_speed)
            data = gallery.device_data(effect, bool(self.paint_grid and self.paint_grid["mirror"]))
            await self._gallery_upload(
                run, "MANY", gallery.many_start_packet(len(effect.frames), effect.step, len(data)),
                data, b"REOK", gallery.many_end_packet(),
            )
            await asyncio.sleep(0.05)
            # Still: a picture's motion would move the animation as well
            await self._write(paint.type1_mode_packet(paint.Motion()))
        else:
            await self._write(gallery.anim_packet(int(run.item)))

    async def _gallery_upload(
        self, run: _Run, name: str, start: bytearray, data: bytes, acked: bytes, end: bytearray
    ) -> None:
        await self._ensure_connected()
        if name == "MANY" and self._effect_restarted_at is not None:
            wait = self._effect_restarted_at + UPLOAD_SETTLE - monotonic_time_coarse()
            if wait > 0:
                await asyncio.sleep(wait)

        def progress(done: int, total: int) -> None:
            run.check()
            percent = done * 100 // total
            if total > 1 and (self.gallery_progress is None or percent >= self.gallery_progress + 5):
                self.gallery_progress = percent
                self._gallery_changed()

        started = f"{name}OK".encode()
        finished = {"PLAY": b"PLACPOK", "MANY": b"MANCPOK"}[name]
        try:
            if name == "MANY":
                # Every frame waits for its ack, and through a proxy the
                # connection otherwise stays at a slow interval
                await self._gallery_interval(FAST_INTERVAL, FAST_INTERVAL)
            await self._type1_upload(start, started, data, acked, end, finished, progress)
        finally:
            if name == "MANY":
                # A proxy shares its radio with other devices
                await self._gallery_interval(*NORMAL_INTERVAL)
            if self.gallery_progress is not None:
                self.gallery_progress = None
                self._gallery_changed()

    async def _gallery_interval(self, shortest: int, longest: int) -> None:
        """Ask for a connection interval, in 1.25 ms."""
        change = getattr(self._client, "set_connection_params", None)
        if change is None:
            return
        try:
            await change(shortest, longest, 0, INTERVAL_TIMEOUT)
        except Exception as err:  # noqa: BLE001 - the upload works without it
            LOGGER.debug("%s: could not change the connection interval: %s", self.name, err)
