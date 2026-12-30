# The ideal LED+ app's protocols (com.winkison.ledlight 3.1.7)

What the official app sends, read from its decompiled code, and what the
integration does with it.

There are two apps, and they are one codebase.  The original iDeal LED app
(`com.tech.idealled`, latest 3.0.4 from February 2025, now gone from Google
Play) was renamed to ideal LED+ (`com.winkison.ledlight`, 3.1.7):
`com.tech.idealled` became `com.winkison.ledlight`, `com.tech.smartlights`
became `com.winkison.smartlights` and `com.heaton.baselib` became
`com.winkison.baselib`.  With the package names lined up, every protocol
packet and call site is the same in 3.0.4 and 3.1.7 (SGLS, MULT, the colour
list and its acks, TURN, LEDON/COLO/LIGHT/SPEED/EFF, the advert mapping).
iDeal LED 2.6.6 (August 2023) builds the same packets.  It differs in two
ways.  It sends an unknown advert type to the curtain (TYPE1) screen, where
the later apps use TYPE2.  Its DIY screen starts at 25% brightness, which is
where the `0x1F` colours in `bt_snoop/clear/rgb_rgb_values_clear.txt` come
from.  The integration only uses the advert for the types in its table and
falls back to the firmware string otherwise, so that default doesn't affect
it.  Sections 0 to 7 were written for #62 (TYPE2, the
R002-4 strip); section 8 adds TYPE1, and section 9 lists what this changed
in 0.0.14.  Captures that back this up are in `bt_snoop/clear/`.


APK: APKPure `d.apkpure.com/b/APK/com.winkison.ledlight?version=latest`, versionName 3.1.7 (Play listing title "ideal LED+").
Plain APK (not a split bundle), native Java/Kotlin, not obfuscated. Decompiled with jadx 1.5.7.
Paths below are relative to the jadx output `sources/` directory.

Decompiler note: jadx renders some ASCII bytes as fastjson constants. Resolved values:
`BC_INT32_SHORT_ZERO`=68 'D', `BC_INT32_SHORT_MAX`=71 'G', `BC_INT32`=72 'H', `BC_STR_ASCII_FIX_4`=77 'M', `BC_STR_ASCII_FIX_5`=78 'N', `BC_OBJECT_END`=0xA5.

## 0. Which code drives an R002-4 strip

The app is several products glued together. The captured R002-4 packets match the
`com.winkison.smartlights` module byte for byte (SGLS length 0x0F, `[7]=0x64`, MULT length 0x0A).
That module is opened for **productType 3 and 4** (`ledlight/ui/home/HomeDeviceListActivity.bindListener`,
cases 3/4 -> `smartlights.ui.main.ControlActivity`).

productType comes from the **advert**, not the firmware string
(`baselib/ble/BleManager.setDevieType`, `baselib/ble/BleConfig`). Manufacturer data AD record,
`bArr2[0]=0xFF`, then `54 52 00 61` ("TR", 00 61), then:

| AD offset | getter | meaning |
|---|---|---|
| 5 | `getDeviceType` | advert type -> productType table below |
| 6 | `getDeviceGroupId` | group id |
| 7 | `getDeviceId` | "deviceId"/vendor id |
| 8 | `isReverse` | `!= 0` = reversed |
| 9 | `isNewDevice` (>=1), `isNewDeviceRhythm` (==2) | feature flags |
| 10 | `getPid` | pid |
| 11..12 | | LED count, big-endian (when the flag at 9 is set; see section 10) |
| 13..14 | `getLampNum` | LEDs per segment, big-endian (an earlier note here said little-endian pixel count) |

(AD offset 5 = data index 2 after the company id, matching `ADVERT_DEVICE_TYPE_INDEX`.)
Quirk: the "TR" match loop returns after checking only the first byte, so anything starting 0x54 matches.

Because of that quirk the app also accepts adverts whose data is `00 56 <type>` rather than `00 61 <type>`,
and still reads the device type from AD offset 5.  Issue #86 reported one: an `MT-xxxxxx` Koopower tree sold
with the "Magical LED" app (`com.pinkysinyeeho.magicalled`), advertising
`54 52 00 56 03`.  Device type 3 is in the "set only deviceType" range below, so it leaves productType at its
default, and the default product (0, the tree) is a `ledlight` product, i.e. TYPE1.  That matches the
hardware: on that tree `LEDON`/`LEDOFF`, `COLO` and `LIGHT` all work, while the TYPE2 commands do nothing.
The integration reads this as the "MT" advert format and keeps its device type numbering separate from the
`00 61` one, since nothing says the two agree.

