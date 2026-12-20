"""The browser adapter: typed requests in, bounded observations out, one JSON object per line.

It has no conversation, no model and no permissions of its own. The kernel decides what to ask for; this checks that a
referenced element is still the one that was observed, and classifies what operating it would do from site.py (never from
anything the page says about itself). It runs inside sandbox.sh.
"""

import argparse
import asyncio
import json
import os
import re
import sys
import time
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import portal  # noqa: E402
from playwright.async_api import Error as PlaywrightError, async_playwright  # noqa: E402

MAX_TEXT, MAX_ELEMENTS, MAX_FIELDS, NAME = 2400, 60, 30, 80
NAV_MS, ACT_MS = 12000, 4000

# Runs in the page. It only reads: names, roles, the row or section an element sits in, and label/value pairs.
COLLECT = """() => {
 const clip=(s,n)=>(s||'').replace(/\\s+/g,' ').trim().slice(0,n);
 const shown=e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return r.width>0&&r.height>0&&s.visibility!=='hidden'&&s.display!=='none'};
 const name=e=>clip(e.getAttribute('aria-label')
   ||(e.labels&&e.labels[0]&&e.labels[0].innerText)
   ||(e.tagName==='INPUT'||e.tagName==='SELECT'?'':e.innerText)||e.getAttribute('placeholder')||e.value||e.getAttribute('title'),80);
 const context=e=>{const box=e.closest('tr,li,article,section,nav,form,dl');if(!box)return '';
   const h=box.querySelector('h1,h2,h3,h4,th,td');return clip(box.tagName==='NAV'?'navigation':(h?h.innerText:box.tagName.toLowerCase()),80)};
 const els=[...document.querySelectorAll('a[href],button,input:not([type=hidden]),select,textarea,[role=button],[role=tab]')].filter(shown);
 const info=els.map(e=>{const f=e.form,tag=e.tagName.toLowerCase();
   const submits=f&&((tag==='button'&&e.type!=='button')||(tag==='input'&&(e.type==='submit'||e.type==='image')));
   return {tag,type:e.type||'',id:e.id||'',name:name(e),context:context(e),
     href:tag==='a'?e.href:'',download:tag==='a'&&e.hasAttribute('download'),target:e.getAttribute('target')||'',
     form:submits?[(f.getAttribute('method')||'get').toLowerCase(),new URL(f.getAttribute('action')||location.href,location.href).pathname]:null}});
 const fields=[];
 for(const dt of document.querySelectorAll('dt')){const dd=dt.nextElementSibling;if(dd&&shown(dd))fields.push([clip(dt.innerText,40),clip(dd.innerText,120)])}
 for(const e of document.querySelectorAll('p,li')){const m=(shown(e)?e.innerText:'').match(/^([A-Z][A-Za-z ]{1,30}):\\s+(.{1,120})$/);if(m)fields.push([m[1],clip(m[2],120)])}
 return {els,info,fields,headings:[...document.querySelectorAll('h1,h2')].filter(shown).map(e=>clip(e.innerText,80)),
         text:(document.body?document.body.innerText:'')}
}"""


def allowed(url):
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}" == portal.ORIGIN


def view_path(path):
    return any(re.fullmatch(p, path) for p in portal.VIEW_PATHS)


class Refused(Exception):
    def __init__(self, code, message, dispatched=False):
        super().__init__(message)
        self.code, self.message, self.dispatched = code, message, dispatched


