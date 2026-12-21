import unittest, sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from kivon.context import Working, parse_row


def cite(name, excerpt):
    return {"source_display_name": name, "excerpt": excerpt}


def month(m, rev, cost):
    return cite("Harbor-Sales-2026.xlsx", f"Sheet: Sales | Row: 4\nMonth: {m}\nRevenue (USD): {rev}\nCosts (USD): {cost}")


def region(r, units, returns):
    return cite("Regional-Stock.csv", f"Row: 2\nRegion: {r}\nUnits Sold: {units}\nReturns: {returns}\nHeadcount: 12")


class FounderConversation(unittest.TestCase):
    def setUp(self):
        self.w = Working()
        self.names = ["Harbor-Sales-2026.xlsx", "Supplier-Agreement.docx"]
        # two lookups, phrased the way a recognizer wrote them
        self.w.observe("how much revenue rate we generate in March.", False, [month("March", 10450, 6500)])
        self.w.observe("and April.", False, [month("April", 11200, 7100)])

    def test_row_parse(self):
        r = parse_row("Sheet: Sales | Row: 4\nMonth: March\nRevenue (USD): 10450\nCosts (USD): 6500")
        self.assertEqual((r["key_field"], r["key_value"]), ("Month", "March"))
        self.assertEqual(list(r["columns"]), ["Revenue", "Costs"])

    def test_difference_between_these_two_months(self):
        got = self.w.resolve("So, what is the difference between these two months?", self.names)
        self.assertEqual(got["ask"], "What is the difference in revenue between March and April?")

    def test_other_phrasings_resolve_the_same_way(self):
        for q in ("compare them", "How much higher is it than the other one?", "Which was higher?", "what's the gap between those two",
                  "How much did it increase?", "both periods, what's the difference"):
            self.assertEqual(self.w.resolve(q, self.names)["ask"], "What is the difference in revenue between March and April?", q)

    def test_percent_is_derived_from_the_difference_answer_not_asked_of_the_engine(self):
        got = self.w.resolve("what's the percentage change?", self.names)
        self.assertEqual(got["ask"], "What is the difference in revenue between March and April?")
        self.assertEqual(got["derive"], {"percent": ["March", "April"]})
        from kivon.context import percent_line, edited_answer
        answer = ("- Revenue (USD) where Month is March: 10450 [A.xlsx #chk_1]\n- Revenue (USD) where Month is April: 11200 [A.xlsx #chk_2]\n"
                  "Difference (first minus second): -750 USD [A.xlsx #chk_1]\nComputed by Docket from the table in A.xlsx, sheet Sales.")
        self.assertEqual(percent_line(answer, ["March", "April"]), "Percentage change from March to April: +7.2% (10450 to 11200), computed from the two cited values.")
        out = edited_answer(answer, "A note.", got["derive"], False)
        self.assertTrue(out.startswith("A note.\n\n- Revenue"))
        self.assertLess(out.index("Percentage change"), out.index("Computed by Docket"))
        self.assertEqual(edited_answer("I don't know.", "A note.", got["derive"], True), "I don't know.")
        zero = answer.replace("10450", "0")
        self.assertIsNone(percent_line(zero, ["March", "April"]))
        self.assertIn("could not be worked out", edited_answer(zero, None, got["derive"], False))

    def test_measure_switch_after_difference_keeps_periods(self):
        self.w.observe("What is the difference in revenue between March and April?", False, [month("March", 10450, 6500), month("April", 11200, 7100)])
        got = self.w.resolve("Actually, let us look at expenses instead.", self.names)
        self.assertEqual(got["ask"], "What is the difference in costs between March and April?")
        self.assertIn("Costs column, not expenses", got["note"])          # the loose synonym is disclosed
        got = self.w.resolve("what about costs for the same months", self.names)
        self.assertEqual(got["ask"], "What is the difference in costs between March and April?")
        self.assertIsNone(got["note"])

    def test_measure_switch_after_one_lookup_is_one_lookup(self):
        got = self.w.resolve("What about costs?", self.names)
        self.assertEqual(got["ask"], "What were the costs in April?")

    def test_do_the_same_for_a_new_row(self):
        self.assertEqual(self.w.resolve("do the same for May", self.names)["ask"], "What was the revenue in May?")
        self.assertEqual(self.w.resolve("how does that compare to May", self.names)["ask"], "What is the difference in revenue between April and May?")

    def test_explicit_questions_are_left_alone(self):
        self.assertIsNone(self.w.resolve("What is the difference in revenue between May and June?", self.names))
        self.assertIsNone(self.w.resolve("Who can cancel the supplier agreement?", self.names))
        self.assertIsNone(self.w.resolve("tell me more about the weather", self.names))

    def test_ideas_come_from_the_cited_columns(self):
        got = self.w.resolve("What else do you think would be useful to analyze?", self.names)["say"]
        self.assertIn("costs", got)
        self.assertNotIn("customer behavior", got)
        self.assertIn("wouldn't call it profit", got)
        self.assertNotRegex(got, r"\d{4,}")                         # computes and invents no figure
        # the offered list can be accepted by position, by words, or by yes
        self.assertEqual(self.w.resolve("the first one", self.names)["ask"].split()[:3], ["What", "is", "the"])
        self.w.resolve("what else is worth looking at?", self.names)
        self.assertIn("costs", self.w.resolve("let's do the costs one", self.names)["ask"].lower())

    def test_declined_suggestions_are_not_repeated(self):
        first = self.w.resolve("what should we look at next?", self.names)["say"]
        self.assertEqual(self.w.resolve("no thanks", self.names)["say"], "Okay.")
        again = self.w.resolve("what should we look at next?", self.names)["say"]
        self.assertNotEqual(first, again)

    def test_revoked_evidence_cannot_be_recovered(self):
        got = self.w.resolve("compare them", ["Supplier-Agreement.docx"])
        self.assertIsNone(got)                                       # the sheet is gone: nothing to inherit
        self.assertEqual(self.w.rows, {})

    def test_assistant_prose_is_never_read(self):
        w = Working()
        w.observe("hello", False, [])
        self.assertIsNone(w.resolve("what is the difference between them", []))

    def test_forget_clears(self):
        self.w.forget()
        self.assertIsNone(self.w.resolve("compare them", self.names))


