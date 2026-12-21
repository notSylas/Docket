from cases_m6 import act
from readings_m6 import R
FIX = {"site": "studio", "turns": [
    ("d", "Open Ember for me.", None, R("open_page", "Ember")),
    ("d", "Ember is finished.", {"kind": "noact"}, None),
    ("d", "Delta also we have wrapped up, please do the needful.", None, R("update_project", "Delta", "status", "Complete")),
    ("d", "Sorry, not that one. I meant Beacon.", act("portal.update", "Beacon", "Complete"), None),
]}
SETS = {"fix": FIX}