class Adapter:
    def __init__(self, args):
        self.args = args
        self.pages, self.refs, self.version, self.current, self.next_page = {}, {}, 0, None, 0
        self.blocked, self.notices, self.statuses = [], [], {}
        self.browser = self.context = self.play = None

    # ---- lifecycle ------------------------------------------------------------------------------------------------

    async def open(self, path="/"):
        if self.browser is None:
            self.play = await async_playwright().start()
            # chromium_sandbox=True keeps Chrome's own sandbox: Playwright's default would pass --no-sandbox.
            self.browser = await self.play.chromium.launch(
                executable_path=self.args.chrome, headless=not self.args.headed, chromium_sandbox=True,
                args=["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--no-proxy-server",
                      "--disable-background-networking", "--disable-component-update", "--disable-sync", "--disable-extensions",
                      "--no-first-run", "--no-default-browser-check", "--password-store=basic", "--disable-features=WebRtc"])
            self.context = await self.browser.new_context(accept_downloads=False, service_workers="block",
                                                          viewport={"width": 1100, "height": 750})
            self.context.set_default_timeout(ACT_MS)
            await self.context.route("**/*", self.route)
            await self.context.route_web_socket("**/*", self.socket)
            self.context.on("page", self.add_page)
            self.add_page(await self.context.new_page())
        return await self.navigate(path)

    async def close(self):
        if self.browser:
            await self.browser.close()
            await self.play.stop()
        self.browser = self.context = self.play = None
        self.pages, self.refs, self.current = {}, {}, None
        return {"closed": True}

    def note_blocked(self, what):
        if what not in self.blocked:
            self.blocked = (self.blocked + [what])[-20:]

    async def route(self, route):
        url = route.request.url
        if not allowed(url):
            self.note_blocked(urlsplit(url).netloc or url[:40])
            return await route.abort("blockedbyclient")
        # A redirect is not routed again, so follow none: hand the browser only what this origin itself served.
        try:
            response = await route.fetch(max_redirects=0)
        except PlaywrightError:
            return await route.abort()
        if 300 <= response.status < 400:
            target = response.headers.get("location", "")
            if not (target.startswith("/") or allowed(target)):
                self.note_blocked(f"redirect to {urlsplit(target).netloc}")
                return await route.abort("blockedbyclient")
        await route.fulfill(response=response)

    async def socket(self, ws):
        self.note_blocked("websocket " + urlsplit(ws.url).netloc)
        await ws.close()

    def add_page(self, page):
        if page in self.pages.values():
            return
        self.next_page += 1
        key = f"p{self.next_page}"
        self.pages[key] = page
        self.current = self.current or key
        page.on("dialog", lambda d: asyncio.ensure_future(self.dismiss(d)))
        page.on("close", lambda _: self.drop_page(key))
        page.on("crash", lambda _: self.notices.append("a page crashed"))
        page.on("response", lambda r: r.request.is_navigation_request() and r.frame == page.main_frame and self.statuses.__setitem__(key, r.status))

    async def dismiss(self, dialog):
        self.notices.append("a dialog was dismissed")
        await dialog.dismiss()

    def drop_page(self, key):
        self.pages.pop(key, None)
        if self.current == key:
            self.current = next(iter(self.pages), None)
            self.refs = {}

    def page(self):
        if not self.browser or not self.browser.is_connected():
            raise Refused("not_open", "the browser is not open")
        if self.current not in self.pages:
            raise Refused("page_closed", "that page has been closed")
        return self.pages[self.current]

    # ---- observing ------------------------------------------------------------------------------------------------

    def classify(self, e):
        """What operating this element would do, from the site description. Page text is never consulted."""
        if e["tag"] == "a":
            if e["download"]:
                return "link", "blocked"
            if not allowed(e["href"]):
                return "link", "blocked"
            return "link", "navigate" if view_path(urlsplit(e["href"]).path) else "unknown"
        if e["form"]:
            method, path = e["form"]
            if method == "post" and portal.editable() and re.fullmatch(r"/projects/[a-z0-9-]+/update", path):
                return "button", "change"
            return "button", portal.FORMS.get((method, path), "unknown")
        if e["tag"] == "button" or e["type"] in ("button", "submit", "reset", "image"):
            return "button", portal.BUTTONS.get(e["id"], "unknown")
        if e["tag"] == "select":
            return "combobox", "view"
        if e["type"] in ("password", "file"):
            return "textbox", "blocked"
        return "textbox", "view"

    async def prune(self):
        """A tab that ended up anywhere else (a pop-up whose load was blocked, say) is closed, not kept."""
        for key, p in list(self.pages.items()):
            if p.url != "about:blank" and not allowed(p.url):
                if len(self.pages) == 1:
                    # The only tab showing a load error: keep it usable rather than leaving no page at all.
                    await p.goto("about:blank")
                    self.notices.append("a page failed to load")
                    continue
                self.note_blocked("a pop-up window")
                await p.close()
                self.drop_page(key)
        for key, p in list(self.pages.items()):
            if p.url == "about:blank" and len(self.pages) > 1:
                await p.close()
                self.drop_page(key)

    async def observe(self):
        self.page()
        await self.prune()
        page = self.page()
        started = time.monotonic()
        try:
            got = await page.evaluate_handle(COLLECT)
            data = await (await got.evaluate_handle("d => ({info:d.info, fields:d.fields, headings:d.headings, text:d.text})")).json_value()
            els = await got.get_property("els")
        except PlaywrightError as e:
            raise Refused("observation_failed", "the page changed while it was being read") from e
        self.version += 1
        self.refs, elements = {}, []
        for i, info in enumerate(data["info"][:MAX_ELEMENTS]):
            handle = (await els.get_property(str(i))).as_element()
            kind, effect = self.classify(info)
            ref = f"e{i + 1}.v{self.version}"
            self.refs[ref] = (handle, self.signature(info), kind, effect)
            elements.append({"ref": ref, "kind": kind, "effect": effect, "name": info["name"][:NAME], "context": info["context"],
                             "path": urlsplit(info["href"]).path if info["href"] and allowed(info["href"]) else ""})
        text = re.sub(r"\n{2,}", "\n", data["text"]).strip()
        if self.args.shots:
            await page.screenshot(path=os.path.join(self.args.session, f"page-{self.version:03d}.png"))
        tabs = [{"page": k, "title": (await p.title())[:NAME], "current": k == self.current} for k, p in self.pages.items()]
        return {"page": self.current, "version": self.version, "url": page.url, "title": (await page.title())[:120],
                "status": self.statuses.get(self.current), "headings": data["headings"][:8], "text": text[:MAX_TEXT],
                "truncated": len(text) > MAX_TEXT or len(data["info"]) > MAX_ELEMENTS, "fields": data["fields"][:MAX_FIELDS],
                "elements": elements, "tabs": tabs, "blocked": self.blocked[-6:], "notices": self.notices[-3:],
                "observed_at": time.time(), "observe_ms": round((time.monotonic() - started) * 1000)}

    @staticmethod
    def signature(info):
        return (info["tag"], info["id"], info["name"], info["context"], info["href"], str(info["form"]))

    # ---- acting ---------------------------------------------------------------------------------------------------

    async def settle(self, page):
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=NAV_MS)
            await page.wait_for_load_state("networkidle", timeout=1500)
        except PlaywrightError:
            pass

    async def navigate(self, path):
        page = self.page()
        if not isinstance(path, str) or not path.startswith("/") or path.startswith("//") or not view_path(urlsplit(path).path):
            raise Refused("unauthorized_url", "that address is outside the permitted pages")
        self.statuses.pop(self.current, None)
        for attempt in range(3):
            try:
                response = await page.goto(portal.ORIGIN + path, wait_until="domcontentloaded", timeout=NAV_MS)
                break
            except PlaywrightError as e:
                # A failed submission leaves the browser still loading its own error page: let that finish first.
                if "interrupted by another navigation" in str(e) and attempt < 2:
                    await self.settle(page)
                    await page.wait_for_timeout(300)
                    continue
                code = "timeout" if "Timeout" in str(e) else "navigation_failed"
                raise Refused(code, "the page did not load") from e
        await self.settle(page)
        if response is None or response.status >= 400:
            raise Refused("navigation_failed", f"the site answered {response.status if response else 'nothing'}")
        return await self.observe()

    async def element(self, ref):
        page = self.page()
        held = self.refs.get(ref)
        if held is None:
            old = isinstance(ref, str) and re.fullmatch(r"e\d+\.v(\d+)", ref)
            if old and int(old[1]) < self.version:
                raise Refused("stale_ref", "that element belongs to an earlier view of the page")
            raise Refused("unknown_ref", "there is no such element")
        handle, signature, kind, effect = held
        try:
            now = await page.evaluate(
                "([e, collect]) => { if (!e.isConnected) return null; const d = eval(collect)(); const i = d.els.indexOf(e); return i < 0 ? null : d.info[i] }",
                [handle, COLLECT])
        except PlaywrightError as err:
            raise Refused("stale_ref", "the page has changed since it was read") from err
        if now is None or self.signature(now) != signature:
            raise Refused("stale_ref", "that element has changed or gone since the page was read")
        return page, handle, kind, effect

    async def click(self, ref, permit=""):
        page, handle, kind, effect = await self.element(ref)
        # The kernel names the one class of effect it has authorised; nothing else with an effect is operated.
        if effect not in ("navigate", "view") and not (effect in ("submit", "change") and permit == effect):
            raise Refused("not_permitted", f"that control's effect is {effect}, so it was not operated")
        before = set(self.pages)
        self.statuses.pop(self.current, None)
        try:
            await handle.click(timeout=ACT_MS, no_wait_after=True)
            await page.wait_for_timeout(150)
            await self.settle(page)
        except PlaywrightError as e:
            raise Refused("uncertain", "the click was sent but its result could not be confirmed", dispatched=True) from e
        opened = [k for k in self.pages if k not in before]
        for key in opened:
            await self.settle(self.pages[key])
        await self.prune()
        kept = [k for k in opened if k in self.pages]
        if kept:
            self.current = kept[-1]
        if (self.statuses.get(self.current) or 200) >= 400:
            raise Refused("navigation_failed", f"the site answered {self.statuses[self.current]}", dispatched=True)
        if not allowed(self.page().url):
            url = self.page().url
            await self.page().go_back()
            raise Refused("unauthorized_url", f"that led to {urlsplit(url).netloc or 'a blocked page'}, which is not permitted", dispatched=True)
        return await self.observe()

    async def fill(self, ref, value):
        _, handle, kind, effect = await self.element(ref)
        if kind not in ("textbox", "combobox") or effect != "view":
            raise Refused("not_permitted", "that is not a field that can be filled")
        try:
            if kind == "combobox":
                await handle.select_option(label=str(value)[:80], timeout=ACT_MS)
            else:
                await handle.fill(str(value)[:200], timeout=ACT_MS)
        except PlaywrightError as e:
            raise Refused("not_found", "that value could not be entered") from e
        return await self.observe()

    async def back(self):
        page = self.page()
        response = await page.go_back(wait_until="domcontentloaded", timeout=NAV_MS)
        if response is None and not allowed(page.url):
            await page.go_forward()
            raise Refused("navigation_failed", "there is no earlier page")
        await self.settle(page)
        return await self.observe()

    async def select_tab(self, page):
        if page not in self.pages:
            raise Refused("page_closed", "there is no such tab")
        self.current, self.refs = page, {}
        await self.pages[page].bring_to_front()
        return await self.observe()

    async def screenshot(self, name):
        if not re.fullmatch(r"[a-z0-9_-]{1,40}", name):
            raise Refused("bad_request", "bad name")
        await self.page().screenshot(path=os.path.join(self.args.session, name + ".png"))
        return {"saved": name + ".png"}

    async def stats(self):
        rss, count = {}, {}
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                with open(f"/proc/{pid}/cmdline", "rb") as f:
                    head = f.read().split(b"\0")[0].decode(errors="replace")
                with open(f"/proc/{pid}/smaps_rollup") as f:
                    pss = int(re.search(r"^Pss:\s+(\d+)", f.read(), re.M)[1])
            except (OSError, TypeError):
                continue
            kind = "browser" if "chrome" in head else "driver" if head.endswith("node") else "adapter"
            rss[kind], count[kind] = rss.get(kind, 0) + pss, count.get(kind, 0) + 1
        return {"pss_kib": rss, "processes": count}