derDaywalker then decompiled that APK and read the commands out of its `Agreement` class (#86).  The framing,
the key and the characteristic are the usual ones, and so are `LEDON`/`LEDOFF`, `COLO`, `LIGHT` and `SPEED`.
The effects are not: one byte, not TYPE1's colour frames, which is why `EFF` did nothing on this tree.

| command | bytes (pre-encryption) | state |
|---|---|---|
| effect | `05 'EFFE' n`, n 1-5: Blink, Hot Wheels, Meteor, Chase, Explosion | confirmed on the tree |
| speed | `06 'SPEED' v` | confirmed on the tree |
| brightness | `06 'LIGHT' v` | confirmed on the tree |
| animation | `05 'ANIM' n`, n 1-25, brightness but no speed | confirmed on the tree |
| colour | `07 'COLO' G R B` | confirmed on the tree |
| preset picture | `05 'IMAG' n`, n 1-25, then 40 ms later `05 'MODE' m` | confirmed on the tree |
| mode | `05 'MODE' m`, m 1-6: static, blink, left, right, up, down | confirmed on the tree |

`IMAG` on its own shows nothing: the picture appears only once `MODE` follows it (`ImageFragment.sendImageData`).
`MODE` is the same command, with the same six values, that ends a TYPE1 picture upload (section 10), so a
preset picture and a painted one move by the same setting, and the integration drives both from the paint
motion rather than keeping a second one.  `MODE` 7 ("snow") is in the app's code, is never offered by its own
screens, and does nothing on this tree.

Pixel painting needs no new commands here: the upload is the TYPE1 one (`DATS`, frames, `DATCP`, `MODE`),
and only the grid differs.  The 0x03 tree is 20 strips of 26 LEDs, measured by its owner; nothing in the
advert or the protocol reports a grid, and no command reads the LED count back, so other MT device types
keep the default 20 x 20 until somebody measures one.

The integration sends `EFFE`, `ANIM` and `IMAG` for a light on an MT advert (`EFFECTS_MT`,
`ANIMATIONS_MT`, `IMAGES_MT`).  The app's text and icon entry is not implemented.

advert type -> (deviceType, productType):
1..12 set only deviceType (2038, 2032, 2026, 1116, 1318, 1619, -, 1001, 501, 3010, 2010, 1010), productType left as-is;
13 -> (2020, **0** Christmas tree, TreeControlActivity);
14 -> (2020, **1** curtain, CurtainControlActivity, OTA file `TR2110R002-13`);
15 -> (25, **2** light strip/25-lamp, LightStripActivity);
16 **and any unknown value** -> (100, **3** "smart light", smartlights);
17 -> (400, **4**, smartlights);
18 -> (1818, 5 ice bar); 19 -> (1919, 6 railings); 20 -> (1818, 7 RGB);
21/22/23 -> (8040/1000/1010, 8/9/10 "AB" lights, ABActivity, ui8_4);
24 -> (1616, 11, or 16 if deviceId==54 && pid==1); 25 -> 12; 26 -> 13; 27 -> 14; 28 -> (2020, 15); 11..16 -> CurtainControlActivity.

Products 0/1/11-16 use `ledlight/ble/BleProtocol` + `Agreement` (the TYPE1 family: LEDON/COLO/LIGHT/EFF...).
Products 3/4 use `smartlights/ble/BleProtocol` (TYPE2). "R002" is a firmware project number reused across
products (curtain `TR2110R002-13`, smart light `TR2309R002-02`), so the model string alone cannot pick the
command set. The firmware string is only used for OTA lookup (`JLOTA.gotoUpDataUI`: project_no = text before '-',
version = text after).

Encryption, UUIDs: `baselib/ble/BleManager` (service fff0, write ...9600, notify ...9601, write2 ...960a,
write3 ...960b, read-version ...9602). `smartlights/data/Agreement.getEncryptData` = in-place AES of the 16 bytes.
`write()`=9600, `writeBy2()`=960a (plaintext, colour frames), `writeBy3()`=960b (music rhythm).

## 1. MULT and SGLS layout (read directly from code)

### SGLS (styles 0-9) - `smartlights/ble/BleProtocol.sendSingleColor(LightsColor)`
```java
byte[] bArr = {15, 'S','G','L','S', (byte) modelIndex, (byte) (!zIsReverseState), 100,
               (byte) speed, r1, g1, b1, r2, g2, b2, (byte) saturation};
// colours: ColorConverter.calculationByColour(color, saturation) = each channel * saturation/100 (truncated)
```
| byte | meaning |
|---|---|
| 0 | 0x0F length |
| 1-4 | "SGLS" |
| 5 | style index 0..9 |
| 6 | direction: `!reverseState`. Default `reverseState=true` (`LightColorCore.setLightsColorById`) so default byte is **0**; the app's "reverse" button (`ColorFragment.reversionMove`) flips it to 1. Inverted once more for sceneType 12 (firecrackers) + style 0. |
| 7 | constant 100 (0x64), never varies in any caller |
| 8 | speed 0..100 (`LightSpeedDialog` sb_speed max=100) |
| 9-11 | colour1 RGB, pre-scaled by brightness % |
| 12-14 | colour2 RGB, pre-scaled. If only one colour, colour2 = colour1 |
| 15 | brightness % ("saturation" in code), 5..100 (sb_light max=95, value = progress+5) |

Your hypothesis is right; [6] = direction, [7] = fixed 100.

### MULT (effects) - `smartlights/data/MutilColorAgreement.sendMutilColor`
```java
byte[] bArr = {10, 'M','U','L','T', (byte)(modelIndex - 10), (byte)(!zIsReverseState), 100,
               (byte) speed, (byte) colorsArr.size(), (byte) saturation, 0,0,0,0,0};
```
| byte | meaning |
|---|---|
| 5 | effect id = UI index - 10, i.e. **0..9** |
| 6 | direction, same rule as SGLS (default 0) |
| 7 | constant 100 |
| 8 | speed 0..100 |
| 9 | number of colours in the list (not fixed 7) |
| 10 | brightness % 5..100 |

Capture `0A MULT 07 00 64 50 07 32` = effect 7, forward, speed 80, 7 colours, 50%. Confirmed.

Unused variant in the same file: `BleProtocol.sendMutilColor` builds a 14-byte MULT with two inline colours
(`{14,'MULT',idx,rev,sat,speed,r1,g1,b1,r2,g2,b2,0}`), no callers found.

## 2. Colour-list packet (read directly)

`MutilColorAgreement`: colour data = 3 bytes per colour, each channel `calculationByColour(channel, saturation)`
(channel * brightness/100, truncated; the code passes a single channel int into a colour function but the low
byte works out to the scaled value). Capture `7f 00 00 / 7f 51 00 / ...` = default red, orange #ffa200,
yellow, green, blue, magenta, white at 50%. Exact match.

It is a **handshake**, not a blind write:
1. Write encrypted MULT to 9600. Store colour bytes.
2. Wait for notify "MULTOK" (`parseDataMultOk`: bytes 1..6 = "MULTOK", after decrypt).
3. Build frames (`getSendData`): chunk size = **96 if `bleDevice.isMtuStatus()` (MTU >= 100) else 18**.
   Each frame is `new byte[chunk + 2]` (98 or 20 bytes, zero-padded):
   `frame[0] = data_bytes_in_this_frame + 1` (counts the index byte), `frame[1] = frame index (0-based)`, then data.
   So 7 colours = 21 bytes -> `0x16 0x00 <21 bytes> <zero pad to 98>`. That is why it is 0x16 and 98 bytes.
4. Send frame 0 to **960a unencrypted** (`writeBy2`). On each notify "MULTREOK" send the next frame.
5. Device replies "MULTCPOK" when done; "ERROR" aborts.

Max colours: the effect editor (`SceneActivity.initColorListUI`) only offers an "add" slot while `< 7` colours,
so **7 max** in the UI. Firmware buffer limit unknown. Values 0..255 per channel, already brightness-scaled.

Fix for the integration: length byte = 3*n + 1, add index byte, pad to 98 (or 20-byte frames of 18 data bytes if
MTU < 100, e.g. some ESPHome proxies), and ideally wait for MULTOK before sending, MULTREOK between frames.

## 3. Protocol selection per device

See section 0. Selection is by **advert type byte**, never by firmware string. For productType 3 only, the
effect UI index is remapped before sending (`MutilColorAgreement.sendMutilColor`):
UI 10,11,12 -> 17,18,19 (MULT 7,8,9); UI 13..19 -> 10..16 (MULT 0..6). So the effect order differs between
type-3 and type-4 adverts, but the MULT id set is 0..9 for both. Style 0 and 1 default colours also differ for
type 3 (`LightColorCore.setLightsColorById(..., productType)`).

Model strings found anywhere: OTA files `TR2107R012-4` (tree), `TR2110R002-13` (curtain), `TR2202R001-10`
(25-lamp strip), `TR2309R002-02` (smart light vendor 38 pid 1, or bug-fix list), `TR2206R010-3` (vendor 3),
`TR2208R009-04` (vendor 6 pid 5), `TR2210R004-08` (vendor 0 pid 16), `TR2207R011-4` (vendor 2 pid 5),
`TR2203R006-13` (default smart light). JieLi target-info fallbacks in `JLOTA.checkOTA`: `TR2110R002-13`,
`TR2304R005-1`, `TR2209R005-1`, `TR2212R003-3`. No literal `TR2212R002-4` anywhere.

## 4. Effects per model

smartlights shows 20 tiles (`SceneActivity.getListData`: `while (i < 20)`): 0-9 SGLS styles, 10-19 MULT 0-9.
**The app never sends MULT ids >= 10.** The integration's `EFFECT_MAP` sends 1..10, so "Effect 10" sends MULT
id 10, which is out of range: very likely the freeze/turn-off case (inferred, needs a device test). MULT 0 is
never sent by the integration. No per-model invalid-id table exists in the app beyond the type-3 reorder.
(Also: `if effect_id > 11: effect = 11` in `set_effect` assigns the wrong variable.)

Effect names: none. Tiles are animated previews only (`smartlights/ui/view/LightsView.loadAnim`), so the app
has no text names for styles or effects.

## 5. The 10 SGLS styles

Index 0..9 = `modelIndex`, no names in code or strings. Default colours (`LightColorCore.setLightsColorById`):
style 0: one colour (type 3: red only; others red+white); style 1: two colours (type 3: green+blue; others
red+white); styles 2+: two colours (red+white, style 3 type 3 = magenta+black). So every style is a
two-colour pattern; "solid" is style 0 with colour2 = colour1. Two-colour mode = bytes 12-14 differ from 9-11.

## 6. AE00/AE01/AE02 handshake: JieLi OTA, not required for control

Service 0000ae00 (write ae01, notify ae02) = `UUID_OTA_*` in `BleManager`. On every `onReady` the app calls
`startOTA()` -> `JLOTA.checkOTA` (JieLi `jl_bt_ota` SDK). The writes are JieLi RCSP auth
(`com/jieli/jl_bt_ota/impl/RcspAuth`): `00 + 16 random` (challenge, native `getRandomAuthData`),
`01 + 16` (encrypted answer, native `getEncryptedAuthData`), `02 70 61 73 73` = `getAuthOkData()` "pass".
Then `FE DC BA C0 03 ... EF` = RCSP command `CMD_GET_TARGET_INFO` (3) to read firmware version for the OTA
server check (and forced-upgrade detection). Nothing in the LED command path depends on it. Safe to skip
(high confidence); sending it only risks poking the bootloader/OTA logic.

## 7. Other commands (smartlights/ble/BleProtocol unless noted)

| command | bytes (pre-encryption) |
|---|---|
| TURN | `05 'TURN' on(1/0)` |
| LIGHT (brightness only) | `06 'LIGHT' pct`: defined, but nothing in smartlights calls it |
| SPEED (speed only) | `06 'SPEED' 0..100`: defined, but nothing in smartlights calls it |
| VE | `03 'VE' 00` = PCB version, `03 'VE' 01` = firmware version |
| DIRECT | `07 'DIRECT' reverse(1/0)` (direction only) |
| MOVE | `04 'MOVE'` (locate/blink device) |
| DEN | `04 'DEN' 0/1` enter DIY/graffiti mode |
| DSTOP | `05 'DSTOP' n` exit graffiti |
| DOOD (per pixel) | `0D 'DOOD' mode idx_hi idx_lo rgbMode speed r g b diyLight` (rgb * alpha) |
| DOOT / DOOTCP | graffiti bulk start / complete (acks DOOTOK, DOOTREOK) |
| LAMPT | `06 'LAMPT' a b c` LED chip type |
| LAMPN | `09 'LAMPN' n1_hi n1_lo n2_hi n2_lo` pixel count |
| CONNECT | `0E 'CONNECT' ...` multi-device ordering |
| TIME / SCHD | clock set, timer on/off |
| MIC / STOPR / RSTOPR | mic rhythm on/off |
| rhythm level | `02 mode level` on 960b (writeBy3) |
| CHECKLINE / CONFIRM | RGB wire-order calibration |

AB lights (product 8-10, `ledlight/ui8_4/EffectRgb84Activity.setSGLS`) use a short `05 'SGLS' item` then
SPEED then LIGHT 300 ms apart. The 25-lamp strip (product 2, `ledlight/ble/LightStripBleSendData`) uses
`09 'SGLS'/'MULT' idx rev 100 speed ncolours` with the same framed colour data (acks SGLSOK/MULTOK).


Note on LIGHT and SPEED for TYPE2: `smartlights/ble/BleProtocol.sendLight` and
`sendSpeed` exist, but no smartlights screen calls them.  Brightness and speed
always travel inside SGLS ([8] speed, [15] brightness) or MULT ([8] speed,
[10] brightness), so the integration resends whichever one is showing.

## 8. TYPE1: the ledlight protocol (trees and curtains)

Advert types 0x0d (tree, product 0), 0x0e (curtain, product 1) and 0x18-0x1c
(curtain variants, products 11-16) open `ledlight/ui/home/TreeControlActivity`
or `CurtainControlActivity`.  Both use `ledlight/ui/colour/ColourActivity` and
`ledlight/ui/effect/LightEffectsActivity`, which build packets in
`ledlight/core/data/Agreement`.  On/off: `ui/adatper/DeviceTypeAdapter` sends
`TURN` for products 2-4 and `LEDON`/`LEDOFF` for the rest (7, RGB, has its own).

| command | bytes (pre-encryption) | source |
|---|---|---|
| on / off | `06 'LEDON'`, `06 'LEDOFF'` | `getLightSwitch` |
| colour | `07 'COLO' G R B` at full 0-255 | `getLedColor` |
| brightness | `06 'LIGHT' v`, v 1-100 (0 is sent as 1) | `getLight`, `BleProtocol.sendLight` |
| speed | `06 'SPEED' v`, v 0-100 | `getSpeed` |
| effect frame | `0E 'EFF' mode colours (frame << 4 \| n) rgb...` | `getLedEffect` |
| mode (screens) | `05 'MODE' n` | `getContentCommand` |

The colour picker's second bar (`calculationByColour`) mixes the colour towards
white (saturation), it doesn't dim it; dimming is always `LIGHT`.

Effects (`LightEffectsActivity`): 11 tiles, `selectItemBg(view, i)` with
i = 0-7, 9, 10, 11 (8 is skipped), and `EffectAgreement.sendData` sends mode
i + 1.  So the effects are modes **1-8 and 10-12**; mode 9 is never sent.
The colours are fixed: FF0000 FF8000 FFFF00 00FF00 00FFFF 0000FF 8000FF.
`EffectAgreement.getSendData` splits them into 9 byte frames (3 colours),
the last one shorter, and sends the next frame on the ack `06 'EFF' n 'OK'`
(`parseDataReok`: bytes 1-3 'EFF', 5-6 'OK').  When the last frame is acked,
`onFinishSend` waits 60 ms, sends `LIGHT`, waits 60 ms, sends `SPEED`.

## 9. What 0.0.14 changed because of this

| Area | Up to 0.0.13.2 | 0.0.14 (as the app) |
|---|---|---|
| Choosing TYPE1/TYPE2 | firmware string only | advert type first (`ADVERT_TYPE_LOOKUP`), firmware string as fallback |
| TYPE1 colour | `COLO` scaled by brightness and `>> 3` | `COLO` full value, then `LIGHT` |
| TYPE1 effects | `LIGHT 0C` (12%), then 3 EFF frames without waiting, modes 1-10 | EFF frames one ack at a time, `LIGHT`, `SPEED`; modes 1-8, 10-12 |
| TYPE1 speed | not sent | `SPEED` then `LIGHT` |
| TYPE2 colour | `SGLS 00 00 64 50 r g b 1F 00 00 32`, 5-bit colour | `SGLS 00 00 64 speed r g b r g b pct`, 8-bit colour * pct |
| TYPE2 effects | MULT ids 1-10 (10 is never sent by the app) | MULT ids 1-9 and 0 ("Effect 10") |
| TYPE2 colour list | `15 00` + 21 bytes, blind | `16 00` + 21 bytes, padded to 98 (or 20 byte frames), after MULTOK, acks MULTREOK / MULTCPOK |
| TYPE2 styles | none | "Style 01"-"Style 10" (SGLS [5]) and the "Second colour" light |

The old TYPE2 packets are still available as the `TYPE2_LEGACY` command set.

## 10. DIY pictures (pixel painting, 0.0.15)

Read from the decompiled app (3.1.7, with the older iDeal LED apps byte-identical for all of this), then checked on hardware where noted. Commands are the usual 16 byte AES blocks to 9600 unless stated.

### 10.1 TYPE2 (smartlights `DrawFragment`, `GraffitiView`, `BleProtocol`)

| command | bytes | notes |
|---|---|---|
| DEN | `04 'DEN' 00` | enter drawing mode. **Blanks the light** (ISP-ABE09B). No ack. `DEN 01` has no caller in any app version. |
| DOOD | `0D 'DOOD' 01 pos_hi pos_lo mode speed R G B light 00 00` | one LED, position 0-based big-endian. Acked `06 'DOODOK'` (the app never reads the ack). |
| DOOD fill | `0D 'DOOD' 00 cnt_hi cnt_lo mode speed R G B light` | every LED; the position field carries the LED **count** (there is no "all" index). |
| DSTOP | `05 'DSTOP' n` | leave drawing mode: `01` keeps the drawing, `00` drops it. Length byte says 5 for 6 bytes, as the app sends it. No ack. |

- mode: 2 steady, 1 breathe, 0 flash (checked by eye). speed 1-100; the app sends 100 for steady LEDs.
- R G B are pre-scaled by the brightness slider (`alpha = slider% * 255`, truncated) and byte 13 repeats the slider value (5-100). Dimming one LED this way leaves the others alone (checked).
- The app's "empty" cell (ARGB 255,16,16,16) goes out as `00 00 00`. Erase is a DOOD with black.
- The app throttles touches to one DOOD per 60 ms and waits for nothing. ISP-ABE09B acks every DOOD even 10 ms apart, and an ack-paced paint of 30 LEDs takes 0.9 s.
- Position 0 is the controller end of every strand; a curtain's strands all show the same positions. Positions at or past the LED count are ignored.
- The app's canvas is 10 LEDs per row, serpentine, capped at 400 LEDs.

What the light does (ISP-ABE09B, TR2309R012-01, watched by eye):

1. `DEN 00` blanks everything.
2. DOODs paint; `DSTOP 01` keeps the picture, including across `TURN 00` / `TURN 01`.
3. A plain colour (`SGLS`) replaces the display, **but the controller keeps its drawing**. A later DOOD, without DEN, brings the old drawing back plus the new LED, and LEDs never painted show the SGLS colour through.
4. A black DOOD turns its LED off (it does not let the colour through).

So the integration sends `DEN 00`, every LED (black for off), `DSTOP 01` whenever the light may be showing something else, and only the changed LEDs (then `DSTOP 01`) otherwise.

LED count: the advert's data after the company id has a "new device" flag at [6] and, when it is set, the LED count at [8:10] and LEDs per segment at [10:12], both **big-endian** (AD offsets 11-12 and 13-14; this corrects section 0's "13..14 LE pixel count"). ISP-ABE09B: `00 61 10 00 06 01 02 27 00 1e 00 1e 12` = 30 and 30. Without the flag the app assumes 100 (a phone setting). `LAMPN n1_hi n1_lo n2_hi n2_lo` sets LEDs per segment and total (replies `LAMPNOK`, `LAMPNCANNOT`, `LAMPNMAX`); no command reads the count back.

