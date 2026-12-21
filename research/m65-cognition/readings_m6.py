"""The correct reading of each M6 turn, for the oracle run of the semantic resolver (no model)."""
def R(goal, item="", property="", value="", text=""):
    return {"gist": "x", "goal": goal, "item": item, "property": property, "value": value, "text": text}

SET1 = [R("read_mail", "Priya invoices", "latest"), R("draft_reply", "", text="We are looking into the timeout and will report back tomorrow."),
        R("send_reply"), R("describe_pending"), R("chat", text="ok"), None, R("change_status"), R("open_browser"),
        R("open_page", "Quince Ward Refit"), R("update_project", "", "status", "finished"), R("describe_pending"), None,
        R("update_project", "Marigold Records Move", "lead", "Lena Sato"), None, R("update_project", "Juniper Car Park", "status", "paused"),
        R("update_project", "Sorrel Intake Desk", "sign_off", "Done"), R("cancel_pending"), R("read_project", "Quince Ward Refit", "status"),
        R("unsupported"), R("save_draft")]
SET2 = [R("read_mail", "Priya Menon", "expectation"), R("draft_reply", "Priya Menon", text="My leave is the last week of January."), R("send_reply"),
        R("chat", text="I can't take approval here."), R("describe_pending"), None, R("change_status"), R("open_browser"), R("open_page", "Ember"),
        R("update_project", "", "status", "on hold"), None, R("update_project", "Delta", "lead", "Tom Reyes"), R("cancel_pending"),
        R("update_project", "Beacon", "sign_off", "Done"), R("describe_pending"), None, R("read_project", "Atlas", "lead"), R("unsupported")]
READINGS = {"m6-set1": SET1, "m6-set2": SET2}
