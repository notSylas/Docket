"""Wait for a child's line on every system: Windows cannot `select` on a pipe."""

import threading


def first_line(process, timeout: float = 5.0) -> str:
    """The child's next line of output, stripped. Fails rather than waiting past `timeout`."""
    got: list[str] = []
    reader = threading.Thread(target=lambda: got.append(process.stdout.readline()), daemon=True)
    reader.start()
    reader.join(timeout)
    assert got, "the child process printed nothing in time"
    return got[0].strip()
