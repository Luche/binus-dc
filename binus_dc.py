"""Approves BINUS CMS digital content as Head of Department.

Goes to CMS > Course Development > Digital Content > Entry Digital Content Approval on acadservices, sets the
running period and department, and for every course approves each item that is "Approved by Reviewer":
ticks every component, writes OK in every comment and in the note, and clicks Approve.
Run `binus-dc setup` once; see README.md.
"""

import argparse
import getpass
import json
import logging
import os
import re
import subprocess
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
CONFIG = HOME / "config.env"
LOGS = HOME / "logs"
PENDING = "Approved by Reviewer"
TEXT = "OK"
KEYRING = "binus-dc"
# setup choice -> (Playwright engine, channel); "chrome" and "edge" drive the browser already installed
BROWSERS = {"webkit": ("webkit", None), "chromium": ("chromium", None), "chrome": ("chromium", "chrome"),
            "edge": ("chromium", "msedge")}
if sys.platform == "win32":
    del BROWSERS["webkit"]  # does not work on Windows
DEFAULT_BROWSER = "webkit" if sys.platform == "darwin" else "chromium"

log = logging.getLogger("binus_dc")
json_mode = False


def emit(event, **data):
    if json_mode:
        print(json.dumps({"event": event, **data}), flush=True)


def first_line(e):
    return str(e).splitlines()[0] if str(e) else type(e).__name__


# Number to enter in Authenticator: the known elements (after a password, phone sign-in), else any text of exactly two digits.
JS_NUMBER = r"""() => {
  const show = e => e && e.offsetParent !== null && /^\d{2}$/.test(e.innerText.trim()) ? e.innerText.trim() : null;
  return show(document.querySelector('#idRichContext_DisplaySign')) || show(document.querySelector('#idRemoteNGC_DisplaySign'))
    || [...document.querySelectorAll('body *')].filter(e => !e.children.length && e.innerText !== undefined).map(show).find(Boolean) || null;
}"""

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
        self.reported = set()
        self.stats = {"approved": 0, "skipped": 0, "errors": 0}
        page.on("dialog", self._on_dialog)

    def _on_dialog(self, d):
        log.info("  popup: %s", d.message.strip())
        self.dialogs.append(d.message)
        try:
            d.accept()
        except PWError:
            pass

    def item_id(self, course, item):
        """role|section|period|course|title|submit date: an item submitted again no longer matches."""
        return "|".join(["hod", "digital content", self.args.period, course, item["title"], item["date"].strip()])

    def report(self, course, item, result, reason=""):
        id = self.item_id(course, item)
        self.reported.add(id)
        emit("item", id=id, result=result, role="hod", section="digital content", period=self.args.period, student="",
             name=course, label=item["title"], reason=reason)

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
                names = p.locator('select[name="DEPARTMENT"] option').all_text_contents()
                raise RuntimeError(f"Department not found: {a.department!r} (available: {', '.join(n.strip() for n in names)})")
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

    def approve_item(self, course, item):
        p = self.page
        title = item["title"]
        row = p.locator("#tblSubmission tbody tr").filter(
            has=p.locator("td.title", has_text=re.compile(rf"^\s*{re.escape(title)}\s*$"))).filter(
            has=p.locator("td.status", has_text=PENDING))
        if self.args.items is not None and item["date"].strip():
            row = row.filter(has=p.locator("td.submitDate", has_text=item["date"].strip()))
        if not row.count():
            log.warning("    %s: row not found", title)
            self.stats["errors"] += 1
            self.report(course, item, "failed", "row not found")
            return
        row.first.locator("a.view").click()
        self.settle()
        p.wait_for_function("() => [...document.querySelectorAll('#tblApproval tr.approval-item')].some(tr => tr.offsetParent !== null)")
        approvals = {r[0]: r[1] for r in p.evaluate(JS_APPROVALS) if len(r) >= 2}
        if approvals.get("Reviewer") != "Approved" or approvals.get("Head Of Department") not in ("-", ""):
            log.info("    %s: skipped (approvals: %s)", title, approvals)
            self.stats["skipped"] += 1
            self.report(course, item, "skipped", "not waiting for the Head of Department")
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
            self.report(course, item, "pending")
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
        self.report(course, item, "approved")

    def run(self):
        courses = self.open_master()
        if self.args.course:
            courses = [c for c in courses if self.args.course.lower() in c["course"].lower()]
        if self.args.items is not None:
            courses = [c for c in courses if any(i.startswith(self.item_id(c["course"], {"title": "", "date": ""})[:-1])
                                                 for i in self.args.items)]
        log.info("%d course(s) for %s / %s", len(courses), self.args.period, self.args.department)
        for c in courses:
            course = c["course"]
            try:
                self.open_course(course)
            except Exception as e:
                log.error("%s: could not open (%s)", course, e)
                self.stats["errors"] += 1
                emit("error", message=f"{course}: could not open ({first_line(e)})")
                continue
            items = self.page.evaluate(JS_ITEMS)
            pending = [i for i in items if i["status"] == PENDING]
            other = sorted({i["status"] for i in items if i["status"] not in (PENDING, "Completed")})
            log.info("%s: %d item(s), %d awaiting HoD%s", course, len(items), len(pending),
                     f"; other statuses: {', '.join(other)}" if other else "")
            if self.args.items is not None:
                pending = [i for i in pending if self.item_id(course, i) in self.args.items]
            if self.args.limit:
                pending = pending[: self.args.limit]
            for item in pending:
                try:
                    self.approve_item(course, item)
                except Exception as e:
                    log.error("    %s: %s", item["title"], first_line(e))
                    self.stats["errors"] += 1
                    self.report(course, item, "failed", f"{first_line(e)}; check it on the site")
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

    number = page.evaluate(JS_NUMBER)
    if number and tries.get("mfa") != number:
        tries["mfa"] = number
        log.info("Microsoft: enter %s in the Authenticator app", number)
        emit("mfa", number=number)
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
        end = time.time() + 15
        while time.time() < end and not vis(pw_sel) and not page.evaluate(JS_NUMBER):  # phone sign-in skips the password
            page.wait_for_timeout(250)
        return
    pw = vis(pw_sel)
    if pw and tries["pw"]:  # one attempt only: repeated wrong passwords lock the account
        page.wait_for_timeout(2000)
        if vis(pw_sel):
            errors = page.locator("[role=alert]:visible, [id*=Error]:visible").all_inner_texts()
            reason = " ".join(dict.fromkeys(e.strip() for e in errors if e.strip()))
            raise RuntimeError(f"Microsoft did not accept the password: {reason or 'no reason shown'}")
        return
    if pw and password:
        log.info("Microsoft: entering password")
        tries["pw"] += 1
        pw.fill(password)
        nxt.click() if nxt else pw.press("Enter")
        pw.wait_for(state="hidden", timeout=15000)
        return
    if pw and not password and not tries["manual"]:
        log.info("Type your Microsoft password in the browser window (and approve MFA if asked)...")
        tries["manual"] = 1
    kmsi = page.get_by_text(re.compile(r"Stay signed in", re.I)).first
    if nxt and tries["kmsi"] < 3 and kmsi.count() and kmsi.is_visible():
        log.info("Microsoft: stay signed in -> Yes")
        tries["kmsi"] += 1
        nxt.click()
        nxt.wait_for(state="hidden", timeout=15000)