class AnotherSchema(unittest.TestCase):
    """The same behaviour on a sheet with different keys and columns: nothing here is specific to months or revenue."""

    def test_regions(self):
        w = Working()
        w.observe("how many units sold in north?", False, [region("North", 120, 4)])
        self.assertEqual(w.ops[-1]["measure"], "Units Sold")
        w.observe("and South", False, [region("South", 90, 7)])
        self.assertEqual(w.resolve("what is the difference between them", ["Regional-Stock.csv"])["ask"], "What is the difference in units sold between North and South?")
        got = w.resolve("what about returns", ["Regional-Stock.csv"])
        self.assertEqual(got["ask"], "What were the returns for South?")


if __name__ == "__main__":
    unittest.main()


class Wire(unittest.TestCase):
    """The daemon streams chunked HTTP; the gateway must read the final result from it and may put a note in front."""

    @staticmethod
    def stream(result: dict, split: int = 7) -> bytes:
        import json
        head = b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ntransfer-encoding: chunked\r\n\r\n"
        phase = b"event: phase\ndata: {\"phase\":\"done\"}\n\n"
        res = b"event: result\ndata: " + json.dumps(result).encode() + b"\n\n"
        def ch(b): return b"%x\r\n" % len(b) + b + b"\r\n"
        return head + ch(phase) + ch(res[:split]) + ch(res[split:]) + b"0\r\n\r\n"

    def test_result_is_read_from_chunked_stream(self):
        from kivon.gateway import parse_result
        r = {"answer": "x", "abstained": False, "citations": [{"source_display_name": "A.xlsx"}]}
        raw = self.stream(r)
        self.assertEqual(parse_result(raw)["citations"][0]["source_display_name"], "A.xlsx")
        self.assertEqual(parse_result(raw[:60]), None)

    def test_note_is_added_once_and_stream_stays_valid(self):
        from kivon.gateway import _NoteInjector, parse_result
        r = {"answer": "Costs were 5.", "abstained": False, "citations": []}
        raw = self.stream(r)
        inj, out = _NoteInjector("The sheet lists Costs."), b""
        for i in range(0, len(raw), 11):                       # arbitrary network slicing
            out += inj.feed(raw[i:i + 11])
        got = parse_result(out)
        self.assertEqual(got["answer"], "The sheet lists Costs.\n\nCosts were 5.")
        self.assertTrue(out.endswith(b"0\r\n\r\n"))
        self.assertEqual(out.count(b"event: phase"), 1)

    def test_abstentions_get_no_note(self):
        from kivon.gateway import _NoteInjector, parse_result
        raw = self.stream({"answer": "I don't know.", "abstained": True, "citations": []})
        out = _NoteInjector("n").feed(raw)
        self.assertEqual(parse_result(out)["answer"], "I don't know.")


