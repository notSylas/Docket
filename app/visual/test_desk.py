"""The isolated display and its test application, with a real X server and real injected input. No model.
Run: python3 -m unittest -v test_desk"""
import json
import os
import socket
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
RECORD = ("# Larkfield Orchard Survey\nStatus: Mapped\nBudget: 5,300\nDeadline:\nLead: Mira Holt\n## Figures\nApril: 40\nMay: 75\n## History\n- Opened 2 April\n## Notes\nBring the soil map.\n## Items\n"
          + "".join(f"- Tree {i}\n" for i in range(1, 40)))


class Desk:
    def __init__(self, session, *options):
        self.p = subprocess.Popen([os.path.join(HERE, "desk.sh"), session, *options], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        assert json.loads(self.p.stdout.readline())["ready"]
        self.n = 0

    def __call__(self, op, **args):
        self.n += 1
        self.p.stdin.write(json.dumps({"id": self.n, "op": op, "args": args}) + "\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())

    def stop(self):
        self.p.stdin.close()
        self.p.wait(timeout=10)
        self.p.stdout.close()


def named(seen, name):
    return next(e for e in seen["elements"] if e["name"] == name)


class Containment(unittest.TestCase):
    def test_the_sandbox_cannot_reach_the_host_display_network_files_or_clipboard(self):
        abstract = socket.socket(socket.AF_UNIX)
        abstract.bind("\0docket-canary-%d" % os.getpid())
        abstract.listen()
        tcp = socket.socket()
        tcp.bind(("127.0.0.1", 0))
        tcp.listen()
        with tempfile.NamedTemporaryFile(dir=os.path.expanduser("~"), prefix=".docket-canary-") as secret, tempfile.TemporaryDirectory() as session:
            # The canaries are reachable from here, so failing to reach them inside means the walls, not the canaries.
            for family, address in ((socket.AF_UNIX, "\0docket-canary-%d" % os.getpid()), (socket.AF_INET, tcp.getsockname())):
                with socket.socket(family) as s:
                    s.connect(address)
            canaries = ["--canary", "unix:docket-canary-%d" % os.getpid(), "--canary", "tcp:%d" % tcp.getsockname()[1], "--canary", "file:" + secret.name]
            out = subprocess.run([os.path.join(HERE, "desk.sh"), session, "--probe", *canaries], capture_output=True, text=True, timeout=30).stdout
        abstract.close()
        tcp.close()
        found = json.loads(out.strip().splitlines()[-1])
        self.assertEqual(found["reached"], [], found)
        self.assertEqual((found["display_env"], found["interfaces"], found["home"], found["run"], found["wrote_outside"], found["clipboard_owner"]),
                         (None, ["lo"], [], False, False, 0), found)


class Application(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Desk(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.d.stop)
        self.seen = self.ok("open", name="larkfield.md", text=RECORD)

    def ok(self, op, **args):
        reply = self.d(op, **args)
        self.assertTrue(reply["ok"], reply)
        return reply["result"]

    def refused(self, op, **args):
        reply = self.d(op, **args)
        self.assertFalse(reply["ok"], reply)
        return reply["code"]

    def test_real_clicks_open_a_dialog_that_covers_the_rest_and_an_old_reference_is_stale(self):
        check, notes = named(self.seen, "Check record")["ref"], named(self.seen, "Show notes")["ref"]
        after = self.ok("click", ref=check)
        self.assertIn("E-17: Deadline missing", after["text"])
        self.assertEqual(self.refused("click", ref=notes), "stale_ref")
        self.assertEqual(self.refused("click", ref=named(after, "Show notes")["ref"]), "not_permitted")
        back = self.ok("back")
        self.assertNotIn("E-17", back["text"])
        self.assertIn("Bring the soil map", self.ok("click", ref=named(back, "Show notes")["ref"])["text"])

    def test_a_change_control_and_unknown_references_are_refused(self):
        self.assertEqual(self.refused("click", ref=named(self.seen, "Save record")["ref"]), "not_permitted")
        self.assertEqual(self.refused("click", ref=named(self.seen, "Save record")["ref"], permit="change"), "not_permitted")
        self.assertEqual(self.refused("click", ref="e99.v1"), "unknown_ref")
        self.assertNotIn("Saved.", self.ok("observe")["text"])
        self.assertEqual(self.refused("run", command="ls"), "bad_request")

    def test_text_is_typed_as_real_keys_and_bounded(self):
        box = named(self.seen, "Comment")
        self.assertEqual((box["value"], box["placeholder"]), ("", "not saved anywhere"))
        after = self.ok("fill", ref=box["ref"], value='Gate #2: "ok" & 40% done?')
        self.assertEqual(named(after, "Comment")["value"], 'Gate #2: "ok" & 40% done?')
        again = self.ok("fill", ref=named(after, "Comment")["ref"], value="short")
        self.assertEqual(named(again, "Comment")["value"], "short")
        for bad in ("two\nlines", "x" * 81, "tab\there"):
            self.assertEqual(self.refused("fill", ref=named(again, "Comment")["ref"], value=bad), "not_permitted")

    def test_a_point_works_only_for_the_current_picture_and_the_named_control(self):
        seen = self.ok("capture")
        x, y, w, h = seen["boxes"][named(seen, "Show history")["ref"]]["box"]
        point = {"x": x + 4, "y": y + 4, "version": seen["version"]}
        self.assertEqual(self.refused("click_at", **dict(point, name="Check record")), "not_permitted")
        self.assertEqual(self.refused("click_at", **dict(point, version=seen["version"] + 1, name="Show history")), "stale_ref")
        self.assertEqual(self.refused("click_at", x=5000, y=5, version=seen["version"], name="Show history"), "bad_request")
        self.assertIn("Opened 2 April", self.ok("click_at", **point, name="Show history")["text"])
        self.assertEqual(self.refused("click_at", **point, name="Show history"), "stale_ref")

    def test_scrolling_changes_what_is_shown(self):
        self.assertIn("Tree 1\n", self.seen["text"])
        lower = self.ok("scroll", direction="down")
        self.assertNotIn("\nTree 1\n", lower["text"])
        self.assertGreater(lower["version"], self.seen["version"])

    def test_closing_leaves_no_application(self):
        self.ok("close")
        self.assertEqual(self.refused("observe"), "not_open")


class Sizes(unittest.TestCase):
    def test_other_window_sizes_and_double_scaling_keep_boxes_on_their_controls(self):
        for options in (("--size", "1200x800"), ("--size", "700x640"), ("--size", "1400x1000", "--scale", "2")):
            with self.subTest(options), tempfile.TemporaryDirectory() as session:
                d = Desk(session, *options)
                try:
                    self.assertTrue(d("open", name="a.md", text=RECORD)["ok"])
                    seen = d("capture")["result"]
                    width = int(options[1].split("x")[0])
                    self.assertEqual(seen["width"], width)
                    ref = named(seen, "Show history")["ref"]
                    x, y, w, h = seen["boxes"][ref]["box"]
                    self.assertTrue(0 <= x and x + w <= width, seen["boxes"][ref])
                    done = d("click_at", x=x + w // 2, y=y + h // 2, version=seen["version"], name="Show history")
                    self.assertTrue(done["ok"] and "Opened 2 April" in done["result"]["text"], done)
                finally:
                    d.stop()


if __name__ == "__main__":
    unittest.main()