def login(page, email, password, timeout=300):
    page.goto(f"{BASE}/newDefault/login.html", wait_until="domcontentloaded")
    tries = {"email": 0, "pw": 0, "kmsi": 0, "manual": 0}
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
        return keyring.get_password(KEYRING, f"fs:{email}") or ""
    except KeyringError:
        return ""


# ---------- setup ----------

def setup(args):
    """Asks for every setting, or takes them from the options without asking (for scripts and AI agents)."""
    interactive = not (args.email or args.browser or args.department or args.period)
    if interactive and not sys.stdin.isatty():
        sys.exit("No terminal to ask questions in. Use: binus-dc setup --email you@binus.ac.id "
                 "--department \"Data Science\" --period \"2026, Even Semester\"")
    cfg = {}
    for key, flag, option, label, default in (
        ("BINUS_DC_BROWSER", args.browser, "--browser", f"Browser ({', '.join(BROWSERS)})", DEFAULT_BROWSER),
        ("BINUS_EMAIL", args.email, "--email", "BINUS email", ""),
        ("BINUS_DC_DEPARTMENT", args.department, "--department", "Department, as written on the CMS page (e.g. Data Science)", ""),
        ("BINUS_DC_PERIOD", args.period, "--period", 'Running period (e.g. "2026, Even Semester")', ""),
    ):
        value = current = (flag or os.getenv(key) or default).strip()
        if interactive:
            value = ""
            while not value or (key == "BINUS_DC_BROWSER" and value not in BROWSERS):
                value = input(f"{label} [{current}]: ").strip() or current
                if key == "BINUS_DC_BROWSER":
                    value = value.lower()
        elif not value:
            sys.exit(f"Missing {option}")
        cfg[key] = value

    browser = cfg["BINUS_DC_BROWSER"]
    if browser not in BROWSERS:
        sys.exit(f"Unknown browser {browser!r}. Use --browser with one of: {', '.join(BROWSERS)}")
    if BROWSERS[browser][1]:
        print(f"Using the {browser} browser already installed on this computer.")
    else:
        print(f"Installing the {browser} browser used for the automation...", flush=True)
        if subprocess.run([sys.executable, "-m", "playwright", "install", browser]).returncode:
            sys.exit(f"Could not install {browser}. Check the internet connection and run setup again.")

    if interactive:
        print("\nThe password is stored in the system keychain / Credential Manager, never in a file.")
        pw = getpass.getpass("Microsoft password (Enter to keep the saved one, or to type it in the browser instead): ")
        if pw:
            try:
                keyring.set_password(KEYRING, f"fs:{cfg['BINUS_EMAIL']}", pw)
            except KeyringError as e:
                print(f"Could not save the password ({e}); type it in the browser window instead.")

    def quote(v):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'

    CONFIG.write_text("".join(f"{k}={quote(v)}\n" for k, v in cfg.items()), encoding="utf-8")
    CONFIG.chmod(0o600)
    print(f"Settings saved to {CONFIG}")
    print("Next: run `binus-dc --dry-run` to sign in once in the browser window and preview; it approves nothing.")


