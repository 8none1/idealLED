from enum import Enum

DOMAIN = "ideal_led"
CONF_RESET = "reset"
CONF_DELAY = "delay"
CONF_SETTLE = "settle"
DEFAULT_SETTLE = 3  # seconds to wait after connecting before the first write
CONF_GAMMA = "gamma"
DEFAULT_GAMMA = 1.0  # 1.0 = no correction (send the plain HS->RGB value)
# Options form: force a command set instead of picking one from the firmware
# string.  Only for testing, when asked to in a GitHub issue (#62).  "auto"
# keeps the normal detection.
CONF_COMMAND_SET = "command_set"
# Pixel painting: LED count of a TYPE2 light, 0 = from the advert (or 100)
CONF_PAINT_LED_COUNT = "paint_led_count"
COMMAND_SET_AUTO = "auto"
# Work out a power cut from the light's silence, see check_presence
CONF_DETECT_POWER = "detect_power"
DEFAULT_DETECT_POWER = True
# TYPE2_LEGACY: the TYPE2 packets as sent up to 0.0.13.2 (5-bit colours, no
# colour list framing or acks).  Kept as a way back in case the app-accurate
# TYPE2 in 0.0.14 misbehaves on a device we haven't seen.
# The values are lower case because Home Assistant only translates a
# selector option whose key matches [a-z0-9-_]+.  The command sets
# themselves keep their upper case names, see COMMAND_BYTES.
COMMAND_SET_CHOICES = [COMMAND_SET_AUTO, "type1", "type2", "type2_legacy"]

COMMAND_BYTES = {
    "TYPE1" : {
        "turn_on_bytes"  : bytearray.fromhex("06 4C 45 44 4F 4E 00 00 00 00 00 00 00 00 00 00"),
        "turn_off_bytes" : bytearray.fromhex("06 4C 45 44 4F 46 46 00 00 00 00 00 00 00 00 00"),
        "rgb_bytes" :      bytearray.fromhex("07 43 4F 4C 4F 00 FF 00 00 00 00 00 00 00 00 00"),
        "red_offset" :     6,
        "green_offset" :   5,
        "blue_offset" :    7,
        # Effects are EFF frames (see write_colour_data_type1).  Up to 0.0.13 a
        # fixed "06 LIGHT 0C" was sent first as the "effect command", which
        # set every TYPE1 effect to 12% brightness (issue #51).
        # Brightness and speed, as sent by the ideal LED+ app (issue #51, ULK curtain)
        #   06 LIGHT v  -> brightness, v = 1-100, COLO stays at full value
        #   06 SPEED v  -> effect speed, v = 0-100, the app follows it with LIGHT v
        "light_bytes" :    bytearray.fromhex("06 4C 49 47 48 54 64 00 00 00 00 00 00 00 00 00"),
        "light_offset" :   6,
        "speed_bytes" :    bytearray.fromhex("06 53 50 45 45 44 32 00 00 00 00 00 00 00 00 00"),
        "speed_offset" :   6,
    },
    # The smartlights protocol in the ideal LED+ app (com.winkison.ledlight
    # 3.1.7, package com.winkison.smartlights), see app_protocol.md.
    # set_rgb_color and set_effect fill in every field; these are templates.
    #   TURN  05 'TURN' on
    #   SGLS  0F 'SGLS' style dir 64 speed r1 g1 b1 r2 g2 b2 brightness%
    #   MULT  0A 'MULT' effect dir 64 speed colours brightness%
    "TYPE2" : {
        "turn_on_bytes"  : bytearray.fromhex("05 54 55 52 4E 01 00 00 00 00 00 00 00 00 00 00"),
        "turn_off_bytes" : bytearray.fromhex("05 54 55 52 4E 00 00 00 00 00 00 00 00 00 00 00"),
        "rgb_bytes" :      bytearray.fromhex("0F 53 47 4C 53 00 00 64 32 00 00 00 00 00 00 64"),
        "effects_bytes" :  bytearray.fromhex("0A 4D 55 4C 54 01 00 64 32 07 64 00 00 00 00 00"),
    },
    # TYPE2 as sent up to 0.0.13.2.  Options form only, see COMMAND_SET_CHOICES.
    "TYPE2_LEGACY" : {
        "turn_on_bytes"  : bytearray.fromhex("05 54 55 52 4E 01 00 00 00 00 00 00 00 00 00 00"),
        "turn_off_bytes" : bytearray.fromhex("05 54 55 52 4E 00 00 00 00 00 00 00 00 00 00 00"),
        "rgb_bytes" :      bytearray.fromhex("0F 53 47 4C 53 00 00 64 50 1F 00 00 1F 00 00 32"),
        "red_offset" :     9,
        "green_offset" :   10,
        "blue_offset" :    11,
        "effects_bytes" :  bytearray.fromhex("0A 4D 55 4C 54 08 00 64 50 07 32 00 00 00 00 00"),
        "effect_offset" :  5,
    },
}

