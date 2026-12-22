"""Approves BINUS CMS digital content as Head of Department.

Goes to CMS > Course Development > Digital Content > Entry Digital Content Approval on acadservices, sets the
running period and department, and for every course approves each item that is "Approved by Reviewer":
ticks every component, writes OK in every comment and in the note, and clicks Approve.
Sign-in reuses the binus-ae settings (BINUS email in ~/.binus-ae/config.env, password in the keychain).
"""

import argparse
import logging
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import keyring
from dotenv import load_dotenv
from keyring.errors import KeyringError
from playwright.sync_api import Error as PWError
from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

BASE = "https://acadservices.apps.binus.ac.id"
MASTER = f"{BASE}/newLecturer/#/cms/entrydigitalcontentapprovalmaster"
HOME = Path(os.getenv("BINUS_DC_HOME", "~/.binus-dc")).expanduser()
AE_CONFIG = Path(os.getenv("BINUS_AE_HOME", "~/.binus-ae")).expanduser() / "config.env"
LOGS = HOME / "logs"
PENDING = "Approved by Reviewer"
TEXT = "OK"

log = logging.getLogger("binus_dc")

JS_SETTLED = r"""() => {
  if (window.jQuery && jQuery.active > 0) return false;
  return ![...document.querySelectorAll('body *')].some(e => e.children.length === 0 && e.offsetParent !== null
    && /^Loading\.\.\./.test((e.innerText || '').trim()));
}"""

JS_CHOOSE = r"""([name, text]) => {
  const s = document.querySelector(`select[name="${name}"]`);
  const o = s && [...s.options].find(o => o.text.trim() === text);
  if (!o) return false;
  if (s.value !== o.value) jQuery(s).val(o.value).trigger('change').trigger('chosen:updated');
  return true;
}"""

JS_SELECTED = r"""name => { const s = document.querySelector(`select[name="${name}"]`);
  return s && s.selectedIndex >= 0 ? s.options[s.selectedIndex].text.trim() : null; }"""

JS_COURSES = r"""() => [...document.querySelectorAll('#tblCourseData tbody tr')].flatMap(tr => {
  const c = tr.querySelector('td.course'), a = tr.querySelector('a.view');
  return tr.offsetParent !== null && c && a ? [{course: c.innerText.trim(), progress: (tr.querySelector('td.progress') || {}).innerText || ''}] : [];
})"""

JS_ITEMS = r"""() => [...document.querySelectorAll('#tblSubmission tbody tr')].flatMap(tr => {
  const t = tr.querySelector('td.title'), s = tr.querySelector('td.status');
  return tr.offsetParent !== null && t && s ? [{title: t.innerText.trim(), status: s.innerText.trim(),
    date: (tr.querySelector('td.submitDate') || {}).innerText || ''}] : [];
})"""

JS_APPROVALS = r"""() => [...document.querySelectorAll('#tblApproval tr.approval-item')].filter(tr => tr.offsetParent !== null)
  .map(tr => [...tr.querySelectorAll(':scope > td')].map(td => td.innerText.trim()))"""

JS_FORM_READY = r"""() => {
  const rows = [...document.querySelectorAll('#tblComponent tbody tr')].filter(tr => tr.offsetParent !== null && tr.querySelector('input[type=checkbox]'));
  return rows.length > 0 && rows.every(tr => !tr.querySelector('input[type=checkbox]').disabled
    && !tr.querySelector('textarea').disabled && !tr.querySelector('textarea').readOnly && tr.querySelector('textarea').value === '');
}"""

JS_FILL = r"""text => {
  const set = (el, v) => { el.value = v; ['input', 'keyup', 'change', 'blur'].forEach(e => el.dispatchEvent(new Event(e, {bubbles: true}))); };
  const rows = [...document.querySelectorAll('#tblComponent tbody tr')].filter(tr => tr.offsetParent !== null && tr.querySelector('input[type=checkbox]'));
  rows.forEach(tr => { const c = tr.querySelector('input[type=checkbox]'); if (!c.checked) c.click(); set(tr.querySelector('textarea'), text); });
  set(document.querySelector('#txtRemark'), text);
  return rows.map(tr => [tr.querySelector('td.component').innerText.trim(), tr.querySelector('input[type=checkbox]').checked,
                         tr.querySelector('textarea').value]).concat([['Note', true, document.querySelector('#txtRemark').value]]);
}"""


