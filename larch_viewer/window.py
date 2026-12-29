"""The window: a title bar with the menu, the photo or video, and the controls over it."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePath

from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gly, GlyGtk4, Gtk

from .folder import adjacent_media
from .image_view import ImageView, render_edited
from .print_photo import print_operation
from .rotate_file import CannotRotate, rotate_file

HIDE_AFTER = 2500  # ms without mouse movement
SKIP = 10 * 1_000_000  # µs

# file extension -> GdkPixbuf format
SAVE_FORMATS = {
    ".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".webp": "webp",
    ".avif": "avif", ".tif": "tiff", ".tiff": "tiff", ".bmp": "bmp",
}


def save_format(name):
    suffix = PurePath(name).suffix.lower()
    writable = {f.get_name() for f in GdkPixbuf.Pixbuf.get_formats() if f.is_writable()}
    kind = SAVE_FORMATS.get(suffix)
    return kind if kind in writable else None


def suggested_name(name):
    path = PurePath(name)
    return f"{path.stem} (edited){path.suffix if save_format(name) else '.png'}"


def encode(texture, crop, turns, kind):
    pixbuf = render_edited(texture, crop, turns)
    options = {"quality": "95"} if kind == "jpeg" else {}
    _ok, data = pixbuf.save_to_bufferv(kind, list(options), list(options.values()))
    return data


# One at a time and in order, for all windows. Python finishes them before it exits.
writer = ThreadPoolExecutor(max_workers=1)


class ViewerWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Viewer", default_width=960, default_height=640,
                         width_request=360, height_request=294)
        self.file = None
        self._last_file = None  # like file, but kept when it could not be opened
        self._name = ""
        self._can_rotate = True
        self._cancellable = Gio.Cancellable()
        self._stream = None
        self._seek_target = 0
        self._inhibit_cookie = 0
        self._frame_source = 0
        self._hide_source = 0
        self._pointer = None
        self._over_controls = False

        self._build()
        self._add_shortcuts()
        self.connect("close-request", self._on_close_request)

    # --- interface

    def _build(self):
        self.print_action = Gio.SimpleAction.new("print", None)
        self.print_action.connect("activate", lambda *_: self.print_photo())
        self.add_action(self.print_action)

        menu = Gio.Menu()
        print_item = Gio.MenuItem.new("Print…", "win.print")
        print_item.set_attribute_value("hidden-when", GLib.Variant("s", "action-disabled"))
        menu.append_item(print_item)
        menu.append("About Viewer", "app.about")
        header = Adw.HeaderBar(show_title=False)
        header.pack_end(Gtk.MenuButton(
            icon_name="open-menu-symbolic", menu_model=menu, primary=True, tooltip_text="Main Menu"))

        open_button = Gtk.Button(label="Open…", halign=Gtk.Align.CENTER)
        open_button.add_css_class("pill")
        open_button.add_css_class("suggested-action")
        open_button.connect("clicked", lambda *_: self.choose_file())
        self.empty_page = Adw.StatusPage(
            icon_name="image-x-generic-symbolic", title="Open a Photo or Video",
            description="Drop a file here, or choose one", child=open_button)

        self.image_view = ImageView()
        self.image_view.connect("edited", lambda *_: self._update_controls())
        self.picture = Gtk.Picture(hexpand=True, vexpand=True)

        self.stack = Gtk.Stack(focusable=True)
        self.stack.add_css_class("viewer-content")
        self.stack.add_named(self.empty_page, "empty")
        self.stack.add_named(self.image_view, "image")
        self.stack.add_named(self.picture, "video")

        # One group of buttons is visible at a time.
        self.play_button = self._button("viewer-play-symbolic", "Play", self.toggle_play)
        self.video_controls = self._group(
            self._button("viewer-back-10-symbolic", "Back 10 Seconds",
                         lambda: self.skip(-SKIP)),
            self.play_button,
            self._button("viewer-forward-10-symbolic", "Forward 10 Seconds",
                         lambda: self.skip(SKIP)))
        self.save_button = self._button("viewer-save-symbolic", "Save As", self.save)
        self.rotate_buttons = (
            self._button("viewer-rotate-left-symbolic", "Rotate Left", lambda: self.rotate(-1)),
            self._button("viewer-rotate-right-symbolic", "Rotate Right", lambda: self.rotate(1)))
        self.image_controls = self._group(
            self.rotate_buttons[0],
            self._button("viewer-crop-symbolic", "Crop", self.start_crop),
            self.rotate_buttons[1],
            self.save_button)
        self.crop_controls = self._group(
            self._button("viewer-cancel-symbolic", "Cancel", self.cancel_crop),
            self._button("viewer-apply-symbolic", "Apply Crop", self.apply_crop))

        controls = Gtk.Box()
        for css_class in ("osd", "toolbar", "viewer-controls"):
            controls.add_css_class(css_class)
        for group in (self.video_controls, self.image_controls, self.crop_controls):
            controls.append(group)
        hover = Gtk.EventControllerMotion()
        hover.connect("enter", self._on_controls_hover, True)
        hover.connect("leave", self._on_controls_hover, False)
        controls.add_controller(hover)
        self.revealer = Gtk.Revealer(
            child=controls, transition_type=Gtk.RevealerTransitionType.CROSSFADE,
            halign=Gtk.Align.CENTER, valign=Gtk.Align.END, margin_bottom=18)

        overlay = Gtk.Overlay(child=self.stack)
        overlay.add_overlay(self.revealer)
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", self._on_motion)
        motion.connect("motion", self._on_motion)
        overlay.add_controller(motion)
        touch = Gtk.GestureClick()
        touch.connect("pressed", lambda *_: self.show_controls())
        overlay.add_controller(touch)
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop)
        overlay.add_controller(drop)
        self.overlay = overlay

        self.toasts = Adw.ToastOverlay(child=overlay)
        self.toolbar_view = Adw.ToolbarView(content=self.toasts)
        self.toolbar_view.add_top_bar(header)
        self.set_content(self.toolbar_view)
        self._update_controls()
        self.stack.grab_focus()

    @staticmethod
    def _button(icon, label, callback):
        # focus_on_click: Space must keep meaning play/pause after a click
        button = Gtk.Button(icon_name=icon, tooltip_text=label, focus_on_click=False)
        button.add_css_class("circular")
        button.add_css_class("flat")
        button.connect("clicked", lambda *_: callback())
        return button

    @staticmethod
    def _group(*buttons):
        box = Gtk.Box(spacing=6)
        for button in buttons:
            box.append(button)
        return box

    def _add_shortcuts(self):
        controller = Gtk.ShortcutController()
        for keys, mode, callback in (
            ("space", "video", self.toggle_play),
            ("Left", None, lambda: self.open_adjacent(-1)),
            ("Right", None, lambda: self.open_adjacent(1)),
            ("<Control>Left", "video", lambda: self.skip(-SKIP)),
            ("<Control>Right", "video", lambda: self.skip(SKIP)),
            ("<Control><Shift>r", "image", lambda: self.rotate(-1)),
            ("<Control>r", "image", lambda: self.rotate(1)),
            ("<Control>s", "image", self.save),
            ("Escape", "crop", self.cancel_crop),
            ("Return|KP_Enter", "crop", self.apply_crop),
            ("<Control>o", None, self.choose_file),
            ("<Control>w", None, self.close),
        ):
            controller.add_shortcut(Gtk.Shortcut.new(
                Gtk.ShortcutTrigger.parse_string(keys),
                Gtk.CallbackAction.new(self._on_shortcut, mode, callback)))
        self.toolbar_view.add_controller(controller)

    def _on_shortcut(self, _widget, _args, mode, callback):
        if mode not in (None, self.mode):
            return False
        callback()
        self.show_controls()
        return True

    @property
    def mode(self):
        """What the controls are for: "empty", "image", "crop" or "video"."""
        page = self.stack.get_visible_child_name()
        return "crop" if page == "image" and self.image_view.selection else page

    def _update_controls(self):
        mode = self.mode
        self.video_controls.set_visible(mode == "video")
        self.image_controls.set_visible(mode == "image")
        self.crop_controls.set_visible(mode == "crop")
        for button in self.rotate_buttons:
            button.set_visible(self._can_rotate)
        self.save_button.set_visible(self.image_view.is_edited)
        self.print_action.set_enabled(mode == "image" and self.image_view.texture is not None)
        if mode in ("video", "crop"):  # the white crop frame needs a dark background
            self.stack.add_css_class("dark-backdrop")
        else:
            self.stack.remove_css_class("dark-backdrop")
        if mode == "empty":
            self.revealer.set_reveal_child(False)

    # --- showing and hiding the controls

    def show_controls(self):
        if self.mode == "empty":
            return
        self.revealer.set_reveal_child(True)
        self.overlay.set_cursor(None)
        if self._hide_source:
            GLib.source_remove(self._hide_source)
        self._hide_source = GLib.timeout_add(HIDE_AFTER, self._hide_controls)

    def _hide_controls(self):
        self._hide_source = 0
        if self._over_controls or self.mode == "crop":
            return GLib.SOURCE_REMOVE  # leaving them, or ending the crop, starts the timer again
        self.revealer.set_reveal_child(False)
        self.overlay.set_cursor_from_name("none")
        return GLib.SOURCE_REMOVE

    def _on_motion(self, _controller, x, y):
        # GTK also reports motion when widgets change under a still pointer
        if (x, y) != self._pointer:
            self._pointer = (x, y)
            self.show_controls()

    def _on_controls_hover(self, *args):
        self._over_controls = args[-1]
        if self.revealer.get_reveal_child():
            self.show_controls()

    # --- opening

    def choose_file(self):
        media = Gtk.FileFilter(name="Photos and Videos")
        media.add_mime_type("image/*")
        media.add_mime_type("video/*")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(media)
        dialog = Gtk.FileDialog(title="Open", filters=filters)

        def done(dialog, result):
            try:
                self.open_file(dialog.open_finish(result))
            except GLib.Error:
                pass  # dismissed

        dialog.open(self, None, done)

    def _on_drop(self, _target, files, _x, _y):
        files = files.get_files()
        if files:
            self.open_file(files[0])
        return bool(files)

    def open_file(self, file):
        self._clear()
        self.file = self._last_file = file
        self._name = file.get_basename() or ""
        self.set_title(self._name)
        file.query_info_async(
            "standard::content-type,standard::display-name", Gio.FileQueryInfoFlags.NONE,
            GLib.PRIORITY_DEFAULT, self._cancellable, self._on_info)

    def open_adjacent(self, step):
        """Open the next (1) or previous (-1) photo or video in the folder."""
        if self._last_file is None or self.mode == "crop":
            return
        file = adjacent_media(self._last_file, step)
        if file:
            self.open_file(file)

    def _on_info(self, file, result):
        try:
            info = file.query_info_finish(result)
        except GLib.Error as error:
            self._fail(error)
            return
        self._name = info.get_display_name()
        self.set_title(self._name)
        content_type = info.get_content_type() or ""
        self._can_rotate = content_type != "image/gif"  # has no orientation tag
        if content_type.startswith("video/"):
            self._open_video(file)
        elif content_type.startswith("image/"):
            Gly.Loader.new(file).load_async(self._cancellable, self._on_image)
        else:
            self._fail(None, "This file is not a photo or a video")

    def _clear(self):
        """Stop everything that belongs to the current file."""
        self._cancellable.cancel()
        self._cancellable = Gio.Cancellable()
        if self._frame_source:
            GLib.source_remove(self._frame_source)
            self._frame_source = 0
        if self._stream:
            stream, self._stream = self._stream, None
            stream.disconnect_by_func(self._on_stream_changed)
            stream.pause()
            self.picture.set_paintable(None)
            stream.clear()
        self._update_inhibit()
        self.image_view.set_texture(None)

    def _show(self, page):
        self.stack.set_visible_child_name(page)
        self._update_controls()
        self.stack.grab_focus()
        self.show_controls()

    def _fail(self, error, message=None):
        if error is not None and error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
            return  # another file was opened, or the window closed
        name = self._name
        self._clear()
        self.file = None
        self.set_title("Viewer")
        self.empty_page.set_icon_name("dialog-error-symbolic")
        self.empty_page.set_title(f"Could Not Open “{GLib.markup_escape_text(name)}”")
        self.empty_page.set_description(GLib.markup_escape_text(message or error.message))
        self._show("empty")

    # --- photos

    def _on_image(self, loader, result):
        cancellable = self._cancellable
        try:
            image = loader.load_finish(result)
        except GLib.Error as error:
            self._fail(error)
            return
        image.next_frame_async(cancellable, self._on_frame, True)

    def _on_frame(self, image, result, first):
        try:
            frame = image.next_frame_finish(result)
        except GLib.Error as error:
            if first:
                self._fail(error)
            return  # the end of an animation that does not loop
        texture = GlyGtk4.frame_get_texture(frame)
        if first:
            self.image_view.set_texture(texture)
            self._show("image")
        else:
            self.image_view.set_frame(texture)
        delay = frame.get_delay()  # µs; 0 when not animated
        if delay > 0:
            self._frame_source = GLib.timeout_add(
                max(10, delay // 1000), self._next_frame, image)

    def _next_frame(self, image):
        self._frame_source = 0
        image.next_frame_async(self._cancellable, self._on_frame, False)
        return GLib.SOURCE_REMOVE

    def rotate(self, turns):
        """Turn the photo and its file."""
        view, texture, file = self.image_view, self.image_view.texture, self.file
        if texture is None or not self._can_rotate:
            return  # another file is loading, or a GIF
        view.mark_saved(turns)
        view.rotate(turns)
        cancellable = self._cancellable  # cancelled when another file is opened

        def work():
            try:
                rotate_file(file, turns % 4)
            except (CannotRotate, GLib.Error) as error:
                message = error.message if isinstance(error, GLib.Error) else str(error)
                GLib.idle_add(failed, message)

        def failed(message):
            if not cancellable.is_cancelled():
                view.mark_saved(-turns)  # offers Save As
            self._toast(f"Rotation not saved: {message}")

        writer.submit(work)

    def start_crop(self):
        self.image_view.start_crop()
        self._update_controls()
        self.show_controls()

    def cancel_crop(self):
        self.image_view.stop_crop()
        self._update_controls()
        self.show_controls()

    def apply_crop(self):
        self.image_view.apply_crop()
        self.show_controls()

    def save(self):
        view = self.image_view
        if not view.is_edited:
            return
        edits = (view.texture, view.crop, view.turns)
        dialog = Gtk.FileDialog(title="Save As", initial_name=suggested_name(self._name))
        folder = self.file.get_parent()
        if folder:
            dialog.set_initial_folder(folder)

        def done(dialog, result):
            try:
                file = dialog.save_finish(result)
            except GLib.Error:
                return  # dismissed
            self.save_to(file, *edits)

        dialog.save(self, None, done)

    def save_to(self, file, texture, crop, turns):
        kind = save_format(file.get_basename())
        if kind is None:
            self._toast("Use a .jpg, .png, .webp, .avif, .tiff or .bmp name")
            return

        def work():
            # Encoded in full first, so a failure never damages an existing file.
            try:
                data = encode(texture, crop, turns, kind)
                file.replace_contents(data, None, False, Gio.FileCreateFlags.NONE, None)
                message = f"Saved “{file.get_basename()}”"
            except GLib.Error as error:
                message = f"Could not save: {error.message}"
            GLib.idle_add(self._toast, message)

        writer.submit(work)

    def print_photo(self):
        view = self.image_view
        operation = print_operation(view.texture, view.crop, view.turns, self._name)

        def done(operation, result):
            if result == Gtk.PrintOperationResult.ERROR:
                try:
                    operation.get_error()  # raises it
                except GLib.Error as error:
                    self._toast(f"Could not print: {error.message}")

        operation.connect("done", done)
        try:
            operation.run(Gtk.PrintOperationAction.PRINT_DIALOG, self)
        except GLib.Error:
            pass  # "done" has reported it

    def _toast(self, message):
        self.toasts.add_toast(Adw.Toast(title=message, use_markup=False))
        return GLib.SOURCE_REMOVE

    # --- videos

    def _open_video(self, file):
        self._stream = Gtk.MediaFile.new_for_file(file)
        self._seek_target = 0
        for prop in ("playing", "ended", "error"):
            self._stream.connect(f"notify::{prop}", self._on_stream_changed)
        self.picture.set_paintable(self._stream)
        self._show("video")
        self._stream.play()

    def _on_stream_changed(self, stream, _pspec):
        error = stream.get_error()
        if error:
            self._fail(error)
            return
        playing = stream.get_playing()
        self.play_button.set_icon_name(
            "viewer-pause-symbolic" if playing else "viewer-play-symbolic")
        self.play_button.set_tooltip_text("Pause" if playing else "Play")
        self._update_inhibit()
        if stream.get_ended():
            self.show_controls()

    def toggle_play(self):
        stream = self._stream
        if stream is None:
            return  # another file is loading
        if stream.get_playing():
            stream.pause()
            return
        if stream.get_ended():
            stream.seek(0)
        stream.play()

    def skip(self, offset):
        stream = self._stream
        if stream is None or not stream.is_seekable():
            return
        # While a seek runs the position is still the old one: quick presses add up.
        start = self._seek_target if stream.is_seeking() else stream.get_timestamp()
        ended = stream.get_ended()
        if ended:
            if offset > 0:
                return
            start = stream.get_duration()  # GTK reports 0 once the video ended
        self._seek_target = min(max(start + offset, 0), stream.get_duration())
        stream.seek(self._seek_target)
        if ended:
            stream.play()

    def _update_inhibit(self):
        """Keep the screen on while a video plays."""
        app = self.get_application()
        playing = self._stream is not None and self._stream.get_playing()
        if playing and not self._inhibit_cookie:
            self._inhibit_cookie = app.inhibit(
                self, Gtk.ApplicationInhibitFlags.IDLE, "Playing a video")
        elif not playing and self._inhibit_cookie:
            app.uninhibit(self._inhibit_cookie)
            self._inhibit_cookie = 0

    def _on_close_request(self, *_args):
        self._clear()
        if self._hide_source:
            GLib.source_remove(self._hide_source)
            self._hide_source = 0
        return False
