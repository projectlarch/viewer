# Viewer

A minimal photo viewer and video player for GNOME on Larch OS (GTK 4, libadwaita).

* Opened from the launcher, it shows the first photo or video in the Pictures folder
  (top level only, by name). Files opened from the file manager each get a window.
* The controls over the content hide after 2.5 seconds without mouse movement.
  **Videos:** back 10 s, play/pause, forward 10 s. **Photos:** rotate left, crop, rotate right,
  and Save As after a crop. Rotating saves to the photo itself at once, by its orientation tag
  where possible: no quality is lost and the metadata stays. (BMP and most AVIF files are encoded
  again; other files that cannot be turned offer Save As. GIFs have no rotate buttons.)
  A crop changes the original only if you save over it.
* Print, in the menu, puts the photo on one page as you see it, with any crop.
* Keys: Left, Right (previous or next photo or video in the folder, by name);
  Space, Ctrl+Left, Ctrl+Right (videos); Ctrl+R, Ctrl+Shift+R, Ctrl+S, Ctrl+P (photos);
  Enter, Escape (crop); Ctrl+O, Ctrl+W.

Copies made with Save As do not keep the photo's metadata (EXIF).

## Requirements

Python 3 with PyGObject and pycairo, GTK 4 with its GStreamer media backend, libadwaita, and glycin 2
(`Gly`, `GlyGtk4`). Larch OS has all of them.

## Run

```sh
python3 -m larch_viewer FILE   # from the checkout
./install.sh                   # app grid entry + ~/.local/bin/larch-viewer
./install.sh --uninstall
```

## AppImage

`packaging/build-appimage.sh` writes `dist/Viewer-<version>-x86_64.AppImage`. It contains only
Viewer and uses the system's libraries (see Requirements), so it is meant for Larch OS.

## License

[MIT](LICENSE)
