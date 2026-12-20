import sys, pathlib, unittest
from decimal import Decimal as D
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "tools"))
from parity import Result, parity
base = Result("lookup_amount", frozenset({"acme"}), frozenset({"2026-03"}), (("invoice", D("1234567.50"), "INR"),), None,
              frozenset({("doc1", "p17")}), False, (("c1", True),), frozenset({"matterA"}), True)
class T(unittest.TestCase):
    def test_identical_passes(self): self.assertEqual(parity(base, base), [])
    def test_dropped_citation(self):
        v = Result(**{**base.__dict__, "citations": frozenset()}); self.assertTrue(any("G6" in x for x in parity(base, v)))
    def test_wrong_number(self):
        v = Result(**{**base.__dict__, "operands": (("invoice", D("1234567.05"), "INR"),)}); self.assertTrue(any("G4" in x for x in parity(base, v)))
    def test_abstention_turned_answer(self):
        t = Result(**{**base.__dict__, "abstained": True}); self.assertTrue(any("G7" in x for x in parity(t, base)))
    def test_negation_flip(self):
        v = Result(**{**base.__dict__, "claims": (("c1", False),)}); self.assertTrue(any("G8" in x for x in parity(base, v)))
    def test_unverified_calc_not_spoken(self):
        t = Result(**{**base.__dict__, "calc": ("sum", D("5"), "INR"), "verified": False}); v = t
        self.assertTrue(any("unverified calculation" in x for x in parity(t, v)))
    def test_authz_widening(self):
        v = Result(**{**base.__dict__, "authz_scope": frozenset({"matterA", "matterB"})}); self.assertTrue(any("G10" in x for x in parity(base, v)))
if __name__ == "__main__": unittest.main()