Bulk upload (the app's "collections"): `04 'DOOT' n` (n = number of frames), wait `DOOTOK`, frames on 960a each acked `09 'DOOTREOK' index`, `06 'DOOTCP'`, wait `DOOTCPOK` (or `ERROR`), then `08 'DTARTCY' 01`. No DEN is needed. The data is 7 byte runs `cnt_hi cnt_lo R G B mode speed` (no brightness byte; the colour is pre-scaled), 14 per 100 byte frame in the app. The app's small-MTU path splits runs across frames and its `DOOT n` is `ceil(len / 99)` for 98 byte frames, so both look broken.

Checked on ISP-ABE09B (from calculon at MTU 23, and through HA's ESPHome proxy): frames of **whole runs** work, 2 runs (16 byte frame) at MTU 23 and 14 runs in a 100 byte frame through the proxy. A run split across two frames is dropped (the LEDs after it stay off). Each run keeps its own mode and speed, so per-LED motion survives a bulk upload, and DOODs after a bulk upload change just their LEDs. The integration sends a whole picture this way and falls back to DEN + DOOD when a light never answers DOOT.

No command reads the picture back.

### 10.2 TYPE1 (ledlight `DiyActivity`, `DiyGalleryActivity`, `DiyAgreement`, `LedView`)

The light is a fixed grid picked by the advert type: 0x0d tree, 0x0e and 0x1c curtains 20 x 20; 0x18 16 x 16; 0x19 32 x 16; 0x1a 48 x 16; 0x1b 64 x 16. The advert LED count is not used for these.

Whole picture (gallery and saved pictures; checked on hardware by the issue #48 reporter):

1. `07 'DATS' 01 len_hi len_lo` -> `DATSOK`.
2. Frames on 960a, unencrypted: `[n+1][index][n data bytes]`, n = 96 when the MTU is at least 100, else 18, zero padded to 98 or 20 bytes. Each acked `REOK`. `ERROR` ends the upload.
3. `05 'DATCP'` -> `DATCPOK`.
4. 50 ms, `05 'MODE' n`, 50 ms, `06 'SPEED' v`, 50 ms, `06 'LIGHT' v`.

Data: G, R, B per LED, column by column (`index = column * rows + row`, row 0 at the top), no gamma or brightness scaling. MODE: 1 static, 2 blink, 3 move left, 4 move right, 5 move up, 6 move down (7 snow is never offered). On the issue #48 tree, left and right came out mirrored seen from the front.

Live drawing (the editor; code only, not used by the integration): `06 'SMVEW' 01` enters drawing (and seems to blank the panel), then one encrypted 16 byte block per cell **on 960b**: `05 row col G R B`, no ack. `SMVEW 00` leaves without saving, `SMVEW 02` then `MODE n` saves.

### 10.3 TYPE1 gallery (ledlight `GalleryActivity`, `PlayMoreAnimActivity`, `AnimAgreement`, `DiyAnimAgreement`)

Checked on a 0x0e curtain, by eye; the tree (0x0d) takes the same commands.

- One built-in animation: `05 'ANIM' id`, no answer.  Ids 1-57 by the place i in the app's gallery (from 0): i + 30 for the first 28, i - 27 for the next 29.  From the 58th on the app's own screens disagree about the ids.
- A playlist the light runs by itself, also without a connection: `05 'PLAY' n` -> `PLAYOK`, the n ids in frames on 960a -> `PLAREOK`, `05 'PLACP'` -> `PLACPOK`.
- An own animation: `08 'MANY' pictures step len_hi len_lo` -> `MANYOK`, the pictures (as in 10.2) in frames on 960a, each acked `REOK`, `05 'MANCP'` -> `MANCPOK`.  step 1-10 is the time per picture in 0.1 s.  The app allows 23 pictures.  The light keeps one such animation, also without power.

An effect starts to run 1.5-2 s after it is asked for, and the last one starts again after a connection and after `LEDON`.  An upload running at that moment is acked but stored mixed with the frames of that effect, so wait 3 s first.

IDL- lights send the manufacturer data (the device type) only in the scan response: a passive scan never sees it.

### 10.4 TYPE2: several strips as one (smartlights `BleProtocol.sendCNTSort`)

`0E 'CT' mode count index num(2) leds1(2) leds2(2) leds3(2) leds4(2)`, big-endian; mode 0 joins the strips in the order of index (from 0), 1 parts them.  num is this strip's LED count.  The effects then run along the whole chain.  A picture (10.1) sent to joined strips lit only one of two, so part them first.

What the multicolour effects do (`MULT` id, seen on strips for 1-7 and 9): 1 sparkle, 2 fill from the start, 3 fill from the middle, 4 a few dots, 5 a long bar, 6 stacking, 7 running segments with tails, 9 a running gradient; from the code: 8 soft segments, 0 solid running segments.
