"""Shared drawing primitives in logical pixels for the illustrated Discord cards."""

from math import cos, pi, sin

from PIL import ImageDraw

SCALE = 3
PAPER = "#FFF2D7"


class Canvas:
    def __init__(self, image):
        self.image = image
        self.d = ImageDraw.Draw(image)

    @staticmethod
    def _xy(points):
        return [(round(x * SCALE), round(y * SCALE)) for x, y in points]

    def line(self, color, *points, width=1):
        self.d.line(self._xy(points), color, width=max(1, round(width * SCALE)), joint="curve")

    def poly(self, color, *points):
        self.d.polygon(self._xy(points), color)

    def box(self, color, x, y, w, h):
        self.d.rectangle(self._xy(((x, y), (x + w, y + h))), color)

    def oval(self, color, x, y, rx, ry, *, outline=False):
        self.d.ellipse(self._xy(((x-rx, y-ry), (x+rx, y+ry))),
                       fill=None if outline else color, outline=color if outline else None, width=SCALE)

    def star(self, x, y, size, color=PAPER):
        self.poly(color, *((x + cos(i*pi/4)*size*r, y + sin(i*pi/4)*size*r)
                           for i, r in enumerate((1, .27)*4)))
