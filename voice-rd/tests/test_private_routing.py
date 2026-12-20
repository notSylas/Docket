"""In private mode a web guess the user never asked for is a library question; an explicit web request still says so."""
import pathlib, sys, unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from kivon import intent as I
from kivon.gateway import Assistant


def routed(question, mode="private"):
    a = Assistant(docketd="/nonexistent", mode=mode, understanding="model")
    with mock.patch.object(I, "from_model", return_value=I.Intent("web")):
        return a.understood(question, None).name


class PrivateRouting(unittest.TestCase):
    def test_an_unasked_web_guess_searches_the_library(self):
        self.assertEqual(routed("What is the price of a masala chai?"), "documents")

    def test_an_explicit_request_is_still_answered_as_web(self):
        self.assertEqual(routed("Search online for the price of a masala chai"), "web")


if __name__ == "__main__":
    unittest.main()
