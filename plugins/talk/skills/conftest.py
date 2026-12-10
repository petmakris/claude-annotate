"""Test setup every skill's suite shares."""
import os

from webcompanion import testing

# The node page tests (`*.test.mjs`) import the DOM stand-in the webcompanion package carries.
os.environ.setdefault("WC_DOM_SHIM", str(testing.DOM_SHIM))

# ... and the canvas page's own scripts, which the package carries.
from webcompanion.canvas import canvas  # noqa: E402

os.environ.setdefault("WC_CANVAS_STATIC", str(canvas.STATIC))

# ... and the page files (the drawing pad, the maps' stylesheet) the package carries.
from webcompanion import shared  # noqa: E402

os.environ.setdefault("WC_SHARED_STATIC", str(shared.STATIC))
