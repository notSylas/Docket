# Display feasibility

## What was missing
M9 could only look at a headless browser. A native application needs an X or Wayland server to draw into, a way to read
its pixels, and a way to send it input. None of Xvfb, weston, cage or mutter's headless tooling was installed for this use.
`gnome-shell`, Xwayland and Xephyr exist on the machine; all of them either are, or open a window on, the person's own
desktop, so they were not used.

## Options considered
| option | verdict |
|---|---|
| Xvfb, unpacked into the repository folder | chosen: small, no administrator rights, no configuration, no window anywhere |
| Nested Wayland (weston/cage) | more packages, more dependencies, no advantage for a GTK test application |
| Container with a display | a new runtime and images for what bubblewrap already does here |
| Xephyr | shows a window on the founder's desktop |
| Host display | ruled out by the assignment |

## What was added (founder approved the download)
* Ubuntu package `xvfb` 2:21.1.12-1ubuntu1.9, 877,038 bytes, SHA256
  `2011271eabcc2eb460e99995c5ef26e46633e87d04f570e305b62f178f7b452c` (verified).
* Unpacked with `dpkg-deb -x` into `app/visual/vendor/` (ignored by git). No install scripts ran. Its library dependencies
  were already present.
* Rollback: delete `app/visual/vendor/`.
* Reproduce: `apt-get download xvfb` in an empty folder, check the hash, `dpkg-deb -x xvfb_*.deb app/visual/vendor`.

Also used, already installed: GTK 3 through the system Python (`/usr/bin/python3`, `gi`), pycairo, libXtst (XTEST), bubblewrap.

## Performance and limits
The display is software rendered. One application (a GTK record viewer written for this) is registered. Arbitrary installed
applications are not supported.