class Persistence(unittest.TestCase):
    def setUp(self):
        import tempfile
        from kivon.conversations import Store
        self.dir = tempfile.mkdtemp()
        self.store = Store(self.dir)

    def test_turns_are_stored_as_references_and_restored(self):
        c = self.store.new()
        self.store.add_turn(c["id"], {"question": "How much revenue in March?", "answer": "10450 USD", "route": "documents",
                                      "citations": [{"source_display_name": "A.xlsx", "chunk_id": "chk_1", "label": "[A.xlsx #chk_1]"}]})
        got = self.store.get(c["id"])
        self.assertEqual(got["title"], "How much revenue in March?")
        self.assertEqual(got["turns"][0]["n"], 1)
        import json, pathlib
        self.assertNotIn("excerpt", json.dumps(got))
        self.assertEqual(oct(pathlib.Path(self.dir, c["id"] + ".json").stat().st_mode & 0o777), "0o600")

    def test_working_state_round_trips_without_any_figure(self):
        from kivon.conversations import refs
        w = Working()
        w.observe("revenue in March", False, [month("March", 10450, 6500)])
        w.observe("and April", False, [month("April", 11200, 7100)])
        import json
        blob = json.dumps(w.to_dict())
        self.assertNotRegex(blob, r"10450|11200|6500|7100")
        again = Working.from_dict(json.loads(blob))
        self.assertEqual(again.resolve("compare them", ["Harbor-Sales-2026.xlsx"])["ask"], "What is the difference in revenue between March and April?")
        self.assertEqual(refs([{"excerpt": "secret", "label": "l", "chunk_id": "c"}]), [{"chunk_id": "c", "label": "l"}])

    def test_rename_search_delete_and_bad_ids(self):
        a, b = self.store.new(), self.store.new()
        self.store.add_turn(a["id"], {"question": "Supplier notice period", "answer": "45 days"})
        self.store.rename(b["id"], "Bakery sales")
        self.assertEqual([c["id"] for c in self.store.search("notice")], [a["id"]])
        self.assertEqual([c["id"] for c in self.store.search("bakery")], [b["id"]])
        self.store.delete(a["id"])
        self.assertEqual(len(self.store.list()), 1)
        with self.assertRaises(KeyError):
            self.store.get("../../etc/passwd")

    def test_gateway_switching_isolates_conversations(self):
        from kivon.gateway import Assistant
        a = Assistant("/nonexistent", "private", store=self.store)
        first = a.conv
        a.working.observe("revenue in March", False, [month("March", 1, 2)])
        a.record(first, {"question": "revenue in March", "route": "documents", "answer": "x"})
        out = a.conversations({"action": "new"})
        self.assertNotEqual(out["current"], first)
        self.assertEqual(a.working.ops, [])                       # nothing of the old conversation is inherited
        self.assertEqual(a.document_turns, set())
        out = a.conversations({"action": "switch", "id": first})
        self.assertEqual(a.working.ops[-1]["measure"], "Revenue")
        self.assertIn("revenue in March", a.document_turns)
        self.assertEqual(len(out["turns"]), 1)
        self.assertEqual(a.conversations({"action": "switch", "id": "nope"}), {"error": "no such conversation"})
        a.conversations({"action": "delete", "id": first})
        self.assertNotEqual(a.conv, first)