# Effects, by command family.  HA effect name -> the id the device takes.
#
# TYPE1 (EFF frames): the app (ledlight LightEffectsActivity) offers 11
# effects, modes 1-8 and 10-12; it never sends mode 9.  Up to 0.0.13 HA
# offered modes 1-10, so "Effect 09" sent the mode the app skips and modes
# 11 and 12 were missing.  The names match the mode number.
#
# TYPE2 (MULT): the app offers 10 effects, ids 0-9, and never sends 10 or
# above.  Up to 0.0.13 HA sent ids 1-10, so "Effect 10" sent an id the app
# never uses (#62: some effects freeze the strip).  Effects 01-09 keep the
# ids they always had, so automations still show the same pattern, and
# "Effect 10" now sends id 0, the one HA never sent.
EFFECTS_TYPE1 = {f"Effect {i:02d}": i for i in (1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12)}

# The MT- trees (issue #86).  They use the TYPE1 framing, key and
# characteristic, and the same LEDON/LEDOFF, COLO, LIGHT and SPEED, but their
# own effect command: 05 'EFFE' n, one byte, instead of the EFF colour frames.
# From the "Magical LED" APK (com.pinkysinyeeho.magicalled), decompiled by
# derDaywalker in #86 and confirmed by hand on the tree with nRF Connect:
# EFFE 1-5, SPEED and LIGHT all do what they say.  The names are the app's.
EFFECTS_MT = {
    "Blink"      : 1,
    "Hot Wheels" : 2,
    "Meteor"     : 3,
    "Chase"      : 4,
    "Explosion"  : 5,
}
# The same app's animated gallery: 05 'ANIM' n, n 1-25, brightness but no
# speed (the app has no speed slider for these either).  Confirmed working
# 1-25 on the tree in #86.
ANIMATIONS_MT = {f"Animation {i:02d}": i for i in range(1, 26)}
# The same app's 25 preset pictures: 05 'IMAG' n, followed 40 ms later by
# 05 'MODE' m, as the app sends them.  Without the MODE the picture does not
# show at all.  Confirmed on the tree in #86.
#
# MODE is the command the painted picture already uses (paint.TYPE1_MOTIONS),
# with the same six values, so a preset picture moves by the light's paint
# motion rather than by a second setting of its own.  MODE 7 ("snow") is in
# the app's code; its own screens never offer it and it does nothing on the
# tree in #86.
IMAGES_MT = {f"Image {i:02d}": i for i in range(1, 26)}
EFFECTS_TYPE2 = {f"Effect {i:02d}": i for i in range(1, 10)} | {"Effect 10": 0}
# TYPE2_LEGACY keeps the old list and ids
EFFECTS_TYPE2_LEGACY = {f"Effect {i:02d}": i for i in range(1, 11)}

# TYPE2 static styles (SGLS byte 5).  The app has 10, each with two colours
# and no names, only animated tiles.  Style 01 with both colours the same is a
# plain colour, which is what a colour change sends.  The second colour comes
# from the "Second colour" light entity.
STYLES_TYPE2 = {f"Style {i:02d}": i - 1 for i in range(1, 11)}

# Bluetooth local name prefixes of supported controllers.  Keep in sync with
# the "bluetooth" matchers in manifest.json (HA reads those for discovery).
#   - issue #51: ULK-xxxxxx is a 2 m x 2 m LED curtain using the iDeal LED app
#   - issue #86: MT-xxxxxx is a Koopower tree sold with the "Magical LED" app
#     (com.pinkysinyeeho.magicalled).  This one is deliberately NOT a matcher
#     in manifest.json: "MT-" is three characters and would offer any device
#     whose name starts that way to every user.  These trees do advertise the
#     manufacturer data, so the advert matcher finds them; the prefix here
#     only saves an MT light whose advert device type we don't know yet.
NAME_PREFIXES = ("ISP-", "IDL-", "ULK-", "MT-")

# Model (the last part of the firmware string) -> command type.
#   - issue #51: R002-11 (firmware TR2312R002-11, the ULK- curtain) is TYPE1
#   - issue #62: R002-4 (firmware TR2212R002-4, ISP- pixel strips) is TYPE2.
#     The app's capture shows the strip acking MULT and SGLS (MULTOK, SGLSOK).
#   - issue #67: R012-09 (firmware TR2107R012-09, an IDL- Christmas tree) is
#     TYPE1, confirmed on the device with on, off and colour.  The suffix is
#     what tells the two apart: R012-01 is a TYPE2 light, so this goes here
#     rather than in FIRMWARE_OVERRIDE (no batch reports both).  The tree
#     advertises device type 0x0d, which ADVERT_TYPE_LOOKUP already reads as
#     TYPE1, so the lookup below only matters when no advert has been seen.
COMMAND_LOOKUP = {
    "TYPE1" : ['R002-11', 'R002-15', 'R003-01', 'R004-01', 'R005-03', 'R012-09'],
    "TYPE2" : ['R011-04', 'R012-01', 'R002-4']
}