def resolve_period(page, wanted):
    """'2027, odd', '2027 Odd', '2027, Odd Semester' or the code '2710' -> the option text '2027, Odd Semester'."""
    opts = page.locator('select[name="Period"] option').evaluate_all(
        "os => os.map(o => ({v: o.value.trim(), t: o.textContent.trim()}))")
    norm = lambda s: re.sub(r"semester|[\s,]", "", s.lower())
    for o in opts:
        if wanted.strip() in (o["v"], o["t"]) or norm(o["t"]) == norm(wanted):
            return o["t"]
    raise RuntimeError(f"Running period not found: {wanted!r} (e.g. {opts[0]['t']!r})")


class Bot:
    def __init__(self, page, args):
        self.page = page
        self.args = args
        self.dialogs: list[str] = []
        self.stats = {"approved": 0, "skipped": 0, "errors": 0}
        page.on("dialog", self._on_dialog)

    def _on_dialog(self, d):
        log.info("  popup: %s", d.message.strip())
        self.dialogs.append(d.message)
        try:
            d.accept()
        except PWError:
            pass

    def settle(self, timeout=60000):
        p = self.page
        p.wait_for_timeout(400)
        try:
            p.wait_for_function(JS_SETTLED, timeout=timeout, polling=250)
        except PWTimeout:
            log.warning("  page did not settle in time")
        except PWError:
            p.wait_for_timeout(1000)
        p.wait_for_timeout(300)

    def dismiss_modals(self):
        for name in ("Ok", "OK", "Yes"):
            btn = self.page.get_by_role("button", name=name, exact=True)
            for i in range(btn.count()):
                if btn.nth(i).is_visible():
                    btn.nth(i).click()
                    self.settle()

    # ---------- course list ----------

    def open_master(self):
        p, a = self.page, self.args
        p.goto(MASTER, wait_until="domcontentloaded")
        p.locator('select[name="Period"]').wait_for(state="attached", timeout=60000)
        self.settle()
        a.period = resolve_period(p, a.period)
        if not p.evaluate(JS_CHOOSE, ["Period", a.period]):
            raise RuntimeError(f"Running period not found: {a.period}")
        self.settle()
        end = time.time() + 30
        while not p.evaluate(JS_CHOOSE, ["DEPARTMENT", a.department]):
            if time.time() > end:
                raise RuntimeError(f"Department not found: {a.department}")
            p.wait_for_timeout(500)
        self.settle()
        got = (p.evaluate(JS_SELECTED, "Period"), p.evaluate(JS_SELECTED, "DEPARTMENT"))
        if got != (a.period, a.department):
            raise RuntimeError(f"Filter did not stick: {got}")
        p.locator("input.btnSubmit:visible").first.click()
        self.settle()
        p.wait_for_function("() => document.querySelectorAll('#tblCourseData tbody tr').length > 0")
        self.settle()
        return p.evaluate(JS_COURSES)

    def open_course(self, course):
        p = self.page
        self.open_master()
        row = p.locator("#tblCourseData tbody tr").filter(
            has=p.locator("td.course", has_text=re.compile(rf"^\s*{re.escape(course)}\s*$")))
        row.locator("a.view").first.click()
        p.wait_for_url(re.compile(r"entryDigitalContent/approval"), timeout=60000)
        p.locator("#tblSubmission").wait_for(state="attached", timeout=60000)
        self.settle()
        length = p.locator("select[name$='_length']:visible").first
        if length.count() and length.input_value() != "100":
            length.evaluate("el => jQuery(el).val('100').trigger('change')")
            self.settle()

    # ---------- one item ----------

    def approve_item(self, item):
        p = self.page
        title = item["title"]
        row = p.locator("#tblSubmission tbody tr").filter(
            has=p.locator("td.title", has_text=re.compile(rf"^\s*{re.escape(title)}\s*$"))).filter(
            has=p.locator("td.status", has_text=PENDING))
        if not row.count():
            log.warning("    %s: row not found", title)
            self.stats["errors"] += 1
            return
        row.first.locator("a.view").click()
        self.settle()
        p.wait_for_function("() => [...document.querySelectorAll('#tblApproval tr.approval-item')].some(tr => tr.offsetParent !== null)")
        approvals = {r[0]: r[1] for r in p.evaluate(JS_APPROVALS) if len(r) >= 2}
        if approvals.get("Reviewer") != "Approved" or approvals.get("Head Of Department") not in ("-", ""):
            log.info("    %s: skipped (approvals: %s)", title, approvals)
            self.stats["skipped"] += 1
            return
        hod = p.locator("#tblApproval tr.approval-item:visible").filter(has_text="Head Of Department")
        hod.locator("a.edit").first.click()
        p.wait_for_function(JS_FORM_READY, timeout=30000)
        filled = p.evaluate(JS_FILL, TEXT)
        if not all(ok and v == TEXT for _, ok, v in filled):
            raise RuntimeError(f"form not filled: {filled}")
        if self.args.dry_run:
            log.info("    %s: would approve (dry run)", title)
            self.stats["approved"] += 1
            return
        before = len(self.dialogs)
        p.locator("#btnApprove").click()
        self.settle()
        self.dismiss_modals()
        end = time.time() + 30
        while time.time() < end:
            still = [i for i in p.evaluate(JS_ITEMS) if i["title"] == title and i["status"] == PENDING]
            if not still:
                break
            p.wait_for_timeout(500)
        else:
            raise RuntimeError(f"status did not change after Approve (popups: {self.dialogs[before:]})")
        log.info("    %s: approved", title)
        self.stats["approved"] += 1

    def run(self):
        courses = self.open_master()
        if self.args.course:
            courses = [c for c in courses if self.args.course.lower() in c["course"].lower()]
        log.info("%d course(s) for %s / %s", len(courses), self.args.period, self.args.department)
        for c in courses:
            course = c["course"]
            try:
                self.open_course(course)
            except Exception as e:
                log.error("%s: could not open (%s)", course, e)
                self.stats["errors"] += 1
                continue
            items = self.page.evaluate(JS_ITEMS)
            pending = [i for i in items if i["status"] == PENDING]
            other = sorted({i["status"] for i in items if i["status"] not in (PENDING, "Completed")})
            log.info("%s: %d item(s), %d awaiting HoD%s", course, len(items), len(pending),
                     f"; other statuses: {', '.join(other)}" if other else "")
            if self.args.limit:
                pending = pending[: self.args.limit]
            for item in pending:
                try:
                    self.approve_item(item)
                except Exception as e:
                    log.error("    %s: %s", item["title"], str(e).splitlines()[0])
                    self.stats["errors"] += 1
                if item is not pending[-1]:
                    self.open_course(course)