class Filler(unittest.TestCase):
    def test_generic_closers_are_dropped_but_content_is_kept(self):
        from kivon.gateway import without_filler
        self.assertEqual(without_filler("That depends on your goals. Let me know more about your situation."), "That depends on your goals.")
        self.assertEqual(without_filler("Sure, go ahead. I'm here to help."), "Sure, go ahead.")
        self.assertEqual(without_filler("I'm doing well, thank you. How can I assist you today?"), "I'm doing well, thank you.")
        self.assertEqual(without_filler("How can I assist you today?"), "How can I assist you today?")      # never empties an answer
        self.assertEqual(without_filler("The notice period is 45 days. Please provide more context if it differs."), "The notice period is 45 days.")


class TaskShim(unittest.TestCase):
    """Desktop typed questions arrive as /v1/tasks. The shim must turn the gateway's own event stream into task events."""

    def fake_ask_server(self, replies):
        import socket, tempfile, threading, os
        path = os.path.join(tempfile.mkdtemp(), "g.sock")
        srv = socket.socket(socket.AF_UNIX); srv.bind(path); srv.listen(2)
        def serve():
            c, _ = srv.accept()
            c.recv(65536)
            for r in replies:
                c.sendall(r)
            c.close()
        threading.Thread(target=serve, daemon=True).start()
        return path

    def run_task(self, replies, cancel=False):
        from kivon.tasks import Tasks
        tasks = Tasks(self.fake_ask_server(replies))
        made = tasks.create({"kind": "ask", "question": "q", "history": []})
        self.assertEqual(made["state"], "running")
        out = []
        t = tasks.get(made["task_id"])
        tasks.stream(t, lambda b: out.append(b.decode()))
        return t, out

    def test_result_becomes_task_events(self):
        import json
        res = json.dumps({"answer": "ok", "abstained": False, "citations": []}).encode()
        head = b"HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\ntransfer-encoding: chunked\r\n\r\n"
        ph = b"event: phase\ndata: {\"phase\":\"retrieving\"}\n\n"
        body = b"event: result\ndata: " + res + b"\n\n"
        ch = lambda b: b"%x\r\n" % len(b) + b + b"\r\n"
        t, out = self.run_task([head, ch(ph), ch(body[:9]), ch(body[9:]), b"0\r\n\r\n"])
        text = "".join(out)
        self.assertEqual(t.state, "succeeded")
        self.assertIn('"type": "phase"', text)
        self.assertIn('"type": "result"', text)
        seqs = [json.loads(l[6:])["seq"] for l in text.split("\n") if l.startswith("data: ")]
        self.assertEqual(seqs, sorted(seqs))

    def test_plain_gateway_reply_without_chunking(self):
        import json
        res = json.dumps({"answer": "hi", "abstained": False}).encode()
        t, out = self.run_task([b"HTTP/1.0 200 OK\r\nContent-Type: text/event-stream\r\n\r\n", b"event: result\ndata: " + res + b"\n\n"])
        self.assertEqual(t.state, "succeeded")

    def test_a_dead_gateway_fails_the_task_with_a_message(self):
        t, out = self.run_task([b"HTTP/1.0 500 Oops\r\n\r\n"])
        self.assertEqual(t.state, "failed")
        self.assertIn("could not take that question", "".join(out))


