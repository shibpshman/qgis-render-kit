"""Pixel arithmetic and the two review pictures the suite draws: the contact sheet and the diff strip.

The arithmetic works on numpy arrays, so it is tested without QGIS. The drawing uses Qt and the tokens in
render_kit.style: tiles get a neatline like a map sheet, a blank verdict is printed in road red, and changed
pixels are overprinted in revision purple on a faded copy of the new render.
"""

import numpy as np

from render_kit.style import FONT_FAMILY, TOKENS, rgb

PIXEL_DELTA = 24  # a channel must move more than this (of 255) for the pixel to count as changed


# ---- arithmetic -------------------------------------------------------------------------------------------
def changed_mask(a, b, delta=PIXEL_DELTA):
    """Boolean HxW mask of pixels whose largest RGB channel difference exceeds delta. Sizes must match."""
    if a.shape != b.shape:
        raise ValueError(f"image sizes differ: {a.shape} vs {b.shape}")
    return np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=2) > delta


def changed_fraction(a, b, delta=PIXEL_DELTA):
    """Share of pixels that changed; 1.0 when the sizes differ (a resized render is a change)."""
    if a.shape != b.shape:
        return 1.0
    return float(changed_mask(a, b, delta).mean())


def inked(a, background=TOKENS["paper"]):
    """Number of pixels that differ from the background color: zero means the layer drew nothing."""
    return int(np.count_nonzero(np.any(a != np.array(rgb(background), dtype=np.uint8), axis=2)))


def to_array(img):
    """QImage to an HxWx3 uint8 RGB array (copies, so the QImage can be freed)."""
    from qgis.PyQt.QtGui import QImage
    img = img.convertToFormat(QImage.Format_RGB888)
    ptr = img.constBits()
    ptr.setsize(img.sizeInBytes())
    rows = np.frombuffer(bytes(ptr), dtype=np.uint8).reshape(img.height(), img.bytesPerLine())
    return rows[:, :img.width() * 3].reshape(img.height(), img.width(), 3).copy()


def to_image(a):
    from qgis.PyQt.QtGui import QImage
    h, w, _ = a.shape
    buf = np.ascontiguousarray(a).tobytes()
    return QImage(buf, w, h, w * 3, QImage.Format_RGB888).copy()  # copy: Qt must own its buffer


def overprint(run, mask, fade=0.65):
    """The new render faded toward paper, with changed pixels in revision purple."""
    paper = np.array(rgb(TOKENS["paper"]), dtype=np.float32)
    out = (run.astype(np.float32) * (1 - fade) + paper * fade).astype(np.uint8)
    out[mask] = rgb(TOKENS["revision"])
    return out


# ---- drawing -----------------------------------------------------------------------------------------------
def font(px, weight="regular", italic=False):
    from qgis.PyQt.QtGui import QFont
    f = QFont(FONT_FAMILY)
    f.setPixelSize(int(px))
    f.setWeight({"regular": QFont.Normal, "semibold": QFont.DemiBold, "bold": QFont.Bold}[weight])
    f.setItalic(italic)
    f.setStyleStrategy(QFont.PreferAntialias)
    return f


def painter(img):
    from qgis.PyQt.QtGui import QPainter
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    return p


def blank_page(w, h):
    from qgis.PyQt.QtGui import QColor, QImage
    img = QImage(int(w), int(h), QImage.Format_RGB32)
    img.fill(QColor(TOKENS["paper"]))
    return img


def neatline(p, x, y, w, h, width=2):
    from qgis.PyQt.QtCore import QRectF, Qt
    from qgis.PyQt.QtGui import QColor, QPen
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(TOKENS["ink"]), width))
    p.drawRect(QRectF(x, y, w, h))


def text(p, x, y, w, h, s, f, color="ink", align=None):
    from qgis.PyQt.QtCore import QRectF, Qt
    from qgis.PyQt.QtGui import QColor
    p.setFont(f)
    p.setPen(QColor(TOKENS[color]))
    p.drawText(QRectF(x, y, w, h), align if align is not None else (Qt.AlignLeft | Qt.AlignVCenter), s)


def contact_sheet(tiles, path, heading, cols=None, scale=2):
    """tiles: list of (QImage, caption, verdict, ok). One tile per layer, neatline round each, caption under."""
    from qgis.PyQt.QtCore import QRectF, Qt
    tw, th, gap, cap, margin, head = 320 * scale, 240 * scale, 28 * scale, 46 * scale, 40 * scale, 70 * scale
    cols = cols or max(2, min(4, round(len(tiles) ** 0.5 + 0.49)))  # near-square grid: 9 tiles as 3 by 3
    rows = (len(tiles) + cols - 1) // cols
    img = blank_page(margin * 2 + cols * tw + (cols - 1) * gap, head + margin + rows * (th + cap + gap))
    p = painter(img)
    text(p, margin, margin * 0.5, img.width(), 34 * scale, heading, font(24 * scale, "semibold"))
    for i, (tile, caption, verdict, ok) in enumerate(tiles):
        x = margin + (i % cols) * (tw + gap)
        y = head + margin * 0.5 + (i // cols) * (th + cap + gap)
        p.drawImage(QRectF(x, y, tw, th), tile.scaled(tw, th, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        neatline(p, x, y, tw, th, 1.5 * scale)
        text(p, x, y + th + 4 * scale, tw * 0.7, 20 * scale, caption, font(13 * scale, "semibold"))
        text(p, x + tw * 0.7, y + th + 4 * scale, tw * 0.3, 20 * scale, verdict,
             font(13 * scale, "semibold"), "ink" if ok else "road_red", Qt.AlignRight | Qt.AlignVCenter)
    p.end()
    img.save(str(path))


def diff_strip(base, run, path, title, fraction, tolerance, scale=2):
    """Baseline, this run, and the change overprinted in revision purple, side by side."""
    from qgis.PyQt.QtCore import QRectF, Qt
    a, b = to_array(base), to_array(run)
    panels = [(base, "Baseline"), (run, "This run"), (to_image(overprint(b, changed_mask(a, b))),
              f"Changed pixels {100 * fraction:.1f}% (tolerance {100 * tolerance:.1f}%)")]
    pw = 520 * scale
    ph = int(pw * base.height() / base.width())
    gap, margin, head, cap = 24 * scale, 36 * scale, 64 * scale, 34 * scale
    img = blank_page(margin * 2 + 3 * pw + 2 * gap, head + ph + cap + margin)
    p = painter(img)
    text(p, margin, margin * 0.4, img.width(), 34 * scale, title, font(22 * scale, "semibold"))
    for i, (im, caption) in enumerate(panels):
        x = margin + i * (pw + gap)
        p.drawImage(QRectF(x, head, pw, ph), im.scaled(pw, ph, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
        neatline(p, x, head, pw, ph, 1.5 * scale)
        text(p, x, head + ph + 6 * scale, pw, 24 * scale, caption, font(14 * scale, "semibold"),
             "revision" if i == 2 else "ink")
    p.end()
    img.save(str(path))