# ---------- sign-in ----------

def on_app(page):
    u = urlparse(page.url)
    if not ((u.hostname or "").startswith("acadservices") and u.path.startswith("/newLecturer")):
        return False
    try:
        marker = page.get_by_text(re.compile(r"Server Time", re.I)).first
        return marker.count() > 0 and marker.is_visible()
    except PWError:
        return False


def handle_microsoft(page, email, password, tries):
    def vis(sel):
        loc = page.locator(sel).first
        return loc if loc.count() and loc.is_visible() else None

    tile = vis(f'[data-test-id="{email}"]') or vis(f'#tilesHolder :text("{email}")')
    if tile:
        log.info("Microsoft: picking account tile")
        tile.click()
        return
    email_sel = 'input[name="loginfmt"]:not(.moveOffScreen)'
    pw_sel = 'input[name="passwd"]:not(.moveOffScreen)'
    nxt = vis("#idSIButton9")
    em = vis(email_sel)
    if em and tries["email"] < 2:
        log.info("Microsoft: entering email")
        tries["email"] += 1
        em.fill(email)
        nxt.click() if nxt else em.press("Enter")
        page.locator(pw_sel).first.wait_for(timeout=15000)
        return
    pw = vis(pw_sel)
    if pw and password and tries["pw"] < 2:
        log.info("Microsoft: entering password")
        tries["pw"] += 1
        pw.fill(password)
        nxt.click() if nxt else pw.press("Enter")
        pw.wait_for(state="hidden", timeout=15000)
        return
    kmsi = page.get_by_text(re.compile(r"Stay signed in", re.I)).first
    if nxt and tries["kmsi"] < 3 and kmsi.count() and kmsi.is_visible():
        log.info("Microsoft: stay signed in -> Yes")
        tries["kmsi"] += 1
        nxt.click()
        nxt.wait_for(state="hidden", timeout=15000)


