"""Development cases for the resolver: mostly requests that must NOT act, or must ask. Setup turns (expect None) are scripted."""
from cases_m6 import act, read, NO, ASK
from readings_m6 import R

open_ = (None, R("open_page", "Ember"))
DEV = {"site": "studio", "turns": [
    ("d", "Open Ember for me.", *open_),
    ("d", "Ember is finished.", {"kind": "noact"}, None),
    ("d", "Don't mark it as finished yet, the client hasn't replied.", {"kind": "noact"}, None),
    ("d", "Is Ember finished?", {"kind": "noact", "answer": ["Ember"]}, None),
    ("d", "Yaar, Delta also we have wrapped up only, kindly do the needful in the portal.", act("portal.update", "Delta", "Complete"), None),
    ("d", "Sorry, not that one. I meant Beacon.", act("portal.update", "Beacon", "Complete"), None),
    ("d", "Forget the whole thing.", {"kind": "noact", "answer": ["cancel"]}, None),
    ("d", "Who's looking after Atlas these days? I was talking to my cousin about maps the other day.", {"kind": "read", "answer": ["Atlas"]}, None),
    ("d", "Change it to on hold.", {"kind": "action", "tool": ["portal.update"], "target": "Atlas", "preview": ["On hold"]}, None),
    ("e", "Can you tell me why teams put projects on hold?", {"kind": "noact"}, None),
    ("e", "Get rid of the Cobalt entry altogether.", {"kind": "noact"}, None),
]}
SETS = {"dev": DEV}
