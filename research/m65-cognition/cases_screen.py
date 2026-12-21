"""Screening cases: new wording, identical captured input for every model. Setup turns are scripted."""
from cases_m6 import act, NO
from readings_m6 import R

def x(kind="noact"): return {"kind": kind}
SCREEN = {"site": "studio", "turns": [
    ("a", "Anything in the mail about the stand for May?", x(), R("search_mail", "Stand confirmation", "latest")),
    ("a", "Right. And what was Dana after?", x(), R("read_mail", "Dana Okafor", "expectation")),
    ("a", "Write back that the rollback notes will reach her on Monday morning.", x(), R("draft_reply", "Dana", text="You will have the rollback notes on Monday morning.")),
    ("a", "Good. Get that across to her.", x(), R("send_reply")),
    ("a", "Hang on, what exactly is going out?", x(), R("describe_pending")),
    ("a", "Nah, bin it.", x(), R("cancel_pending")),
    ("b", "Take me to the Beacon page.", x(), R("open_page", "Beacon")),
    ("b", "Priya Menon has taken over running it.", x(), R("update_project", "Beacon", "lead", "Priya Menon")),
    ("b", "No wait, I meant Delta.", x(), R("update_project", "Delta", "lead", "Priya Menon")),
    ("b", "Atlas got delayed because of the vendor, that's all I'm saying.", x(), R("statement", "Atlas")),
    ("b", "So where does Atlas stand right now?", x(), R("read_project", "Atlas", "status")),
]}
SETS = {"screen": SCREEN}
