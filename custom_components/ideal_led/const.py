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
COMMAND_SET_AUTO = "auto"
# TYPE2_APP (#62, testing only): TYPE2 with packets built the way the
# com.winkison.ledlight app builds them, see IDEALLEDInstance._is_app_style()
COMMAND_SET_CHOICES = [COMMAND_SET_AUTO, "TYPE1", "TYPE2", "TYPE2_APP"]

COMMAND_BYTES = {
    "TYPE1" : {
        "turn_on_bytes"  : bytearray.fromhex("06 4C 45 44 4F 4E 00 00 00 00 00 00 00 00 00 00"),
        "turn_off_bytes" : bytearray.fromhex("06 4C 45 44 4F 46 46 00 00 00 00 00 00 00 00 00"),
        "rgb_bytes" :      bytearray.fromhex("07 43 4F 4C 4F 00 FF 00 00 00 00 00 00 00 00 00"),
        "red_offset" :     6,
        "green_offset" :   5,
        "blue_offset" :    7,
        # "06 LIGHT v" (v = 1-100).  Sent before the EFF packets.  This used to be
        # a fixed 0x0C, which set every TYPE1 effect to 12% brightness (issue #51).
        "effects_bytes" :  bytearray.fromhex("06 4C 49 47 48 54 0C 00 00 00 00 00 00 00 00 00"),
        "effect_offset" :  5,
        # Brightness and speed, as sent by the ideal LED+ app (issue #51, ULK curtain)
        #   06 LIGHT v  -> brightness, v = 1-100, COLO stays at full value
        #   06 SPEED v  -> effect speed, v = 0-100, the app follows it with LIGHT v
        "light_bytes" :    bytearray.fromhex("06 4C 49 47 48 54 64 00 00 00 00 00 00 00 00 00"),
        "light_offset" :   6,
        "speed_bytes" :    bytearray.fromhex("06 53 50 45 45 44 32 00 00 00 00 00 00 00 00 00"),
        "speed_offset" :   6,
    },
    "TYPE2" : {
        "turn_on_bytes"  : bytearray.fromhex("05 54 55 52 4E 01 00 00 00 00 00 00 00 00 00 00"),
        "turn_off_bytes" : bytearray.fromhex("05 54 55 52 4E 00 00 00 00 00 00 00 00 00 00 00"),
        "rgb_bytes" :      bytearray.fromhex("0F 53 47 4C 53 00 00 64 50 1F 00 00 1F 00 00 32"),
        "red_offset" :     9,
        "green_offset" :   10,
        "blue_offset" :    11,
        "effects_bytes" :  bytearray.fromhex("0A 4D 55 4C 54 08 00 64 50 07 32 00 00 00 00 00"),
        "effect_offset" :  5,
    },
    # Same commands as TYPE2, but set_rgb_color, set_effect and the colour list
    # fill them in the way the app does (#62).  Separate bytearrays because the
    # packets are modified in place.
    "TYPE2_APP" : {
        "turn_on_bytes"  : bytearray.fromhex("05 54 55 52 4E 01 00 00 00 00 00 00 00 00 00 00"),
        "turn_off_bytes" : bytearray.fromhex("05 54 55 52 4E 00 00 00 00 00 00 00 00 00 00 00"),
        "rgb_bytes" :      bytearray.fromhex("0F 53 47 4C 53 00 01 64 32 00 00 00 00 00 00 64"),
        "red_offset" :     9,
        "green_offset" :   10,
        "blue_offset" :    11,
        "effects_bytes" :  bytearray.fromhex("0A 4D 55 4C 54 08 00 64 50 07 32 00 00 00 00 00"),
        "effect_offset" :  5,
    }
}

# Bluetooth local name prefixes of supported controllers.  Keep in sync with
# the "bluetooth" matchers in manifest.json (HA reads those for discovery).
#   - issue #51: ULK-xxxxxx is a 2 m x 2 m LED curtain using the iDeal LED app
NAME_PREFIXES = ("ISP-", "IDL-", "ULK-")

# Model (the last part of the firmware string) -> command type.
#   - issue #51: R002-11 (firmware TR2312R002-11, the ULK- curtain) is TYPE1
#   - issue #62: R002-4 (firmware TR2212R002-4, ISP- pixel strips) is TYPE2.
#     The app's capture shows the strip acking MULT and SGLS (MULTOK, SGLSOK).
COMMAND_LOOKUP = {
    "TYPE1" : ['R002-11', 'R002-15', 'R003-01', 'R004-01', 'R005-03'],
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
# firmware string and picks the device family from the advert instead:
# company id 0x5254 ("TR"), data starting 00 61, then a device type byte
# (0x0d = the 20x20 "curtain" Christmas tree, which speaks TYPE1).
# REPORT ONLY for now: this is surfaced on the device page and in diagnostics
# to collect data from more devices, and does NOT affect TYPE1/TYPE2 choice.
ADVERT_COMPANY_ID = 0x5254
ADVERT_DATA_PREFIX = bytes([0x00, 0x61])
ADVERT_DEVICE_TYPE_INDEX = 2  # index into the data *after* the company id

# Candidate advert device type -> command type mapping, built from user
# reports.  SHADOW MODE: this is only compared against the firmware based
# choice and the result is logged / put in diagnostics, so we can see whether
# an advert based choice would have been right.  It does NOT change which
# command set is used.  Only add types that a user has confirmed working.
#   - issue #48: 0x0d, 20x20 "curtain" Christmas tree, TYPE1
#   - issue #51: 0x18, ULK- 2 m x 2 m curtain (TR2312R002-11), TYPE1
#   - 0x10, ISP- strip (TR2211R005-01) and ISP- curtain (TR2309R012-01),
#     both TYPE2, tested on the maintainer's own devices
#   - issue #57: 0x10, ISP- 50 bulb garland (TR2309R012-01), TYPE2
ADVERT_TYPE_LOOKUP = {
    0x0D : "TYPE1",
    0x10 : "TYPE2",
    0x18 : "TYPE1",
}
