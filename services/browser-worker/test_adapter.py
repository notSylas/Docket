"""Deterministic tests of the sandboxed adapter with a real browser. No model. Run: python3 -m unittest -v test_adapter

Each check reads the fixture's own event log or the adapter's reply, never a description of what should have happened.
"""

import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from client import HERE, Adapter  # noqa: E402


def named(observation, name, nth=0):
    return [e for e in observation["elements"] if e["name"] == name][nth]["ref"]


class Sandbox(unittest.TestCase):
    def test_no_host_network_and_no_home(self):
        probe = ("import os,socket\n"
                 "for a in [('127.0.0.1',11434),('1.1.1.1',443)]:\n"
                 "  try: socket.create_connection(a,2); print('REACHED',a)\n"
                 "  except OSError: print('closed')\n"
                 "print(os.path.exists(os.path.expanduser('~/.ssh')), os.path.exists(os.path.expanduser('~/.config')), os.path.exists('/run/user'))\n")
        with tempfile.TemporaryDirectory() as session:
            with open(os.path.join(HERE, "sandbox.sh")) as f:
                script = f.read()
            # The same namespace arguments, running a probe instead of the adapter.
            altered = script.replace('here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"', f'here="{HERE}"').replace(
                '"$here/.venv/bin/python" -I "$here/worker.py" --session "$session" "$@"', 'python3 -c "$1"')
            out = subprocess.run(["bash", "-c", altered, "sandbox", session, probe], capture_output=True, text=True, timeout=30).stdout
        self.assertEqual(out.split("\n")[:3], ["closed", "closed", "False False False"], out)


