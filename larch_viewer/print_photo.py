"""Prints a photo on one page, as large as the margins allow."""

from gi.repository import Gdk, Gtk

from .image_view import render_edited


def fit(width, height, page_width, page_height):
    """Where the photo goes on the page, centered: x, y, scale."""
    scale = min(page_width / width, page_height / height)
    return (page_width - width * scale) / 2, (page_height - height * scale) / 2, scale


def print_operation(texture, crop, turns, name):
    """A print operation for the edited photo, ready to run."""
    pixbuf = render_edited(texture, crop, turns)
    width, height = pixbuf.get_width(), pixbuf.get_height()

    def draw_page(_operation, context, _page):
        x, y, scale = fit(width, height, context.get_width(), context.get_height())
        cairo = context.get_cairo_context()
        cairo.translate(x, y)
        cairo.scale(scale, scale)
        Gdk.cairo_set_source_pixbuf(cairo, pixbuf, 0, 0)
        cairo.paint()

    setup = Gtk.PageSetup()
    if width > height:
        setup.set_orientation(Gtk.PageOrientation.LANDSCAPE)
    operation = Gtk.PrintOperation(
        n_pages=1, job_name=name, default_page_setup=setup, embed_page_setup=True,
        allow_async=True)
    operation.connect("draw-page", draw_page)
    return operation