class TopicContinuity(unittest.TestCase):
    def setUp(self):
        self.w = Working()
        self.names = ["Harbor-Sales-2026.xlsx", "Supplier-Agreement.docx"]
        self.w.observe("revenue in March", False, [month("March", 1, 2)])
        self.w.observe("and April", False, [month("April", 3, 4)])
        self.w.observe("who can cancel the supplier agreement", False,
                       [cite("Supplier-Agreement.docx", "Either company can cancel with 45 days of written notice.")])

    def test_go_back_to_a_document_or_an_analysis(self):
        self.assertIn("Back to the Supplier Agreement", self.w.resolve("let's go back to the agreement", self.names)["say"])
        got = self.w.resolve("go back to the earlier revenue analysis", self.names)["say"]
        self.assertIn("revenue for April", got)
        self.assertEqual(self.w.resolve("compare them", self.names)["ask"], "What is the difference in revenue between March and April?")

    def test_continue_where_we_left_off(self):
        self.assertIn("revenue for April", self.w.resolve("continue where we left off", self.names)["say"])

    def test_something_else_drops_inherited_context(self):
        self.assertIn("What would you like", self.w.resolve("let me ask something else", self.names)["say"])
        self.assertIsNone(self.w.resolve("compare them", self.names))

    def test_dropping_a_calculation_removes_only_the_last_operation(self):
        self.assertTrue(self.w.drop_last())
        self.assertEqual(self.w.ops[-1]["keys"], ["March"])

    def test_unknown_targets_are_left_to_the_router(self):
        self.assertIsNone(self.w.resolve("go back to the weather", self.names))


class NamedMeasureWins(unittest.TestCase):
    def setUp(self):
        self.w = Working()
        self.names = ["Harbor-Sales-2026.xlsx"]
        for m, r, c in (("March", 1, 2), ("April", 3, 4)):
            self.w.observe(f"what were costs in {m}", False, [month(m, r, c)])
        self.assertEqual(self.w.ops[-1]["measure"], "Costs")

    def test_an_explicit_measure_beats_the_one_last_discussed(self):
        got = self.w.resolve("what is the percentage change in revenue between those two months?", self.names)
        self.assertEqual(got["ask"], "What is the difference in revenue between March and April?")
        self.assertEqual(got["derive"], {"percent": ["March", "April"]})

    def test_less_costs_is_never_offered_the_wrong_way_round(self):
        say = self.w.resolve("what else could we analyze?", self.names)["say"]
        self.assertIn("revenue less the recorded costs", say)
        self.assertNotIn("costs less the recorded revenue", say)


class PercentGuards(unittest.TestCase):
    ANS = "- Revenue (USD) where Month is March: 10450 USD\n- Revenue (USD) where Month is April: 11200 USD\nDifference (first minus second): -750 USD\nComputed by Docket."

    def test_good(self):
        from kivon.context import percent_line
        self.assertIn("+7.2%", percent_line(self.ANS, ["March", "April"]))

    def test_unit_mismatch_refused(self):
        from kivon.context import percent_line
        self.assertIsNone(percent_line(self.ANS.replace("11200 USD", "11200 EUR"), ["March", "April"]))

    def test_engine_difference_must_follow(self):
        from kivon.context import percent_line
        self.assertIsNone(percent_line(self.ANS.replace("-750 USD", "-700 USD"), ["March", "April"]))

    def test_zero_base_refused(self):
        from kivon.context import percent_line
        self.assertIsNone(percent_line(self.ANS.replace("10450", "0").replace("-750", "-11200"), ["March", "April"]))


class SpokenWording(unittest.TestCase):
    def test_spoken_wording_is_stored_once_with_the_last_turn(self):
        import tempfile
        from kivon.conversations import Store
        with tempfile.TemporaryDirectory() as d:
            s = Store(d)
            cid = s.new()["id"]
            self.assertFalse(s.add_spoken(cid, ["x"], False))          # no turn yet
            s.add_turn(cid, {"question": "q", "answer": "full answer", "abstained": False, "citations": []})
            self.assertTrue(s.add_spoken(cid, ["April's revenue was 750 dollars higher than March's."], True))
            self.assertFalse(s.add_spoken(cid, ["again"], False))      # a duplicate report is ignored
            t = s.get(cid)["turns"][-1]
            self.assertEqual((t["spoken"], t["interrupted"]), (["April's revenue was 750 dollars higher than March's."], True))


