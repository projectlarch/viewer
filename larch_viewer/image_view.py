"""Shows a texture, rotated and cropped, and lets the user drag a crop selection.

Edits are only state: a crop rectangle in the pixels of the original image, and
a number of clockwise quarter turns applied after it. Pixels are touched in
render_edited(), when saving.
"""

from gi.repository import Gdk, GdkPixbuf, GObject, Graphene, Gsk, Gtk

HANDLE = 20  # how close to an edge a drag grabs it
MIN_SELECTION = 32  # smallest selection, in widget pixels
CROP_MARGIN = 24
CROP_MARGIN_BOTTOM = 84  # room for the controls below the photo

PIXBUF_TURNS = {
    1: GdkPixbuf.PixbufRotation.CLOCKWISE,
    2: GdkPixbuf.PixbufRotation.UPSIDEDOWN,
    3: GdkPixbuf.PixbufRotation.COUNTERCLOCKWISE,
}

CURSORS = {
    "l": "ew-resize", "r": "ew-resize", "t": "ns-resize", "b": "ns-resize",
    "lt": "nwse-resize", "rb": "nwse-resize", "rt": "nesw-resize", "lb": "nesw-resize",
    "move": "move",
}


def to_source(u, v, turns):
    """Map a point of the rotated image to the unrotated one (both 0..1)."""
    return ((u, v), (v, 1 - u), (1 - u, 1 - v), (1 - v, u))[turns]


def crop_rect(crop, turns, selection):
    """The part of `crop` that `selection` (0..1, as displayed) covers, in whole pixels."""
    x, y, w, h = crop
    ax, ay = to_source(selection[0], selection[1], turns)
    bx, by = to_source(selection[2], selection[3], turns)
    left, right = sorted((round(ax * w), round(bx * w)))
    top, bottom = sorted((round(ay * h), round(by * h)))
    left, top = min(left, w - 1), min(top, h - 1)
    return x + left, y + top, max(1, right - left), max(1, bottom - top)


def render_edited(texture, crop, turns):
    """The edited image as a pixbuf. Safe to call from a thread."""
    downloader = Gdk.TextureDownloader.new(texture)
    downloader.set_format(Gdk.MemoryFormat.R8G8B8A8)
    data, stride = downloader.download_bytes()
    pixbuf = GdkPixbuf.Pixbuf.new_from_bytes(
        data, GdkPixbuf.Colorspace.RGB, True, 8,
        texture.get_width(), texture.get_height(), stride)
    pixbuf = pixbuf.new_subpixbuf(*crop)
    return pixbuf.rotate_simple(PIXBUF_TURNS[turns]) if turns else pixbuf


def _rgba(text):
    color = Gdk.RGBA()
    color.parse(text)
    return color


def _rect(x, y, w, h):
    return Graphene.Rect().init(x, y, w, h)


