"""The two held-out turns the baseline could not be asked before its cap. Earlier turns are replayed as unscored history."""
import cases_final as c
b = c.SETS["final-b"]["turns"]
def setup(t): return (t[0], t[1], None, None)
SETS = {"rest": {"site": "clinic", "turns": [setup(b[3]), setup(b[4]), b[5], setup(b[7]), b[8]]}}