class StoreReliability(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.d = tempfile.TemporaryDirectory()
        from kivon.conversations import Store
        self.s = Store(self.d.name)

    def tearDown(self):
        self.d.cleanup()

    def test_concurrent_writers_lose_no_turn(self):
        import threading
        cid = self.s.new()["id"]
        def go(k):
            for i in range(25):
                self.s.add_turn(cid, {"question": f"q{k}-{i}", "answer": "a", "abstained": False, "citations": []})
        ts = [threading.Thread(target=go, args=(k,)) for k in range(6)]
        [t.start() for t in ts]; [t.join() for t in ts]
        self.assertEqual(len(self.s.get(cid)["turns"]), 150)

    def test_two_store_objects_in_one_directory_never_leave_a_partial_file(self):
        import json, pathlib, threading
        from kivon.conversations import Store
        other = Store(self.d.name)
        cid = self.s.new()["id"]
        stop = threading.Event()
        def writer(st):
            while not stop.is_set():
                st.rename(cid, "x" * 50)
        ts = [threading.Thread(target=writer, args=(st,)) for st in (self.s, other)]
        [t.start() for t in ts]
        for _ in range(200):
            json.loads(pathlib.Path(self.d.name, f"{cid}.json").read_text())      # always whole, never half-written
        stop.set(); [t.join() for t in ts]

    def test_a_corrupt_file_is_set_aside_and_the_rest_still_work(self):
        import pathlib
        good = self.s.new("good")["id"]
        bad = self.s.new("bad")["id"]
        pathlib.Path(self.d.name, f"{bad}.json").write_text('{"id": "' + bad + '", "tur')
        self.assertEqual([c["id"] for c in self.s.list()], [good])
        with self.assertRaises(KeyError):
            self.s.get(bad)
        self.assertTrue(list(pathlib.Path(self.d.name).glob(f"{bad}.corrupt-*")))
        self.assertEqual(self.s.search("good")[0]["id"], good)

    def test_a_file_that_claims_another_id_is_refused(self):
        import json, pathlib
        a, b = self.s.new("a")["id"], self.s.new("b")["id"]
        pathlib.Path(self.d.name, f"{b}.json").write_text(pathlib.Path(self.d.name, f"{a}.json").read_text())
        with self.assertRaises(KeyError):
            self.s.get(b)

    def test_restart_restores_the_latest_and_deleted_stays_deleted(self):
        from kivon.conversations import Store
        a = self.s.new("first")["id"]; b = self.s.new("second")["id"]
        self.s.add_turn(b, {"question": "q", "answer": "a", "abstained": False, "citations": []})
        self.s.delete(a)
        again = Store(self.d.name)
        self.assertEqual(again.latest()["id"], b)
        with self.assertRaises(KeyError):
            again.get(a)

    def test_bad_ids_cannot_reach_other_paths(self):
        for cid in ("../x", "c/../../etc", "", "cZZ", "c" + "a" * 40):
            with self.assertRaises(KeyError):
                self.s.get(cid)


class ProseConversation(unittest.TestCase):
    """Agreements and policies: follow-ups become explicit questions about the document under discussion. Nothing here says what a
    document contains; the engine answers each question from the evidence."""
    NAMES = ["Supplier-Agreement.docx", "Distributor-Agreement.docx", "Staff-Handbook.pdf"]
    CITE = [{"source_display_name": "Supplier-Agreement.docx", "excerpt": "Payment is due within 30 days of invoice. Either party may terminate "
                                                                          "this Agreement on 45 days written notice, except during the initial term."}]

    def setUp(self):
        from kivon.context import Working
        self.w = Working()
        self.w.observe("What are the payment terms in the supplier agreement?", False, self.CITE)

    def ask(self, q):
        return self.w.resolve(q, self.NAMES)

    def test_topic_is_the_users_own_words(self):
        from kivon.context import topic_of
        self.assertEqual(topic_of("What are the payment terms in the supplier agreement?"), "payment terms")
        self.assertEqual(self.w.sections[0]["topic"], "payment terms")

    def test_exceptions_and_scope_and_hypothetical(self):
        self.assertEqual(self.ask("Are there any exceptions?")["ask"], "Are there any exceptions to payment terms in Supplier-Agreement.docx?")
        self.assertEqual(self.ask("Does that apply to everyone?")["ask"], "Who does payment terms in Supplier-Agreement.docx apply to?")
        self.assertEqual(self.ask("What happens if we terminate early?")["ask"],
                         "What does Supplier-Agreement.docx say about what happens if a party terminates early?")

    def test_go_back_to_an_earlier_section(self):
        self.w.observe("What is the notice period for termination?", False, self.CITE)
        got = self.ask("Go back to the payment terms")
        self.assertEqual(got["ask"], "What are the payment terms in the supplier agreement?")

    def test_compare_with_the_other_agreement(self):
        got = self.ask("Compare that with the other agreement")
        self.assertEqual(got["ask"], "Compare payment terms in Supplier-Agreement.docx with payment terms in Distributor-Agreement.docx.")

    def test_compare_with_nothing_to_compare_says_so(self):
        from kivon.context import Working
        w = Working(); w.observe("What are the payment terms in the supplier agreement?", False, self.CITE)
        self.assertIn("don't see another document", w.resolve("compare that with the other agreement", ["Supplier-Agreement.docx"])["say"])

    def test_suggestions_come_from_the_retrieved_passages_only(self):
        got = self.ask("What else should I investigate?")
        self.assertIn("termination conditions", got["say"])
        self.assertNotIn("payment terms in the Supplier", got["say"])     # already covered, not offered again
        self.assertIn("notice period", got["say"])
        self.assertNotIn("liability", got["say"])                # nothing in the retrieved text mentions it
        self.assertIn("only from those passages", got["say"])
        asked = self.ask("the first one")
        self.assertTrue(asked["ask"].startswith("What are the termination conditions"))

    def test_a_revoked_document_leaves_no_context(self):
        self.assertIsNone(self.w.resolve("Are there any exceptions?", ["Staff-Handbook.pdf"]))
        self.assertEqual(self.w.sections, [])

    def test_saved_state_has_no_passage_text(self):
        import json
        saved = json.dumps(self.w.to_dict())
        self.assertNotIn("30 days", saved)
        self.assertNotIn("written notice", saved)
        from kivon.context import Working
        self.assertEqual(Working.from_dict(self.w.to_dict()).sections[0]["topic"], "payment terms")


class KeepWarm(unittest.TestCase):
    def test_only_empty_requests_are_sent_and_an_unloaded_model_is_not_reloaded(self):
        import http.server, threading, json
        from kivon import common
        log = []
        loaded = {"v": True}

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_GET(self):
                body = json.dumps({"models": [{"name": common.CONFIG["model"]["name"]}] if loaded["v"] else []}).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            def do_POST(self):
                n = int(self.headers["Content-Length"]); log.append(json.loads(self.rfile.read(n)))
                self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"{}")
        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        old = common.CONFIG["model"]["ollama_url"]
        common.CONFIG["model"]["ollama_url"] = f"http://127.0.0.1:{srv.server_port}"
        stop = threading.Event()
        try:
            t = common.keep_warm(20, stop)
            import time; time.sleep(0.5)
            self.assertTrue(log and all(b["prompt"] == "" and b["keep_alive"] == "20m" for b in log), log)
        finally:
            stop.set(); srv.shutdown(); common.CONFIG["model"]["ollama_url"] = old