# Some newer hardware batches report the same short model string as older
# devices (e.g. R004-01) but actually speak a different protocol.  When that
# happens we can't rely on the model->type lookup above, so we match on the
# full firmware version string (or a prefix of it) instead.  This is checked
# before COMMAND_LOOKUP.  Match is a case-sensitive "startswith" against the
# full firmware string as read from the device.
#   - issue #32: TR2503R004-01 is a 2025 batch that reports model R004-01 but
#     responds to the TYPE2 command set (confirmed by decrypting the bytes the
#     device ACKs: TURN / SGLS).
FIRMWARE_OVERRIDE = {
    "TR2503R004-01" : "TYPE2",
}

# Firmware strings that mean "not read at setup".  "unknown" is stored when the
# read failed in the config flow; "0.0.1" is the fallback for entries made
# before the firmware was stored.  Either one gets read again on the next
# connection (see IDEALLEDInstance._refresh_firmware).
UNKNOWN_FIRMWARE = ("unknown", "0.0.1")
FIRMWARE_READ_ATTEMPTS = 3

# Advertisement manufacturer data (issue #48).  The ideal LED+ app ignores the
# firmware string and picks the device family from the advert instead
# (baselib BleConfig.getDeviceType / BleManager.setDevieType): company id
# 0x5254 ("TR"), data starting 00 61, then a device type byte.
ADVERT_COMPANY_ID = 0x5254
ADVERT_DATA_PREFIX = bytes([0x00, 0x61])
ADVERT_DEVICE_TYPE_INDEX = 2  # index into the data *after* the company id
# Also in the data after the company id (the app's BleConfig, AD offset - 3):
# [6] "new device" flag (>= 1: the advert carries the LED count),
# [8:10] LED count, [10:12] LEDs per segment, both big-endian.
ADVERT_NEW_DEVICE_INDEX = 6
ADVERT_LED_COUNT_INDEX = 8
ADVERT_SEGMENT_LEDS_INDEX = 10
# A third advert format on the same company id (issue #86): data starting
# 00 56 instead of 00 61, then a device type byte in the same place.  Seen on
# an MT-xxxxxx Koopower tree sold with the "Magical LED" app, which reported
# no firmware string at all, so without this the command set fell back to the
# TYPE2 default and nothing the integration sent did anything.
#
# The app accepts these adverts too: its "TR" match loop returns after the
# first byte, so anything starting 0x54 matches, and it reads the device type
# from the same place.  Type 0x03 only sets the app's deviceType and leaves
# productType at its default, which is a ledlight product, so the app drives
# this tree with TYPE1.  The hardware in #86 agrees: LEDON/LEDOFF, COLO and
# LIGHT all work, and the TYPE2 commands do nothing.
#
# The device type numbering is still its own: do not read it against
# ADVERT_TYPE_LOOKUP.  No LED count or "new device" flag has been decoded for
# this format.
ADVERT_MT_DATA_PREFIX = bytes([0x00, 0x56])
ADVERT_MT_TYPE_LOOKUP = {
    0x03 : "TYPE1",
}

# The app's second advert format (BleConfig.matchProduct2, "AiTURE"): company
# id 0x05d6, data starting 'AT'.  It has no device type byte; the app drives
# these lights as smartlights (ConnectDialog forces product type 3), so TYPE2.
# No user has reported one yet.
ADVERT_AT_COMPANY_ID = 0x05D6
ADVERT_AT_DATA_PREFIX = b"AT"

# Discovery (issue #62).  The app finds lights by the advert manufacturer data
# above, never by name: its name filter list comes from the vendor's server
# (["IDL"] in December 2026) and DeviceFilter.isFilter never filters anything
# out.  manifest.json matches both advert formats as well as the name
# prefixes.  The app also drives other products from the same advert, with
# protocols this integration doesn't speak, so discovery turns these down:
#   0x0f  25 lamp light strip (its own SGLS/MULT variant)
#   0x12  ice bar, 0x13 railings, 0x14 RGB light
#   0x15, 0x16, 0x17  "AB" lights
ADVERT_UNSUPPORTED_TYPES = {0x0F, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17}

# Advert device type -> command type, the way the app picks it.  Checked
# before the firmware string (see IDEALLEDInstance._detect_model).
# From the app (BleManager.setDevieType, HomeDeviceListActivity):
#   0x0d tree, 0x0e curtain, 0x18-0x1c curtain variants -> ledlight protocol
#        (LEDON/COLO/LIGHT/SPEED/EFF) = TYPE1
#   0x10, 0x11 -> smartlights protocol (TURN/SGLS/MULT) = TYPE2
# Not listed, so they fall back to the firmware string: 0x0f (25 lamp light
# strip, its own SGLS/MULT variant), 0x12-0x17 (ice bar, railings, RGB and
# "AB" lights, each with their own protocol), and anything unknown.
# Confirmed on devices: 0x0d (#48), 0x18 (#51), 0x10 (#57, #62 and two of the
# maintainer's lights).  No device has disagreed with this table.
ADVERT_TYPE_LOOKUP = {
    0x0D : "TYPE1",
    0x0E : "TYPE1",
    0x18 : "TYPE1",
    0x19 : "TYPE1",
    0x1A : "TYPE1",
    0x1B : "TYPE1",
    0x1C : "TYPE1",
    0x10 : "TYPE2",
    0x11 : "TYPE2",
}