def main():
    ap = argparse.ArgumentParser(prog="binus-dc", description=__doc__.splitlines()[0])
    ap.add_argument("command", nargs="?", choices=["run", "setup"], default="run",
                    help="setup = first-time configuration; asks questions unless settings are given as options (default: run)")
    ap.add_argument("--period", help='e.g. "2027, odd", "2026 even" or "2026, Even Semester" (default: from setup)')
    ap.add_argument("--department", help="Department as written on the CMS page (default: from setup)")
    ap.add_argument("--email", help="BINUS email (default: from setup)")
    ap.add_argument("--browser", choices=list(BROWSERS), help="Default: from setup")
    ap.add_argument("--course", help="Only courses whose name contains this text")
    ap.add_argument("--limit", type=int, default=0, help="At most N items per course")
    ap.add_argument("--dry-run", action="store_true", help="Fill the form but never click Approve")
    ap.add_argument("--headless", action="store_true", help="No browser window (only once you are signed in)")
    ap.add_argument("--json", action="store_true", help="Print progress as JSON lines (for scripts); the log file is unchanged")
    ap.add_argument("--items", metavar="FILE", help="Handle only the item IDs in this JSON file (a list, from --dry-run --json)")
    args = ap.parse_args()
    global json_mode
    json_mode = args.json
    if args.items:
        if args.course or args.limit or args.period:
            ap.error("--items cannot be combined with --course, --limit or --period")
        args.items = json.loads(Path(args.items).read_text(encoding="utf-8"))
        if not isinstance(args.items, list) or not all(isinstance(i, str) and i.count("|") >= 5 for i in args.items):
            ap.error("--items: the file must hold a JSON list of item IDs")
        if len({i.split("|")[2] for i in args.items}) != 1:
            ap.error("--items: all items must be from one running period")
        args.period = args.items[0].split("|")[2]

    sys.stdout.reconfigure(errors="replace")  # Windows pipes use a legacy code page
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    load_dotenv(CONFIG)
    if args.command == "setup":
        setup(args)
        return
    email = (args.email or os.getenv("BINUS_EMAIL", "")).strip()
    args.department = args.department or os.getenv("BINUS_DC_DEPARTMENT")
    args.period = args.period or os.getenv("BINUS_DC_PERIOD")
    if not (email and args.department and args.period):
        sys.exit("Not set up yet. Run: binus-dc setup")
    browser = args.browser or os.getenv("BINUS_DC_BROWSER") or DEFAULT_BROWSER
    if browser not in BROWSERS:
        sys.exit(f"Unknown browser {browser!r}. Run: binus-dc setup")
    engine, channel = BROWSERS[browser]
    LOGS.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S",
                        handlers=[*([] if json_mode else [logging.StreamHandler(sys.stdout)]),
                                  logging.FileHandler(LOGS / f"{datetime.now():%Y-%m-%d}.log", encoding="utf-8")])
    pac = os.getenv("BINUS_DC_PAC")  # proxy rules (PAC file URL); only the full Chromium supports them, not the headless shell
    if pac:
        channel = channel or "chromium"

    with sync_playwright() as pw:
        try:
            ctx = getattr(pw, engine).launch_persistent_context(
                str(HOME / f"profile-{browser}"), channel=channel,
                chromium_sandbox=os.getenv("BINUS_DC_SANDBOX") != "0", headless=args.headless,
                args=[f"--proxy-pac-url={pac}"] if pac else [],
                viewport={"width": 1440, "height": 900})
        except PWError as e:
            sys.exit(f"Could not start the browser (close other binus-dc windows, or run `binus-dc setup`): {str(e).splitlines()[0]}")
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(30000)
        bot = Bot(page, args)
        finished = signed_in = False
        try:
            login(page, email, saved_password(email))
            signed_in = True
            emit("login", role="hod", ok=True)
            bot.run()
            finished = True
        except Exception as e:
            emit("error", message=first_line(e)) if signed_in else emit("login", role="hod", ok=False, reason=first_line(e))
            raise
        finally:
            log.info("Done%s: %s", " (dry run)" if args.dry_run else "", bot.stats)
            for i in args.items or []:
                if i not in bot.reported:
                    _, section, period, course, title = i.split("|", 4)
                    emit("item", id=i, result="skipped" if finished else "failed", role="hod", section=section, period=period, student="",
                         name=course, label=title.rsplit("|", 1)[0], reason="no longer pending" if finished else "not reached")
            emit("summary", dry_run=args.dry_run, text=str(bot.stats), errors=bot.stats["errors"], login_failed=[] if signed_in else ["HOD"],
                 tracker="")
            ctx.close()
    sys.exit(1 if bot.stats["errors"] else 0)


if __name__ == "__main__":
    main()
