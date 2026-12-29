"""The photos and videos of a folder, in the order Files shows names."""

from gi.repository import Gio, GLib


def _sort_key(display_name, name):
    return GLib.utf8_collate_key_for_filename(display_name, -1), name


def _media_keys(folder):
    keys = []
    try:
        for info in folder.enumerate_children(
                "standard::name,standard::display-name,standard::is-hidden,"
                "standard::type,standard::fast-content-type",
                Gio.FileQueryInfoFlags.NONE, None):
            content_type = info.get_attribute_string("standard::fast-content-type") or ""
            if (info.get_file_type() == Gio.FileType.REGULAR and not info.get_is_hidden()
                    and content_type.startswith(("image/", "video/"))):
                keys.append(_sort_key(info.get_display_name(), info.get_name()))
    except GLib.Error:
        return []  # no such folder
    return keys


def first_media(folder):
    """The first photo or video in the folder, or None."""
    keys = _media_keys(folder)
    return folder.get_child(min(keys)[1]) if keys else None


def adjacent_media(file, step):
    """The photo or video after (step 1) or before (step -1) the file, or None at the end.

    The file itself may be gone from the folder by now.
    """
    folder, name = file.get_parent(), file.get_basename()
    if folder is None or name is None:
        return None
    current = _sort_key(GLib.filename_display_name(name), name)
    keys = _media_keys(folder)
    if step > 0:
        found = min((key for key in keys if key > current), default=None)
    else:
        found = max((key for key in keys if key < current), default=None)
    return folder.get_child(found[1]) if found else None