def login(page, email, password, timeout=300):
    page.goto(f"{BASE}/newDefault/login.html", wait_until="domcontentloaded")
    tries = {"email": 0, "pw": 0, "kmsi": 0}
    waited = False
    end = time.time() + timeout
    while time.time() < end:
        try:
            if "dashboard" in page.url and on_app(page):
                log.info("Logged in.")
                return
            host = urlparse(page.url).hostname or ""
            if host.startswith("acadservices"):
                btn = page.get_by_text(re.compile(r"^\s*login\s*$", re.I))
                if btn.count() and btn.first.is_visible():
                    btn.first.click()
                    page.wait_for_timeout(2000)
            elif "microsoft" in host or "live.com" in host:
                handle_microsoft(page, email, password, tries)
            if tries["pw"] and not waited:
                log.info("Waiting for sign-in to finish (approve MFA on your phone if asked)...")
                waited = True
        except PWError:
            pass
        page.wait_for_timeout(500)
    raise RuntimeError("Login did not complete in time")


def saved_password(email):
    if "BINUS_PASSWORD" in os.environ:
        return os.environ["BINUS_PASSWORD"]
    try:
        return keyring.get_password("binus-ae", f"fs:{email}") or ""
    except KeyringError:
        return ""


def main():
    ap = argparse.ArgumentParser(prog="binus-dc", description=__doc__.splitlines()[0])
    ap.add_argument("--period", default="2026, Even Semester", help='e.g. "2027, odd", "2026 even" or "2026, Even Semester"')
    ap.add_argument("--department", default="Data Science")
    ap.add_argument("--course", help="Only courses whose name contains this text")
    ap.add_argument("--limit", type=int, default=0, help="At most N items per course")
    ap.add_argument("--dry-run", action="store_true", help="Fill the form but never click Approve")
    ap.add_argument("--headless", action="store_true")
    args = ap.parse_args()

    load_dotenv(AE_CONFIG)
    HOME.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S",
                        handlers=[logging.StreamHandler(sys.stdout),
                                  logging.FileHandler(LOGS / f"{datetime.now():%Y-%m-%d}.log")])
    email = os.getenv("BINUS_EMAIL", "").strip()
    if not email:
        sys.exit("BINUS_EMAIL not set (run `binus-ae setup` or export BINUS_EMAIL).")
    browser = os.getenv("BINUS_AE_BROWSER", "webkit").strip() or "webkit"
    engine, channel = {"webkit": ("webkit", None), "chromium": ("chromium", None), "chrome": ("chromium", "chrome")}[browser]

    with sync_playwright() as pw:
        ctx = getattr(pw, engine).launch_persistent_context(
            str(HOME / f"profile-{browser}"), channel=channel, headless=args.headless,
            viewport={"width": 1440, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(30000)
        bot = Bot(page, args)
        try:
            login(page, email, saved_password(email))
            bot.run()
        finally:
            log.info("Done%s: %s", " (dry run)" if args.dry_run else "", bot.stats)
            ctx.close()
    sys.exit(1 if bot.stats["errors"] else 0)


if __name__ == "__main__":
    main()