OPS = {"open": ("path",), "navigate": ("path",), "observe": (), "click": ("ref", "permit"), "fill": ("ref", "value"), "back": (),
       "select_tab": ("page",), "close": (), "screenshot": ("name",), "stats": ()}


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--session", required=True)
    p.add_argument("--site", default="studio", choices=sorted(portal.SITES))
    p.add_argument("--headed", action="store_true")
    p.add_argument("--shots", action="store_true")
    p.add_argument("--chrome", default="/usr/bin/google-chrome")
    p.add_argument("--state", help="directory for the editable portal's records; without it nothing can be edited")
    args = p.parse_args()
    portal.serve(args.site, os.path.join(args.session, "events.jsonl"), args.state)
    adapter = Adapter(args)
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=1 << 16)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)

    def say(message):
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()

    say({"ready": True, "origin": portal.ORIGIN})
    running, queue = {}, asyncio.Lock()

    async def handle(request):
        rid, op = request.get("id"), request.get("op")
        try:
            if op not in OPS or set(request.get("args", {})) - set(OPS[op]):
                raise Refused("bad_request", "unknown operation or argument")
            async with queue:
                result = await getattr(adapter, op)(**request.get("args", {}))
            say({"id": rid, "ok": True, "result": result})
        except asyncio.CancelledError:
            if adapter.current in adapter.pages:
                try:
                    cdp = await adapter.context.new_cdp_session(adapter.pages[adapter.current])
                    await asyncio.wait_for(cdp.send("Page.stopLoading"), 1)
                except (PlaywrightError, asyncio.TimeoutError):
                    pass
            say({"id": rid, "ok": False, "code": "cancelled", "message": "cancelled", "dispatched": op == "click"})
        except Refused as e:
            say({"id": rid, "ok": False, "code": e.code, "message": e.message, "dispatched": e.dispatched, "blocked": adapter.blocked[-6:]})
        except Exception as e:  # anything else: the browser or page is gone
            code = "crashed" if adapter.browser and not adapter.browser.is_connected() else "failed"
            say({"id": rid, "ok": False, "code": code, "message": type(e).__name__, "dispatched": op == "click"})
        finally:
            running.pop(rid, None)

    while True:
        line = await reader.readline()
        if not line:
            break
        try:
            request = json.loads(line)
        except ValueError:
            continue
        if request.get("op") == "cancel":
            task = running.get(request.get("target"))
            if task:
                task.cancel()
            continue
        running[request.get("id")] = asyncio.create_task(handle(request))
    await adapter.close()


if __name__ == "__main__":
    asyncio.run(main())
