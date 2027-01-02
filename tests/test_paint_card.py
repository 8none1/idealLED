"""The paint card's Shift picture buttons, run in Node (skipped without it)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

CARD = (
    Path(__file__).parent.parent
    / "custom_components/ideal_led/frontend/ideal-led-paint-card.js"
)
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="needs node")

# The card with its drawing and sending stubbed out: light the LED under one
# screen cell, shift, and say which cells are lit.
SCRIPT = """
const fs = require("fs"), vm = require("vm");
const [path, input] = process.argv.slice(1);
const { grid, count, cell, shift } = JSON.parse(input);
const cards = {};
vm.runInNewContext(fs.readFileSync(path, "utf8"), {
  HTMLElement: class { attachShadow() {} }, window: {}, console,
  customElements: { define: (n, c) => { cards[n] = c; }, get: (n) => cards[n] },
});
const card = new cards["ideal-led-paint-card"]();
card._config = {};
card._ledCount = count;
card._grid = grid;
card._schedule = card._draw = () => {};
const leds = Array.from({ length: count }, (_, i) => i + 1);
const start = leds.find((led) => String(card._cellOf(led)) === String(cell));
card._pixels = new Map([[start, [0, 100, 100, "still"]]]);
card._shift(...shift);
console.log(JSON.stringify(leds.filter((led) => card._colourOf(led)).map((led) => card._cellOf(led))));
"""


def _shift(cell, shift, grid=None, count=None):
    data = {
        "grid": grid, "cell": cell, "shift": shift,
        "count": count or grid["columns"] * grid["rows"],
    }
    out = subprocess.run(
        [NODE, "-e", SCRIPT, str(CARD), json.dumps(data)],
        capture_output=True, text=True, check=True, timeout=30,
    )
    return json.loads(out.stdout)


@pytest.mark.parametrize("mirror", [False, True])
@pytest.mark.parametrize("column_major", [True, False])
@pytest.mark.parametrize(
    ("cell", "shift", "expected"),
    [
        # cells are [row, column], shifts are [columns, rows]
        ([5, 3], [-1, 0], [5, 2]),
        ([5, 3], [1, 0], [5, 4]),
        ([5, 3], [0, -1], [4, 3]),
        ([5, 3], [0, 1], [6, 3]),
        ([5, 0], [-1, 0], [5, 19]),
        ([5, 19], [1, 0], [5, 0]),
        ([0, 3], [0, -1], [25, 3]),
        ([25, 3], [0, 1], [0, 3]),
    ],
)
def test_matrix_shifts_as_seen_on_screen(cell, shift, expected, column_major, mirror):
    grid = {"columns": 20, "rows": 26, "column_major": column_major, "mirror": mirror}
    assert _shift(cell, shift, grid) == [expected]


@pytest.mark.parametrize(
    ("cell", "shift", "expected"),
    [
        ([0, 3], [1, 0], [0, 4]),
        ([0, 3], [-1, 0], [0, 2]),
        ([0, 0], [-1, 0], [0, 9]),  # LED 1 wraps to the last LED
    ],
)
def test_strip_shifts_along_the_wire(cell, shift, expected):
    assert _shift(cell, shift, count=10) == [expected]
