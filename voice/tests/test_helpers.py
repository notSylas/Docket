"""The shared helper server: credential, size limit, stalled clients, and audio whose completion is explicit."""
import http.client, os, pathlib, socket, sys, threading, unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
import local_server as ls

try:
    import numpy  # noqa: F401  (only the synthesis helper's environment has it)
    import supertonic_server
except ImportError:
    supertonic_server = None


class H(ls.Handler):
    max_body = 100
    timeout = 0.3

    def do_POST(self):
        body = self.body()
        if body is None:
            return

        def pieces():
            for word in body.split():
                if word == b"fail":
                    raise RuntimeError("synthesis failed")
                yield word

        self.stream_audio(b"HEAD", pieces())


class Quiet(ls.Server):
    def handle_error(self, *_):
        pass


class Helpers(unittest.TestCase):
    def setUp(self):
        self.server = Quiet(0, H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        os.environ[ls.TOKEN_ENV] = "secret"

    def tearDown(self):
        os.environ.pop(ls.TOKEN_ENV, None)
        self.server.shutdown()
        self.server.server_close()

    def post(self, body, token="secret"):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        c.request("POST", "/", body, {ls.TOKEN_HEADER: token} if token else {})
        r = c.getresponse()
        try:
            return r.status, r.read()
        finally:
            c.close()

    def test_without_the_credential_nothing_is_served(self):
        self.assertEqual(self.post(b"one", token=None)[0], 403)
        self.assertEqual(self.post(b"one", token="guess")[0], 403)
        self.assertEqual(self.post(b"one"), (200, b"HEADone"))

    def test_an_oversized_body_is_refused(self):
        self.assertEqual(self.post(b"x" * 101)[0], 413)

    def test_a_stalled_client_is_dropped(self):
        with socket.create_connection(("127.0.0.1", self.server.server_port), timeout=5) as s:
            s.sendall(b"POST / HTTP/1.1\r\nContent-Length: 50\r\nX-Docket-Token: secret\r\n\r\n")
            self.assertEqual(s.recv(100), b"")

    def test_audio_that_failed_partway_does_not_look_finished(self):
        with self.assertRaises(http.client.IncompleteRead):
            self.post(b"one two fail")
        with self.assertRaises(http.client.IncompleteRead):
            self.post(b"")                  # no sound at all is not a finished answer either


class Launchers(unittest.TestCase):
    def test_a_launcher_that_points_voice_at_the_gateway_names_its_protocol(self):
        script = (pathlib.Path(__file__).resolve().parents[1] / "demo/kivon.sh").read_text()
        talk = [line for line in script.splitlines() if "docket-voice-rd\" talk" in line]
        self.assertTrue(talk)
        self.assertTrue(all("--answerer docket" in line for line in talk))


@unittest.skipIf(supertonic_server is None, "numpy is not installed here")
class Clauses(unittest.TestCase):
    def test_the_clause_limit_holds_without_punctuation(self):
        for text in ("word " * 200, "x" * 500):
            out = supertonic_server.clauses(text)
            self.assertTrue(out)
            self.assertLessEqual(max(map(len, out)), supertonic_server.MAX_CLAUSE)
            self.assertEqual("".join(out).replace(" ", ""), text.replace(" ", ""))


if __name__ == "__main__":
    unittest.main()
