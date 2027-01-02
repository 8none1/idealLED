# iDeal LED control

![image](https://github.com/8none1/idealLED/assets/6552931/c5fcd8fc-440a-48dd-abe4-d6fdd2e4a422)

> **New in 0.1.0: pixel painting 🎄**  Paint your lights one LED at a time from a dashboard card, with breathe and flash on each LED.  It's in the latest release, [v0.1.0](https://github.com/8none1/idealLED/releases/tag/v0.1.0), together with everything this page says is new in 0.1.0.  See [Pixel painting](#pixel-painting) below.

## Supported Models

Lights controlled by the **ideal LED+** app, or the older **iDeal LED** app, that use the TYPE1 or TYPE2 command set: Christmas trees, curtains, strips and garlands (see the table below).

The app also controls some other lights: going by the names in the app's code, ice bars, railings, RGB lights, "AB" lights and a 25 lamp strip.  We know these exist, but we don't know how to talk to them yet (they use different commands, and some a different encryption), so they aren't supported and discovery ignores them.  If you have one and would like it supported, please log an issue; a `btsnoop` capture from an Android phone running the app is the most useful thing to include.

### How the command set is picked

These lights speak one of two command sets.  TYPE1 (`LEDON`, `COLO`, `LIGHT`, `SPEED`, `EFF`) is used by the Christmas trees and curtains.  TYPE2 (`TURN`, `SGLS`, `MULT`) is used by the strips, garlands and the `ISP-` curtains.  The official app has both, and [app_protocol.md](app_protocol.md) documents them from the app's code.

There are two official apps, and they send the same commands.  The original **iDeal LED** app (`com.tech.idealled`, no longer on Google Play) was renamed to **ideal LED+** (`com.winkison.ledlight`).  The code was decompiled from both (iDeal LED 2.6.6 and 3.0.4, ideal LED+ 3.1.7), and every colour, brightness, effect, speed and on/off command is the same in all three, so lights set up with either app work the same way here.  The only difference found: iDeal LED 2.6.6 (2023) treated an unknown advert type as TYPE1, where the later versions use TYPE2.  The integration doesn't rely on that default (see below).

From 0.1.0 the integration picks the command set the way the app does: from a device type byte in the light's Bluetooth advert.  The byte is shown as the hardware version on the device page, for example `Advert type 0x10`.

`IDL-` lights only send that byte in answer to an active scan, and Bluetooth proxies mostly scan passively.  So while the type of a light is unknown, the integration asks Home Assistant for active scans of it, once a minute until the type arrives.  Once known, the type is kept on the device page and used again after a restart, and the asking stops.

A proxy set to passive only cannot answer, so Home Assistant logs a warning naming that proxy and asking for it to be set to active or auto.  The warning comes once per proxy, and the lights work without it: it only means the type has to wait for the firmware string instead.

| Advert type | Command set | Seen on |
|---|---|---|
| `0x0d`, `0x0e`, `0x18` to `0x1c` | TYPE1 | Christmas trees (#48, #67), `ULK-` curtain (#51) |
| `0x10`, `0x11` | TYPE2 | `ISP-` strips, garland and curtain (#57, #62) |
| `MT 0x03` | TYPE1, with its own effects | `MT-` Koopower tree sold with the "Magical LED" app (#86) |

Other advert types (`0x0f`, `0x12` to `0x17`) are the unsupported lights mentioned above.

The `MT` row is a second advert format on the same company id, with the data starting `00 56` instead of `00 61`.  Those trees take the usual TYPE1 commands for on, off, colour, brightness and speed, but have five effects of their own (Blink, Hot Wheels, Meteor, Chase and Explosion) and 25 animations, which the effect list offers in place of the TYPE1 effects.  Its device types are numbered its own way, so they are written with the format in front of them, on the device page as well as here: `0x03` in an `MT` advert is not the same light as `0x03` in the usual one.  They also have 25 preset pictures, **Image 01** to **Image 25** in the effect list, and pixel painting on their 20 x 26 grid.  A preset picture moves by the same setting as a painted one, so the paint card's motion, the **Picture Motion** dropdown and the `ideal_led.set_paint_motion` action move both; changing it while a preset picture is showing leaves that picture up rather than painting over it.

If the advert type is missing or not in the table, the integration falls back to the firmware string (for example `TR2407R004-01`), as it did before 0.1.0.  The model part of the string (here `R004-01`) is not always enough on its own, because different batches can report the same model but speak a different protocol: `TR2407R004-01` (2024) uses TYPE1 but `TR2503R004-01` (2025) uses TYPE2.  If neither tells it anything, it uses TYPE2, which is also the app's default.

Lights are discovered automatically the way the app finds them: by the manufacturer data in their Bluetooth advert (company `0x5254` with data starting `00 61` or `00 56`, or company `0x05d6` with data starting `AT`), as well as by a Bluetooth name starting `ISP-`, `IDL-` or `ULK-`.  The app never looks at the name, so lights with other names, and lights whose advert arrives without a name at weak signal, are found too.  Discovery ignores the unsupported lights listed above (advert types `0x0f` and `0x12` to `0x17`).  It also ignores an unknown advert type unless the name starts with one of the prefixes above.  Some controllers do not expose the firmware string at the usual location.  The integration looks for it in a few places, and if the read failed because of a weak Bluetooth link (the device page shows `unknown` as the firmware), it reads the firmware again the next time the light connects.  The log has an `Advert check` line saying what the advert and the firmware string each pick.  If they disagree, the advert wins and a warning asks you to report it, because that is something we haven't seen yet.  If your light does not respond to commands, use the **Command set** option to try the other set (see Options below) and log an issue with your diagnostics: on the device page, use the three dot menu and choose **Download diagnostics**, then attach the file.  It contains the advert data, firmware string and command type.

If a light is powered on but never shows up as discovered, it may be too far from your Bluetooth adapter or proxy.  Move the light closer to the adapter or proxy for setup.  A light discovered without its name shows up under its Bluetooth address; you can rename it afterwards.

## Supported Features

- On / Off
- Set RGB colour of entire strip
- Set brightness
- Effects and effect speed
- Two-colour styles on TYPE2 lights (see below)
- Pixel painting: paint single LEDs from a dashboard card or an action (see below)
- Automatic discovery of supported devices in Home Assistant

### Effects

TYPE1 lights have the 11 effects the app offers: **Effect 01** to **Effect 08**, **Effect 10**, **Effect 11** and **Effect 12**.  The number is the effect number the light takes.  Before 0.1.0 the list was 01 to 10, so **Effect 09** sent the one effect number the app never uses, and 11 and 12 were missing.

TYPE2 lights have 10 effects, **Effect 01** to **Effect 10**.  Effects 01 to 09 are the same as before 0.1.0.  **Effect 10** used to send an effect number the app never uses, which could freeze some strips (#62), and now sends the one effect HA never sent before.

The effect colours are the app's default palette.  The effect speed slider works on both types.

### Two-colour styles (TYPE2)

TYPE2 lights also have **Style 01** to **Style 10**, the app's ten static styles.  Every style takes two colours: the first is the light's colour, the second comes from a second light entity called **Second colour**, which is only available while a style is showing (white until you change it, black when you turn it off).  The app doesn't name its styles, so try them to see what each one does.  While a style is showing, changing the main light's colour changes the style's first colour and the style keeps running, as on the app's style screen.  To go back to a plain colour, pick **off** in the effect list.

### Changes to the commands in 0.1.0

0.1.0 sends the same bytes as the app, read from the app's own code ([app_protocol.md](app_protocol.md)).  What you might notice:

- **TYPE1**: colours go out at full strength with brightness as its own `LIGHT` command, effects follow the brightness slider (they used to be fixed at 12%), and the speed slider works.  The app's effect data is sent one frame at a time, waiting for the light's reply, which may fix effects that looked the same as each other (#51).
- **TYPE2**: colours use the full range.  Before 0.1.0 they were capped at about an eighth of it, so lights can be brighter at the same slider position.  The cap came from an early capture of the iDeal LED app's DIY screen, which looked like 5-bit colour but was the app dimming red to 25% of 50% brightness.  A plain colour no longer sends dim red as its second colour.  The effect colour list is sent in the app's format and waits for the light's replies; the old one was one byte short (#62).
- If a TYPE2 light that worked before 0.1.0 misbehaves now, set **Command set** to **TYPE2 (old packets)** in the options and please log an issue.

## Pixel painting

Paint the LEDs one at a time and keep the picture on the light, like the DIY screen in the app.  There is a dashboard card for people and three actions for automations.

<img src="docs/images/paint-demo.gif" width="340" alt="Painting a curtain with the iDeal LED paint card">

The paint card started life in the sister integration [LEDnetWF BLE](https://github.com/8none1/lednetwf_ble), where [iceludek](https://github.com/iceludek) (Wojciech Górecki) built per-LED painting and the card in [lednetwf_ble#173](https://github.com/8none1/lednetwf_ble/pull/173).  This card is a port of that work.  Thank you!

### The paint card

**Adding the card**

1. Open a dashboard, click the pencil (top right) to edit it, then click **Add card**.
2. Pick the **By card** tab and search for **iDeal LED paint**.
3. Click the card.  It comes set up for one of your iDeal lights; change `entity` if you have more than one.
4. Click **Save**.

<img src="docs/images/paint-add-card.png" width="600" alt="The iDeal LED paint card in the Add card dialog">

Nothing else to install: the integration serves the card itself.  If the card isn't in the list, refresh the browser page (Ctrl+F5, or Cmd+Shift+R on a Mac).  On a YAML dashboard, add it by hand:

```yaml
type: custom:ideal-led-paint-card
entity: light.my_curtain
title: Curtain     # optional, the light's name if left out
columns: 10        # optional, strips only: LEDs per row
serpentine: true   # optional, strips only: every other row right to left, as the app draws
mirror: false      # optional, trees and matrix lights: flip left and right
```

**Painting**

<img src="docs/images/paint-card.png" width="331" alt="The paint card with a striped picture">

Pick a colour on the **Colour** tab (a preset, one already in the picture, or the hue, saturation and brightness sliders), then click or drag across the LEDs.  Every stroke goes to the light as soon as you make it.  The buttons along the top, from the left:

| Button | What it does |
|---|---|
| Brush | Paints with the brush colour.  Clicking an LED that already has the brush colour turns it off. |
| Pixel effect | Strips and curtains only: click a lit LED to change its motion (see below). |
| Eraser | Turns LEDs off.  The right mouse button erases with any tool. |
| Picker | Click an LED to take its colour for the brush. |
| Fill | Paints every LED with the brush colour. |
| Clear | Turns every LED off (it asks first). |
| Send all | Sends the whole picture again, for when the light and Home Assistant disagree, for example after the light lost power. |

The header shows how many LEDs are lit and how many are moving.  Click the light's name in the header (it has a small arrow) to open Home Assistant's own dialog for the light: on, off, brightness, colour, effects and history, with a link on to the device page.  The card only paints; everything else stays where Home Assistant already puts it.  Effects aren't on the card.  While one plays, the header names it, and painting or **Send all** brings the picture back.

**Pixel effects (strips, garlands and curtains)**

<img src="docs/images/paint-pixel-effect.png" width="331" alt="The Pixel effect tool with breathe and flash marks on some LEDs">

Every LED can have its own motion.  Pick the **Pixel effect** tool (the second button) and click a lit LED: each click moves it on to the next motion, still, then breathe, then flash, then back to still.  Drag across several LEDs to move them all on by one.  A small mark on the LED shows its motion, and the line above the LEDs says which mark is which.  Painting a new colour over an LED keeps its motion; turning it off drops the motion.

**Motion tab**

<img src="docs/images/paint-motion-tab.png" width="331" alt="The Motion tab with the speed slider and the shift buttons">

**Speed** sets how fast the moving LEDs breathe or flash; it applies to all of them.  **Shift picture** moves the whole picture one LED along: left or right, and on trees and matrix lights also up or down.  What leaves one edge comes back at the opposite one.  On strips and curtains, opening this tab also picks the Pixel effect tool.  Trees and matrix lights have one motion for the whole picture instead (still, blink, or moving left, right, up or down), picked here.

**Pattern tab**

<img src="docs/images/paint-pattern-tab.png" width="331" alt="The Pattern tab with the picture as text and a ready-made automation">

The picture as one line of text, which you can copy, paste back later, or share.  **Copy automation** gives you a ready-made action that paints this picture, to use in an automation or a script.  The format is under `ideal_led.set_paint_pattern` below.

**Actions.**

- `ideal_led.paint_leds`: one colour on some LEDs, for example `leds: "1-10, 15"` and `rgb_color: [255, 0, 0]`.  `erase: true` turns them off, `replace: true` turns off every LED not listed.  On strips and curtains `motion: flash` (or `breathe`, `still`) sets those LEDs' motion.
- `ideal_led.set_paint_pattern`: a whole picture as one line, one colour per LED from LED 1: `"#FF0000*15, #0000FF*45, off*10"`.  `*N` repeats a colour, `off` or `-` is an LED off, and LEDs after the end are turned off.  On strips and curtains a colour can carry a motion: `"#FF0000:flash*5, #FFFFFF:breathe*5"`.
- `ideal_led.set_paint_motion`: the speed, and a motion for the whole picture (on strips and curtains every lit LED takes it).

**Picture Motion.**  Trees and matrix lights also get a **Picture Motion** dropdown of their own, on the device page next to the light.  It holds the same six motions as the card's Motion tab, because it is the same single setting in the light: change it in either place, or with `ideal_led.set_paint_motion`, and the other follows.  Strips and curtains give every LED its own motion, which one dropdown could not describe, so they don't get the entity and their motions stay on the card.  With a picture painted, changing the motion shows that picture, as the action does; with nothing painted yet the motion is simply kept for the next one, so the dropdown never blanks a light that is showing an effect.

The picture is the light's **Picture** effect.  A colour or another effect replaces it on the light, and picking **Picture** from the effect list shows it again.  Home Assistant keeps the picture (the lights can't report it), so it survives a restart.

**What each kind of light does.**

| | Strips, garlands, curtains (TYPE2, `ISP-`) | Trees and matrix lights (TYPE1, `IDL-`, `ULK-`) |
|---|---|---|
| How it's sent | a whole picture in one upload; a few changed LEDs one command each | the whole picture at once, under a second |
| Layout in the card | a strip, wrapped into rows | a fixed grid: 20 x 20 for trees and the first curtains, 16 x 16 up to 64 x 16 for the newer types |
| Motions | still, breathe, flash, for each LED | still, blink, move left, right, up, down, for the whole picture |
| LED count | from the light, or the **Pixel painting: number of LEDs** option | from the light's type |
| Tested | yes, on an `ISP-` curtain | from the app's code and issue #48's tree; testers wanted |

On a curtain with several strands, every strand shows the same picture, so the card shows one strand.  On the issue #48 tree the picture showed mirrored left to right, so the card mirrors trees; use `mirror` if yours comes out the wrong way round.

If the card shows the wrong number of LEDs on a strip, set **Pixel painting: number of LEDs** in the options.  If the light itself thinks it has more LEDs than it does (issue #57), set the right number in the app's lamp settings first.

## The gallery and the night light

The 20 x 20 lights, the curtain (advert type `0x0e`) and the tree (`0x0d`), can show moving pictures.  The light gets two more effects in its effect list, **Gallery** and **Night light**, and there is a card for choosing what they play.

Lights that are not 20 x 20 get none of this, and nothing to set up.

**Adding the card**

1. Open a dashboard, click the pencil (top right) to edit it, then click **Add card**.
2. Pick the **By card** tab and search for **iDeal LED gallery**.
3. Click the card.  It comes set up for one of your 20 x 20 lights; change `entity` if you have more than one.
4. Click **Save**.

<img src="docs/images/gallery-add-card.png" width="600" alt="The iDeal LED gallery card in the Add card dialog">

Nothing else to install: the integration serves the card itself, and only once you own a light that can use it.  If the card isn't in the list, refresh the browser page (Ctrl+F5, or Cmd+Shift+R on a Mac).  On a YAML dashboard, add it by hand:

```yaml
type: custom:ideal-led-gallery-card
entity: light.my_curtain
```

**Using the card**

<img src="docs/images/gallery-card.png" width="492" alt="The gallery card on the Patterns tab, with four Christmas effects chosen">

Across the top are five tabs, and each one is a different source of effects:

| Tab | What is in it |
|---|---|
| Gallery | The app's own 57 built-in animations.  A tree is offered the ones that read on a cone: no faces, hearts or figures |
| Patterns | 15 patterns drawn by the integration, each in any of 19 colour palettes |
| Own | GIFs you have added yourself, and the effects drawn for you |
| Night | A handful of slow, warm effects, with their own brightness that the light remembers separately |
| Presets | Shows you have saved, to play again from the card or from an automation |

Click effects to choose them, in the order you want them.  **Time per effect** sets how long each one shows, from 15 seconds to 30 minutes, or type your own in minutes.  **Auto** hands the whole list to the light, which then switches between them on its own, without Home Assistant and without Bluetooth; that works for the built-in animations only.  Then press **▶ Show**.

**Stop** keeps the effect showing but stops switching.  **Clear** empties the choice, and **Save preset** names it so you can play it again later.

**Adding your own GIF**

On the **Own** tab, type a name, click **Add GIF** and pick a file of up to 2.5 MB.  The middle square of the GIF is taken, shrunk to 20 x 20 and cut down to at most 20 frames, so pick something with large, bold shapes: detail disappears at this size.  The light keeps one of these at a time, and sending one takes around 25 seconds through a Bluetooth proxy.  The light goes on showing the last picture until it has arrived.

**Speed**

The effect speed slider sets the pace of patterns, drawn effects and GIFs: 50 is as drawn, and every 25 more doubles the speed.  The night effects keep their own slow pace whatever the slider says.

**Thumbnails of the built-in animations**

The pictures of the app's 57 animations belong to the app's maker, so they are not included here.  Without them the Gallery tab shows numbers instead of pictures.  To have the pictures, put your own `<id>.webp` files in `<config>/ideal_led_gallery/builtin/`.

**Actions, for automations**

- `ideal_led.play_gallery`: a `preset` by name, or `items` such as `["50", "my:spiral.ice"]` with an `interval` in seconds.  With neither, the last show carries on.
- `ideal_led.stop_gallery`: stop switching, keep showing one effect.

**If there is no gallery**

The gallery needs Pillow, the Python imaging library, which Home Assistant ships as standard.  On the rare setup without it, the gallery switches itself off with one warning in the log and every light carries on working as before.

## Strip effects in your own colours

`ideal_led.play_strip` runs one of the multicolour effects in colours you choose, on one strip or on up to four joined into a single long strip.

The controllers remember being joined, even without power, and the official app sees them joined too.  The integration parts a strip again when you paint it or give it an effect of its own.  Joining several strips needs each one's LED count: if a strip does not report its own, set **Pixel painting: number of LEDs** in its options first, because a guessed count would be written into the controller and would leave the strip wrong in the app as well.

## Testing a development branch

Fixes are sometimes tested on a branch before a release.  The Marketplace (HACS on 2026.10 and older) only offers releases, so a branch has to be installed by hand.  With the Terminal & SSH add-on, or any shell with access to your `config` folder, replace `BRANCH` with the branch name and run:

```sh
cd /config
cp -r custom_components/ideal_led ideal_led-backup
wget -O /tmp/idealled.zip https://github.com/8none1/idealLED/archive/refs/heads/BRANCH.zip
unzip -o /tmp/idealled.zip -d /tmp/idealled
rm -rf custom_components/ideal_led
cp -r /tmp/idealled/idealLED-BRANCH/custom_components/ideal_led custom_components/
grep version custom_components/ideal_led/manifest.json
```

Then restart Home Assistant (reloading the integration isn't enough).  Your existing devices carry over.  To go back, choose **Install another version** in the Marketplace (**Redownload** in HACS on 2026.10 and older) and pick the release you want, or copy `ideal_led-backup` back into `custom_components/ideal_led` and restart.

## Running the tests

The tests need Home Assistant and the components this integration depends on, so install them into a virtual environment first:

```sh
python3 -m venv venv
./venv/bin/pip install -r requirements-test.txt
./venv/bin/python -m pytest
```

`requirements-test.txt` says what each package is for.  `pytest-homeassistant-custom-component` brings pytest and a pinned Home Assistant with it, so it decides which HA version the tests run against.  `tests/test_paint.py` also runs on its own against the pure modules (`paint.py`, `pattern.py`) when Home Assistant is not installed.

## What is known about the state

The lights have no "are you on?" command, and their adverts are the same on and off.  The `state_source` attribute of the light tells how the state shown is known:

- `command`: Home Assistant sent it.
- `power`: the light was silent for over 2 minutes and is heard again.  These lights turn on when they get power, so it is shown as on.
- `restored`: it was on before Home Assistant restarted.

What this changes for lights that already work:

- **A light switched off at the wall becomes `unknown`** after 2 minutes, not `off`, and `on` when the power is back.  A condition such as `is_state('light.tree', 'off')` does not match `unknown`, so use `not is_state('light.tree', 'on')` where that matters.  Automations that trigger on the light turning on also run when the power comes back; check `state_source` to tell the two apart.
- **To turn this off**, clear **Work out power cuts from the light's silence** in the light's options.  Do that for a light that is often out of Bluetooth range: being out of range looks the same as having no power.
- Silence only counts while the adapter or proxy that last heard the light is working, that is, it still hears other devices.  So a restarting proxy changes nothing, but a power cut is also missed when the proxy loses power with the light, or when it hears no other Bluetooth device.
- **TYPE1 lights are `assumed_state`**, because they answer nothing to on and off.  Dashboards show separate on and off buttons for them instead of a switch.
- **On and off can fail with an error.**  A TYPE2 light that confirms these commands gets them up to 3 times; without a confirmation the action fails and the state is `unknown`.  Lights that never confirm work as before.
- **After a restart of Home Assistant** a light that was on is shown as on, with its brightness, colours and effect, and the effect speed is kept.  Nothing is sent to the light.

## Not supported

- Asking the light for its current state
- On-chip timer functionality
- The app's "collections" of strip pictures

The lights can't report their state, so Home Assistant only knows what it last sent.  To make up for this, every `light.turn_on` sends its colour, effect or brightness to the light, even when Home Assistant thinks it is already set.  If the light was changed in the app, with the controller's buttons, or by the controller switching to its microphone (music) mode, an automation that calls `light.turn_on` with the usual settings puts it back.

Pixel painting (above) covers the app's DIY drawing.  The protocol notes are in [app_protocol.md](app_protocol.md) (section 10) and [att_protocol.md](att_protocol.md).

## Home Assistant

There is a Home Assistant custom component to let you control these lights.

### Installation

[![Open your Home Assistant instance and open this repository in the Marketplace or HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=8none1&repository=idealLED&category=integration)

The button works on every version: it opens the Marketplace on Home Assistant 2026.11 and newer, and HACS on older versions, where it needs HACS to be installed already.  Or add it by hand.

**Home Assistant 2026.11 and newer** (HACS is now built in as the Marketplace):

- Settings -> Marketplace -> Add from link (top right)
- Paste the Github URL to this repo and click Add.  If it asks for a type, choose Integration.
- The first time you add anything from a link, Home Assistant asks you to connect a GitHub account.  Both this step and the button above ask for it.
- Install it from the page that opens, then restart Home Assistant

**Home Assistant 2026.10 and older**, with [HACS installed](https://www.hacs.xyz/docs/use/download/download/):

- HACS -> top right menu -> Custom Repositories
- Paste the Github URL to this repo in to the Repository box
- Choose category Integration and click Add
- Find iDeal LED in HACS, click on it and choose `DOWNLOAD`
- Restart Home Assistant

Then:

- iDeal LED devices should start to appear in your Integrations page

To install a beta:

- **2026.11 and newer**: open iDeal LED in the Marketplace, choose **Install another version** from its menu, and pick the one marked **Pre-release**.  **Include pre-releases**, in the same menu, offers betas as updates from then on.
- **2026.10 and older**: choose **Redownload** on the integration in HACS, turn on **Show beta versions** and pick the version.

### Options

Open Settings -> Devices & Services -> iDeal LED -> Configure to change:

- **Disconnect delay**: seconds of inactivity before the integration drops the Bluetooth connection. `0` means never disconnect.
- **Settle time**: seconds to wait after connecting before the first command (0 to 10, default 3). Raise this if the light turns itself back on after being switched off.
- **Colour gamma**: gamma correction for colours, 1 to 3 (default 1, which is off). Try `2.2` if mixed colours look wrong, for example purple looking light blue. It only changes the colour balance, not the brightness.
- **Command set**: leave this on **Auto** unless you are asked to change it in a GitHub issue. It forces a command set instead of picking one from the advert and firmware string, so you can try the other set when on/off works but colour, brightness or effects do nothing. The wrong set stops those working, so set it back to Auto if it does not help. **TYPE2 (old packets)** sends TYPE2 exactly as 0.0.13.2 did, for a TYPE2 light that worked before 0.1.0 and doesn't now. While a set is forced, the logs and diagnostics show both the forced set and the one detection picked.
- **Pixel painting: number of LEDs**: strips, garlands and curtains only.  `0` (the default) uses the count the light reports, or 100 if it reports none.  Set it if the paint card shows more or fewer LEDs than the light has.

### Colours look off?

If primary colours (red, green, blue) look right but mixed colours don't, for example purple coming out light blue, turn on gamma correction:

1. Go to Settings -> Devices & Services -> iDeal LED -> Configure.
2. Set **Colour gamma** to `2.2` and submit. The integration reloads, so there's no need to restart Home Assistant.
3. Pick the colour again and check it.

Why this helps: LED brightness rises roughly in a straight line with the value sent, but our eyes don't see it that way, so the weaker channels in a mixed colour look much brighter than they should and the colour drifts. A gamma curve compensates for that. `2.2` is the usual value (it is what the sRGB standard approximates). If things are still slightly off you can try values between about `1.8` and `2.8`.

Gamma correction is off by default so existing setups don't change colour after an upgrade. The setting is per device, so you can set it differently for each strip. See [issue #31](https://github.com/8none1/idealLED/issues/31) for the original report.

## Other tools

There are a few other tools in this repo that might help you improve support or test your own lights.

- The btsnoop directory has a few HCI log dumps if you want to look at the raw values
- `aes_decrypt.py` was used to test the encryption implementation
- `att_protocol.md` has notes on the protocol and the Android companion app

## An important note on upgrades

As bugs are fixed and new features are added it might be necessary to delete your existing devices and re-add them.  If you experience strange behaviour after an upgrade please try to delete the device and re-add it.  If this doesn't help, open an issue describing the problem.

## Warning

I have bricked one set of lights by sending invalid data to them while building this integration.  Use this repo at your own risk.
You should be careful when sending bytes to these lights which are outside of the already discovered values.

You can read more on this here: https://www.whizzy.org/2023-12-14-bricked-xmas/

As far as I can tell this integration does not use any unsafe values by default.  If you know otherwise, please open an issue, ideally with an accompanying PR.

## Enabling Debug Logging

If you're experiencing issues with the integration or want to help troubleshoot problems, you can enable debug logging for this integration in Home Assistant.

### Method 1: Using configuration.yaml (Persistent)

Add the following to your `configuration.yaml` file:

```yaml
logger:
  default: info
  logs:
    custom_components.ideal_led: debug
```

After adding this configuration, restart Home Assistant for the changes to take effect.

### Method 2: Using the Home Assistant UI (Temporary)

For temporary debugging without restarting Home Assistant:

1. Go to **Settings** → **Devices & Services**
2. Find the **iDeal LED** integration
3. Click the three-dot menu (⋮) on the integration card
4. Select **Enable debug logging**

This will immediately start capturing debug logs. When you're done debugging:

1. Return to the integration
2. Click the three-dot menu (⋮) again
3. Select **Disable debug logging**

A download will be offered containing the captured debug logs.

### Method 3: Using Developer Tools (Temporary)

1. Go to **Developer Tools** → **Services**
2. Search for and select `logger.set_level`
3. Enter the following in the YAML editor:

```yaml
service: logger.set_level
data:
  custom_components.ideal_led: debug
```

4. Click **Call Service**

This enables debug logging immediately without a restart. The setting will revert to default after Home Assistant restarts.

### Viewing the Logs

You can view the logs in several ways:

#### Via Home Assistant UI

1. Go to **Settings** → **System** → **Logs**
2. Click **Load Full Logs** to see all entries
3. Use the search/filter to look for `ideal_led` entries

#### Via Command Line (Docker)

```bash
docker logs -f homeassistant 2>&1 | grep ideal_led
```

#### Via Command Line (Home Assistant OS / Supervised)

```bash
ha core logs --follow | grep ideal_led
```

#### Via Command Line (Core Installation)

Check your Home Assistant log file location (typically `home-assistant.log` in your config directory):

```bash
tail -f /path/to/config/home-assistant.log | grep ideal_led
```

### What to Include in Bug Reports

When opening an issue, please include:

1. **Debug logs** - Enable debug logging, reproduce the issue, then capture the relevant log entries
2. **Diagnostics** - On the device page, use the three dot menu and choose **Download diagnostics**, then attach the file.  It includes the firmware string, advert data and the command type in use
3. **Home Assistant version** - Found in Settings → About
4. **Integration version** - Found in the Marketplace, in HACS on 2026.10 and older, or in the manifest.json
5. **Steps to reproduce** - What actions led to the problem

### Bluetooth Debugging

For Bluetooth-specific issues, you may also want to enable debug logging for the Bluetooth integration:

```yaml
logger:
  default: info
  logs:
    custom_components.ideal_led: debug
    homeassistant.components.bluetooth: debug
    bleak: debug
```

> **Note:** Enabling `bleak` debug logging can produce a large volume of logs. Only enable it when specifically troubleshooting Bluetooth connectivity issues.

## Thanks

- [dmitrkov](https://github.com/dmitrkov) (Dmitro Koval'), who did an outstanding job on the gallery: reverse engineering the animation protocol, building the gallery card, working out the state these lights never report, teaching the integration to ask for active scans, adding strip effects in your own colours, and writing the tests for the lot.  The gallery and the night light are their work almost entirely.
- [iceludek](https://github.com/iceludek) (Wojciech Górecki), whose paint card for [LEDnetWF BLE](https://github.com/8none1/lednetwf_ble/pull/173) is the basis of the pixel painting card here.
- [derDaywalker](https://github.com/derDaywalker), who worked out the `MT-` trees: what did and did not answer, the diagnostics that showed why, and then the commands themselves, decompiled from the "Magical LED" app and checked on their own tree.
- Everyone who has sent logs, captures and test results in the issues.

## Other projects that might be of interest

- [iDotMatrix](https://github.com/8none1/idotmatrix)
- [Zengge LEDnet WF](https://github.com/8none1/zengge_lednetwf)
- [iDealLED](https://github.com/8none1/idealLED)
- [BJ_LED](https://github.com/8none1/bj_led)
- [ELK BLEDOB](https://github.com/8none1/elk-bledob)
- [HiLighting LED](https://github.com/8none1/hilighting_homeassistant)
- [BLELED LED Lamp](https://github.com/8none1/ledble-ledlamp)

