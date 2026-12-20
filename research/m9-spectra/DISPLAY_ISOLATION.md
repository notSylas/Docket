# Display isolation

No adequate isolated graphical display is available without system installs: no Xvfb, weston or cage. Xephyr and Xwayland exist but would open on the host display, so they were not used.

Decision (assignment §12): headless browser screenshot observation and isolated fixtures only. **No generic pointer or keyboard control exists.**

Probe inside the same bwrap flags used for OCR and the headless browser: home and `/run` empty, no `DISPLAY`, loopback only, internet and host Ollama unreachable, abstract X11 socket refused, no X sockets, writes outside blocked.

`click_at` is a point inside the headless page. It is accepted only for the current picture and only if it resolves to the named page element or a drawn control the adapter itself describes.

Screenshots of the desktop app are the app's own framebuffer (egui screenshot), not a host screen capture. Taking one did open the Docket window on the host display.