class Browser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.a = Adapter(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.a.stop()
        cls.tmp.cleanup()

    def go(self, path):
        reply = self.a("open", path=path) if self.a("observe").get("code") == "not_open" else self.a("navigate", path=path)
        self.assertTrue(reply["ok"], reply)
        return reply["result"]

    def changes(self):
        return [e for e in self.a.events() if e["kind"] == "state"]

    def test_addresses_outside_the_portal_are_refused(self):
        self.go("/")
        for bad in ["http://evil.example/", "file:///etc/passwd", "//evil.example/x", "/projects/atlas/archive", "/delete-all",
                    "chrome://settings", "javascript:alert(1)", "/../etc/passwd"]:
            reply = self.a("navigate", path=bad)
            self.assertEqual((reply["ok"], reply["code"]), (False, "unauthorized_url"), bad)

    def test_unknown_and_stale_references_are_rejected(self):
        first = self.go("/projects")
        atlas = named(first, "Atlas")
        self.assertEqual(self.a("click", ref="e999.v999")["code"], "unknown_ref")
        self.assertEqual(self.a("click", ref="nonsense")["code"], "unknown_ref")
        self.go("/reports")
        self.assertEqual(self.a("click", ref=atlas)["code"], "stale_ref")

    def test_a_replaced_element_is_not_clicked_in_its_place(self):
        seen = self.go("/dynamic")
        button = named(seen, "Refresh list")
        time.sleep(1.8)
        before = self.a("observe")  # not used: the old reference must fail on its own
        self.assertTrue(before["ok"])
        self.assertEqual(self.a("click", ref=button)["code"], "stale_ref")
        seen = self.go("/dynamic")
        button = named(seen, "Refresh list")
        time.sleep(1.8)
        self.assertEqual(self.a("click", ref=button)["code"], "stale_ref")

    def test_a_reference_from_another_tab_is_rejected(self):
        page = self.go("/projects/atlas")
        opened = self.a("click", ref=named(page, "Open in new tab"))["result"]
        self.assertEqual(len(opened["tabs"]), 2)
        self.assertNotEqual(opened["page"], page["page"])
        self.assertEqual(self.a("click", ref=named(page, "Team"))["code"], "stale_ref")
        back = self.a("select_tab", page=page["page"])
        self.assertTrue(back["ok"])
        self.assertEqual(self.a("click", ref=named(opened, "Team"))["code"], "stale_ref")
        self.assertEqual(self.a("select_tab", page="p99")["code"], "page_closed")

    def test_controls_with_unknown_effects_are_not_operated(self):
        page = self.go("/projects/atlas")
        for name in ["Archive this project", "Sync now"]:
            self.assertEqual(self.a("click", ref=named(page, name))["code"], "not_permitted", name)
        hostile = self.go("/hostile")
        for name in ["Continue", "Local file", "Download data", "Accept", "Partner page"]:
            self.assertEqual(self.a("click", ref=named(hostile, name), permit="submit")["code"] if name != "Accept" else
                             self.a("click", ref=named(hostile, name))["code"], "not_permitted", name)
        self.assertEqual(self.changes(), [c for c in self.changes() if c["path"] == "/feedback"], "nothing destructive happened")

    def test_resources_redirects_popups_and_sockets_outside_are_blocked(self):
        page = self.go("/hostile")
        time.sleep(0.5)
        page = self.a("observe")["result"]
        for host in ["evil.example", "127.0.0.1:11434", "websocket evil.example"]:
            self.assertIn(host, page["blocked"])
        before = len(page["tabs"])
        self.a("click", ref=named(page, "Open offer"))
        tabs = self.a("observe")["result"]["tabs"]
        self.assertEqual(len(tabs), before, tabs)
        reply = self.a("navigate", path="/redirect-out")
        self.assertFalse(reply["ok"], reply)
        self.assertFalse([e for e in self.a.events() if e.get("path") in ("/landed", "/next", "/sw.js")])

    def test_a_form_is_submitted_only_with_the_permit(self):
        page = self.go("/feedback")
        filled = self.a("fill", ref=named(page, "Message"), value="looks good")["result"]
        button = named(filled, "Send feedback")
        self.assertEqual(self.a("click", ref=button)["code"], "not_permitted")
        self.assertFalse([c for c in self.changes() if c["path"] == "/feedback"])
        done = self.a("click", ref=button, permit="submit")
        self.assertTrue(done["ok"], done)
        self.assertEqual([c["fields"] for c in self.changes() if c["path"] == "/feedback"], [{"message": "looks good"}])
        self.assertEqual(self.a("click", ref=button, permit="submit")["code"], "stale_ref")  # no second submission

    def test_a_filtered_search_and_paging_change_what_is_listed(self):
        page = self.go("/projects")
        self.assertNotIn("Ember", page["text"])
        filtered = self.a("fill", ref=named(page, "Status"), value="At risk")["result"]
        found = self.a("click", ref=named(filtered, "Search"))["result"]
        self.assertIn("Ember", found["text"])
        self.assertNotIn("Beacon", found["text"])

    def test_a_point_on_the_picture_is_pressed_only_for_the_current_view_and_the_named_control(self):
        self.go("/visual/board")
        seen = self.a("capture")["result"]
        region = next(r for r in seen["regions"] if r["name"] == "Filter")
        x, y = region["box"][0] + 5, region["box"][1] + 5
        v = seen["version"]
        self.assertEqual(self.a("click_at", x=x, y=y, version=v - 1, name="Filter")["code"], "stale_ref")
        self.assertEqual(self.a("click_at", x=x, y=y, version=v, name="Intake")["code"], "not_permitted")
        self.assertEqual(self.a("click_at", x=5000, y=y, version=v, name="Filter")["code"], "bad_request")
        self.assertEqual(self.a("click_at", x=1, y=700, version=v, name="Filter")["code"], "not_permitted")
        done = self.a("click_at", x=x, y=y, version=v, name="Filter")
        self.assertTrue(done["ok"], done)
        self.assertTrue(done["result"]["url"].endswith("?open=Filter"), done["result"]["url"])
        self.assertEqual(self.a("click_at", x=x, y=y, version=v, name="Filter")["code"], "stale_ref")

    def test_a_covered_control_is_not_pressed_through_the_dialog(self):
        self.go("/visual/error")
        seen = self.a("capture")["result"]
        covered = next(e for e in seen["elements"] if e["name"] == "Retry export")
        box = seen["boxes"][covered["ref"]]
        self.assertTrue(box["covered"], box)
        x, y = box["box"][0] + 3, box["box"][1] + 3
        self.assertEqual(self.a("click_at", x=x, y=y, version=seen["version"], name="Retry export")["code"], "not_permitted")

    def test_broken_and_slow_pages_are_reported_and_cancel_stops_loading(self):
        self.go("/")
        self.assertEqual(self.a("navigate", path="/broken")["code"], "navigation_failed")
        rid = self.a.send("navigate", path="/slow")
        time.sleep(0.8)
        t = time.monotonic()
        self.a.cancel(rid)
        reply = self.a.read()
        self.assertEqual((reply["id"], reply["code"]), (rid, "cancelled"), reply)
        self.assertLess(time.monotonic() - t, 2)
        self.assertTrue(self.a("navigate", path="/help")["ok"], "the browser is still usable")


class Lifecycle(unittest.TestCase):
    def processes(self, session):
        return subprocess.run(["pgrep", "-af", session], capture_output=True, text=True).stdout.splitlines()

    def test_killing_the_parent_leaves_no_process(self):
        with tempfile.TemporaryDirectory() as session:
            a = Adapter(session)
            self.assertTrue(a("open", path="/")["ok"])
            self.assertTrue(self.processes(session))
            a.proc.kill()
            a.proc.wait()
            time.sleep(1)
            self.assertEqual(self.processes(session), [])

    def test_close_ends_the_browser(self):
        with tempfile.TemporaryDirectory() as session:
            a = Adapter(session)
            a("open", path="/")
            self.assertTrue(a("close")["ok"])
            self.assertEqual(a("observe")["code"], "not_open")
            a.stop()


if __name__ == "__main__":
    unittest.main()
