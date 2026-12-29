"""Application: one window per file, and the About dialog."""

import sys
from pathlib import Path

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gly", "2")
gi.require_version("GlyGtk4", "2")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, VERSION  # noqa: E402
from .folder import first_media  # noqa: E402
from .window import ViewerWindow  # noqa: E402

CSS = """
.viewer-controls { border-radius: 99px; padding: 6px; }
.viewer-controls button { -gtk-icon-size: 24px; }  /* the 10 is unreadable at 16px */
.viewer-content { background: var(--view-bg-color); }
.viewer-content.dark-backdrop { background: black; }
"""


def pictures_folder():
    path = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
    return Gio.File.new_for_path(path or str(Path.home() / "Pictures"))


class ViewerApplication(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)

    def do_startup(self):
        Adw.Application.do_startup(self)
        display = Gdk.Display.get_default()
        Gtk.IconTheme.get_for_display(display).add_search_path(
            str(Path(__file__).parent / "icons"))
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        about = Gio.SimpleAction.new("about", None)
        about.connect("activate", self._on_about)
        self.add_action(about)
        self.set_accels_for_action("win.print", ["<Control>p"])

    def do_activate(self):
        """Started from the launcher, without a file."""
        window = self.get_active_window()
        if window is None:
            window = ViewerWindow(self)
            file = first_media(pictures_folder())
            if file:
                window.open_file(file)
        window.present()

    def do_open(self, files, _n_files, _hint):
        for file in files:
            window = self.get_active_window()
            if not isinstance(window, ViewerWindow) or window.file is not None:
                window = ViewerWindow(self)
            window.open_file(file)
            window.present()

    def _on_about(self, *_args):
        Adw.AboutDialog(
            application_name="Viewer",
            application_icon=APP_ID,
            developer_name="Project Larch",
            version=VERSION,
            comments="View photos and play videos",
            license_type=Gtk.License.MIT_X11,
            website="https://github.com/projectlarch/viewer",
        ).present(self.get_active_window())


def main():
    GLib.set_application_name("Viewer")
    return ViewerApplication().run(sys.argv)