class ImageView(Gtk.Widget):
    __gtype_name__ = "ViewerImageView"
    __gsignals__ = {"edited": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self):
        super().__init__(hexpand=True, vexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self.texture = None
        self.crop = None
        self.turns = 0
        self.saved_turns = 0  # how many of them the file already has
        self.selection = None  # x0, y0, x1, y1 in 0..1 of the displayed image
        self._drag = None

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        self.add_controller(drag)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        self.add_controller(motion)

    # --- state

    def set_texture(self, texture):
        """Show a new image, without edits."""
        self.texture = texture
        self.crop = (0, 0, texture.get_width(), texture.get_height()) if texture else None
        self.turns = self.saved_turns = 0
        self.stop_crop()
        self.emit("edited")

    def set_frame(self, texture):
        """Show the next frame of the same animation; edits stay."""
        self.texture = texture
        self.queue_draw()

    @property
    def is_edited(self):
        return self.texture is not None and (
            self.turns != self.saved_turns
            or self.crop != (0, 0, self.texture.get_width(), self.texture.get_height()))

    def rotate(self, turns):
        self.turns = (self.turns + turns) % 4
        self.queue_draw()
        self.emit("edited")

    def mark_saved(self, turns):
        """The file was turned too (or, with the opposite number, was not after all)."""
        self.saved_turns = (self.saved_turns + turns) % 4
        self.emit("edited")

    def start_crop(self):
        self.selection = (0.0, 0.0, 1.0, 1.0)
        self.queue_draw()

    def stop_crop(self):
        self.selection = None
        self._drag = None
        self.set_cursor(None)
        self.queue_draw()

    def apply_crop(self):
        self.crop = crop_rect(self.crop, self.turns, self.selection)
        self.stop_crop()
        self.emit("edited")

    # --- geometry

    def _image_box(self):
        """Where the displayed image is: x, y, width, height, scale."""
        width, height = self.get_width(), self.get_height()
        left = top = 0
        if self.selection:
            left = top = CROP_MARGIN
            width = max(1, width - 2 * CROP_MARGIN)
            height = max(1, height - CROP_MARGIN - CROP_MARGIN_BOTTOM)
        _x, _y, w, h = self.crop
        if self.turns % 2:
            w, h = h, w
        native = self.get_native()
        surface = native.get_surface() if native else None
        largest = 1 / surface.get_scale() if surface else 1  # never above 100 %
        scale = min(width / w, height / h, largest)
        return (left + (width - w * scale) / 2, top + (height - h * scale) / 2,
                w * scale, h * scale, scale)

    def _selection_box(self):
        x, y, w, h, _scale = self._image_box()
        x0, y0, x1, y1 = self.selection
        return x + x0 * w, y + y0 * h, x + x1 * w, y + y1 * h

    def _hit(self, px, py):
        """What a drag from this point changes: edges ("l", "rt", ...), "move" or None."""
        x0, y0, x1, y1 = self._selection_box()
        if not (x0 - HANDLE <= px <= x1 + HANDLE and y0 - HANDLE <= py <= y1 + HANDLE):
            return None
        edges = ""
        if min(abs(px - x0), abs(px - x1)) <= HANDLE:
            edges += "l" if abs(px - x0) < abs(px - x1) else "r"
        if min(abs(py - y0), abs(py - y1)) <= HANDLE:
            edges += "t" if abs(py - y0) < abs(py - y1) else "b"
        return edges or "move"

    # --- input

    def _on_motion(self, _controller, x, y):
        if self.selection and not self._drag:
            self.set_cursor_from_name(CURSORS.get(self._hit(x, y)))

    def _on_drag_begin(self, gesture, x, y):
        hit = self._hit(x, y) if self.selection else None
        if hit is None:
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
        self._drag = (hit, self.selection)

    def _on_drag_update(self, _gesture, dx, dy):
        if not self._drag or not self.selection:
            return
        hit, (x0, y0, x1, y1) = self._drag
        _x, _y, w, h, _scale = self._image_box()
        dx, dy = dx / w, dy / h
        if hit == "move":
            dx = min(max(dx, -x0), 1 - x1)
            dy = min(max(dy, -y0), 1 - y1)
            x0, y0, x1, y1 = x0 + dx, y0 + dy, x1 + dx, y1 + dy
        else:
            # an already small selection may stay small, but not shrink further
            min_w = min(MIN_SELECTION / w, x1 - x0)
            min_h = min(MIN_SELECTION / h, y1 - y0)
            if "l" in hit:
                x0 = min(max(x0 + dx, 0), x1 - min_w)
            if "r" in hit:
                x1 = max(min(x1 + dx, 1), x0 + min_w)
            if "t" in hit:
                y0 = min(max(y0 + dy, 0), y1 - min_h)
            if "b" in hit:
                y1 = max(min(y1 + dy, 1), y0 + min_h)
        self.selection = (x0, y0, x1, y1)
        self.queue_draw()

    # --- drawing

    def do_measure(self, _orientation, _for_size):
        return 0, 0, -1, -1

    def do_snapshot(self, snapshot):
        if self.texture is None or not self.get_width() or not self.get_height():
            return
        x, y, w, h, scale = self._image_box()
        cx, cy, cw, ch = self.crop
        snapshot.save()
        snapshot.translate(Graphene.Point().init(x + w / 2, y + h / 2))
        snapshot.rotate(90 * self.turns)
        snapshot.scale(scale, scale)
        snapshot.push_clip(_rect(-cw / 2, -ch / 2, cw, ch))
        snapshot.append_scaled_texture(
            self.texture, Gsk.ScalingFilter.TRILINEAR,
            _rect(-cw / 2 - cx, -ch / 2 - cy,
                  self.texture.get_width(), self.texture.get_height()))
        snapshot.pop()
        snapshot.restore()
        if self.selection:
            self._snapshot_selection(snapshot, x, y, w, h)

    def _snapshot_selection(self, snapshot, x, y, w, h):
        x0, y0, x1, y1 = self._selection_box()
        shade, white = _rgba("rgba(0,0,0,0.55)"), _rgba("white")
        line = _rgba("rgba(255,255,255,0.4)")
        for box in ((x, y, w, y0 - y), (x, y1, w, y + h - y1),
                    (x, y0, x0 - x, y1 - y0), (x1, y0, x + w - x1, y1 - y0)):
            if box[2] > 0 and box[3] > 0:
                snapshot.append_color(shade, _rect(*box))
        for i in (1, 2):  # rule of thirds
            snapshot.append_color(line, _rect(x0 + (x1 - x0) * i / 3, y0, 1, y1 - y0))
            snapshot.append_color(line, _rect(x0, y0 + (y1 - y0) * i / 3, x1 - x0, 1))
        frame = Gsk.RoundedRect()
        frame.init_from_rect(_rect(x0 - 1, y0 - 1, x1 - x0 + 2, y1 - y0 + 2), 0)
        snapshot.append_border(frame, [1] * 4, [white] * 4)
        size = 18
        for hx, sx in ((x0 - 3, 1), (x1 + 3, -1)):
            for hy, sy in ((y0 - 3, 1), (y1 + 3, -1)):
                snapshot.append_color(
                    white, _rect(min(hx, hx + sx * size), min(hy, hy + sy * 3), size, 3))
                snapshot.append_color(
                    white, _rect(min(hx, hx + sx * 3), min(hy, hy + sy * size), 3, size))
