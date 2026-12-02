"""Playwright end-to-end tests: a real Chrome against the running stack (Nginx -> backend replicas -> PostgreSQL,
worker and GPU runner running). Several students and an administrator act in separate browser contexts.

    E2E_BASE=http://127.0.0.1:8080 python -m pytest e2e -q
Prerequisites: the stack is running (docker compose up, or scripts/local_stack.sh) and `python -m scripts.seed_demo`
was executed once (labs with seat layouts + slots). Screenshots are written to e2e/screenshots/.
"""
import os, re, time, uuid
from pathlib import Path
import pytest
from playwright.sync_api import expect, sync_playwright

BASE = os.getenv("E2E_BASE", "http://127.0.0.1:8080")
ADMIN = (os.getenv("ADMIN_EMAIL", "admin@example.edu"), os.getenv("ADMIN_PASSWORD", "admin12345"))
CHROME = os.getenv("CHROME_PATH", "/usr/bin/google-chrome")
SHOTS = Path(__file__).parent / "screenshots"
SHOTS.mkdir(exist_ok=True)
RUN = uuid.uuid4().hex[:6]
LAB = "AI & Robotics Lab"


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME if os.path.exists(CHROME) else None, headless=True)
        yield b
        b.close()


class User:
    def __init__(self, browser, email, password="password123", name=None):
        self.ctx = browser.new_context(viewport={"width": 1440, "height": 1000})
        self.page = self.ctx.new_page()
        self.page.on("dialog", lambda d: d.accept())
        self.email, self.password, self.name = email, password, name or email.split("@")[0]
        self.page.set_default_timeout(15000)

    def register(self):
        p = self.page
        p.goto(BASE)
        p.get_by_label("email").fill(self.email)
        p.get_by_label("password").fill(self.password)
        p.get_by_label("name").fill(self.name)
        p.get_by_role("button", name="Register").click()
        expect(p.get_by_role("heading", name="Fair queue")).to_be_visible()
        return self

    def login(self):
        p = self.page
        p.goto(BASE)
        p.get_by_label("email").fill(self.email)
        p.get_by_label("password").fill(self.password)
        p.get_by_role("button", name="Log in").click()
        expect(p.locator(".sidebar")).to_be_visible()
        return self

    def nav(self, label):
        self.page.locator("nav[aria-label=sections]").get_by_role("button", name=re.compile(rf"^\W*{re.escape(label)}")).click()
        expect(self.page.locator(".page-heading h1")).to_be_visible()

    def toast(self, text):
        try:
            expect(self.page.get_by_role("status").filter(has_text=text).first).to_be_visible()
        except AssertionError:
            seen = self.page.get_by_role("status").all_inner_texts()
            raise AssertionError(f"expected toast {text!r}; visible toasts: {seen}") from None

    def shot(self, name):
        self.page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)


@pytest.fixture(scope="session")
def admin(browser):
    return User(browser, *ADMIN).login()


@pytest.fixture(scope="session")
def students(browser):
    return [User(browser, f"e2e{RUN}s{i}@demo.edu", name=f"E2E {['Asha', 'Ben', 'Chen'][i]}").register() for i in range(3)]


def open_lab_slot(u, slot_index=0, lab=LAB):
    """Book-a-seat page: select lab and the n-th visible slot; returns the slot element's data-slot id."""
    u.nav("Book a seat")
    u.page.get_by_role("button", name=re.compile(re.escape(lab))).first.click()
    chips = u.page.locator("[data-slot]")
    expect(chips.first).to_be_visible()
    chip = chips.nth(slot_index % chips.count())
    sid = chip.get_attribute("data-slot")
    chip.click()
    expect(u.page.locator(".seatmap")).to_be_visible()
    return sid


def first_free_pair(page, need=3, skip_days=1):
    """Index of the first chip whose slot and the next slot (same day, back-to-back) both have >= need free seats."""
    idx = 0
    for n, day in enumerate(page.locator("[data-cslot]").locator("xpath=../..").all()):
        texts = day.locator("[data-cslot]").all_inner_texts()
        if n < skip_days:                         # day 1 holds the members' solo bookings from earlier tests
            idx += len(texts)
            continue
        free = [int(re.search(r"(\d+)/\d+ free", t).group(1)) for t in texts]
        for k in range(len(free) - 1):
            if free[k] >= need and free[k + 1] >= need:
                return idx + k
        idx += len(texts)
    raise AssertionError("no free consecutive pair")


# ---------------------------------------------------------------------------------------------------------------
def test_01_auth_rejects_bad_password_and_admin_dashboard(admin, browser):
    bad = User(browser, ADMIN[0], "wrong-password")
    bad.page.goto(BASE)
    bad.page.get_by_label("email").fill(ADMIN[0]); bad.page.get_by_label("password").fill("wrong-password")
    bad.page.get_by_role("button", name="Log in").click()
    bad.toast("invalid credentials")
    bad.ctx.close()
    expect(admin.page.get_by_test_id("stat-students")).to_be_visible()
    expect(admin.page.get_by_text("redis: up")).to_be_visible()
    admin.shot("admin_overview")


def test_02_seat_booking_and_double_booking_prevention(students):
    a, b, _ = students
    sid = open_lab_slot(a, 0)
    s1 = a.page.locator(".seat-free").first.get_attribute("data-seat")
    a.page.get_by_role("button", name=f"seat {s1} free").click()
    a.page.get_by_role("button", name=f"Book seat {s1}").click()
    a.toast(f"Booked seat {s1}")
    expect(a.page.get_by_role("button", name=f"seat {s1} mine")).to_be_visible()
    a.shot("student_seat_map")
    # B opens the SAME slot: that seat is shown taken and cannot be clicked
    sid_b = open_lab_slot(b, 0)
    assert sid_b == sid
    expect(b.page.get_by_role("button", name=f"seat {s1} taken")).to_be_disabled()
    s2 = b.page.locator(".seat-free").first.get_attribute("data-seat")
    b.page.get_by_role("button", name=f"seat {s2} free").click()
    b.page.get_by_role("button", name=f"Book seat {s2}").click()
    b.toast(f"Booked seat {s2}")
    b.nav("Bookings")
    expect(b.page.locator("td.td", has_text=s2).first).to_be_visible()


def test_03_fair_queue_request_allocated_by_admin_run(students, admin):
    _, _, c = students
    c.nav("Fair queue")
    c.page.get_by_role("button", name="Pick").nth(5).click()
    c.page.get_by_role("button", name="Pick").nth(6).click()
    c.page.get_by_role("button", name="Submit request").click()
    c.toast("Request submitted")
    admin.nav("Auto allocation")
    expect(admin.page.get_by_text(re.compile(r"[1-9]\d* request\(s\)"))).to_be_visible()
    admin.page.get_by_role("button", name="Run allocation now").click()
    admin.toast(re.compile(r"Run #\d+: success · allocated [1-9]"))
    admin.shot("admin_scheduler")
    c.nav("Bookings")
    row = c.page.locator("tbody tr").first
    expect(row).to_contain_text("confirmed")
    expect(row.locator("td").nth(3)).to_have_text(re.compile(r"^[A-Z]\d+$"))     # a physical seat was assigned
    c.nav("My requests")
    c.page.get_by_role("button", name="Why?").first.click()
    c.toast(re.compile("Allocated through|Prioritised"))


def test_04_teamsync_consecutive_and_nearby(students):
    a, b, c = students
    a.nav("TeamSync")
    a.page.get_by_label("new team name").fill(f"Team {RUN}")
    a.page.get_by_role("button", name="Create team").click()
    a.toast("Team created")
    for other in (b, c):
        a.page.get_by_label(f"invite email for Team {RUN}").fill(other.email)
        a.page.get_by_role("button", name="Invite").click()
        a.toast("Invitation sent")
        other.nav("TeamSync")
        other.page.get_by_role("button", name="Accept invite").click()
        other.toast("Joined team")
    # ---- variant 1: consecutive slots
    a.page.reload(); a.nav("TeamSync")
    a.page.get_by_role("tab", name="Consecutive slots").click()
    a.page.get_by_label("consecutive lab").select_option(label=LAB)
    chips = a.page.locator("[data-cslot]")
    expect(chips.first).to_be_visible()
    i = first_free_pair(a.page)
    chips.nth(i).click(); chips.nth(i + 1).click()                                  # two back-to-back hours
    expect(a.page.get_by_text("Seats needed")).to_be_visible()
    a.page.get_by_role("button", name="Book block for the team").click()
    a.toast("Team block booked: 2 slot(s) for 3 members")
    a.shot("teamsync_consecutive")
    # a gap is refused before submitting
    chips.nth(i + 2).click(); chips.nth(i + 4).click()
    expect(a.page.get_by_text("have a gap")).to_be_visible()
    chips.nth(i + 2).click(); chips.nth(i + 4).click()
    # ---- variant 2: nearby seats
    a.page.get_by_role("tab", name="Nearby seats").click()
    a.page.get_by_label("nearby lab").select_option(label=LAB)
    a.page.locator("[data-nslot]").nth(20).click()
    expect(a.page.get_by_text(re.compile(r"Suggested \(adjacent\)"))).to_be_visible()
    a.shot("teamsync_nearby_suggestion")
    a.page.get_by_role("button", name="Book suggested seats").click()
    a.toast("Team seated")
    b.page.reload(); b.nav("TeamSync")
    b.page.get_by_role("tab", name="Team bookings").click()
    expect(b.page.locator(".list-card").filter(has_text="consecutive")).to_be_visible()
    expect(b.page.locator(".list-card").filter(has_text="nearby")).to_be_visible()
    b.shot("teamsync_bookings")


def test_05_flexislot_direct_exchange(students):
    a, b, _ = students
    # a and b each have a solo booking from test_02 (same slot) -> book distinct solo slots for a clean swap
    open_lab_slot(a, 30)
    a.page.get_by_role("button", name="Any free seat").click()
    a.toast("Booked seat")
    open_lab_slot(b, 31)
    b.page.get_by_role("button", name="Any free seat").click()
    b.toast("Booked seat")
    a.nav("Bookings")
    a_row = a.page.locator("tbody tr").filter(has_text="direct").first
    before = a_row.locator("td").nth(2).inner_text()
    a_bid = a_row.locator("td").first.inner_text().strip()
    a_row.get_by_role("button", name="List for exchange").click()
    a.toast("Listed in the exchange marketplace")
    b.nav("Exchange")
    listing = b.page.locator("tbody tr").filter(
        has=b.page.locator("td:first-child", has_text=re.compile(rf"^{a_bid}$")))      # Asha's listing (by booking id)
    sel = listing.locator("select")
    expect(sel.locator("option").nth(1)).to_be_attached()
    sel.select_option(sel.locator("option").nth(1).get_attribute("value"))          # Ben's newest solo booking
    listing.get_by_role("button", name="Request").click()
    b.toast("Exchange requested")
    a.nav("Exchange")
    a.page.get_by_role("tab", name=re.compile("Awaiting consent")).click()
    expect(a.page.get_by_text("You give")).to_be_visible()
    a.shot("flexislot_consent")
    a.page.get_by_role("button", name="Consent").first.click()
    a.toast(re.compile(r"Exchange \d+: executed"))
    a.page.get_by_role("tab", name="History").click()
    expect(a.page.locator("tbody tr").first).to_be_visible()
    a.nav("Bookings")
    expect(a.page.locator("tbody").get_by_text(before)).to_have_count(0)            # a no longer holds that time


def test_06_gpu_training_runs_in_background_while_others_book(students):
    a, b, _ = students
    a.nav("GPU training")
    a.page.get_by_label("job name").fill(f"spiral-{RUN}")
    a.page.get_by_label("param epochs").fill("1500")
    a.page.get_by_label("param samples").fill("24000")
    a.page.get_by_label("param hidden").fill("128")
    a.page.get_by_role("button", name="Submit job").click()
    a.toast(re.compile(r"Job #\d+ queued"))
    job = a.page.locator("section.bg-card").filter(has_text="My jobs").locator("tbody tr").filter(has_text=f"spiral-{RUN}")
    expect(job).to_contain_text("running", timeout=120000)          # may queue behind other jobs
    expect(a.page.get_by_role("progressbar", name=re.compile("job \\d+ progress")).first).to_be_visible()
    # meanwhile another student keeps using the system interactively
    t0 = time.time()
    open_lab_slot(b, 33)
    b.page.get_by_role("button", name="Any free seat").click()
    b.toast("Booked seat")
    assert time.time() - t0 < 15
    expect(job).to_contain_text("running")                                          # still training meanwhile
    expect(job).to_contain_text("succeeded", timeout=180000)
    job.get_by_role("button", name="Details").click()
    expect(a.page.get_by_label("job log")).to_contain_text("[1500/1500]")
    a.shot("gpu_job_done")


def test_07_exception_request_approved_by_admin(students, admin):
    _, _, c = students
    open_lab_slot(c, 26)
    c.page.get_by_text("Need an exception").click()
    c.page.get_by_label("exception reason").fill("Robot demo for the professor needs a second session")
    c.page.get_by_role("button", name="Send request").click()
    c.toast("Exceptional request sent")
    admin.nav("Queues & bookings")
    admin.page.get_by_role("tab", name="Exceptions").click()
    row = admin.page.locator("tbody tr").filter(has_text="Robot demo for the professor").first
    row.get_by_role("button", name="Approve").click()
    admin.toast("Approved: booking created")
    c.nav("Book a seat")
    expect(c.page.locator("tbody tr").filter(has_text="Robot demo").first).to_contain_text("approved")


def test_08_admin_scheduler_controls_and_log(admin):
    admin.nav("Auto allocation")
    admin.page.get_by_role("button", name="Pause").click()
    admin.toast("Scheduler paused")
    expect(admin.page.locator(".badge", has_text="paused").first).to_be_visible()
    admin.page.get_by_role("button", name="Resume").click()
    admin.toast("Scheduler resumed")
    admin.page.get_by_label("interval minutes").fill("7")
    admin.page.get_by_role("button", name="Set interval (min)").click()
    admin.toast("Interval updated")
    expect(admin.page.get_by_text("every 7 minutes")).to_be_visible()
    admin.page.get_by_label("interval minutes").fill("5")
    admin.page.get_by_role("button", name="Set interval (min)").click()
    expect(admin.page.get_by_text("every 5 minutes")).to_be_visible()
    expect(admin.page.locator("tbody tr").first).to_be_visible()
    admin.page.get_by_role("button", name="Details").first.click()
    expect(admin.page.locator(".logbox")).to_be_visible()


def test_09_admin_resources_and_insights(admin):
    admin.nav("Labs & slots")
    name = f"E2E Lab {RUN}"
    admin.page.get_by_label("lab name").fill(name)
    admin.page.get_by_label("lab location").fill("Block E")
    admin.page.get_by_role("button", name="Add lab").click()
    admin.toast("Lab added")
    admin.page.get_by_role("button", name=name).click()
    admin.page.get_by_label("grid rows").fill("2"); admin.page.get_by_label("grid cols").fill("3")
    admin.page.get_by_label("aisle after").fill("")
    admin.page.get_by_role("button", name="Generate layout").click()
    admin.toast("6 seats created")
    admin.page.get_by_role("button", name="seat B2 free").click()
    admin.toast("Seat B2 disabled")
    admin.page.get_by_label("equipment name").fill("oscilloscope")
    admin.page.get_by_role("button", name="Add", exact=True).click()
    admin.toast("Equipment saved")
    admin.page.get_by_label("bulk lab").select_option(label=name)
    admin.page.get_by_role("button", name="Generate slots").click()
    admin.toast(re.compile(r"\d+ slots created"))
    admin.shot("admin_labs")
    admin.nav("Analytics")
    expect(admin.page.get_by_test_id("an-jain")).to_have_text(re.compile(r"^\d\.\d{3}$"))
    admin.shot("admin_analytics")
    admin.nav("GPU cluster")
    expect(admin.page.locator("tbody tr").filter(has_text="succeeded").first).to_be_visible()
    admin.nav("Students & teams")
    expect(admin.page.locator("tbody tr").filter(has_text=f"e2e{RUN}s0").first).to_be_visible()
    admin.nav("Queues & bookings")
    expect(admin.page.get_by_role("tab", name="Fairness queue")).to_be_visible()
    admin.page.get_by_role("tab", name="Team bookings").click()
    expect(admin.page.locator("tbody tr").filter(has_text=f"Team {RUN}").first).to_be_visible()
    admin.nav("Alerts")
    expect(admin.page.locator(".page-heading h1")).to_have_text("Alerts")


def test_10_admin_cancel_reallocates_and_notifies(students, admin):
    a, _, _ = students
    admin.nav("Queues & bookings")
    admin.page.get_by_role("tab", name="Bookings", exact=True).click()
    row = admin.page.locator("tbody tr").filter(has_text="E2E Asha").filter(has_text="direct").first
    row.get_by_role("button", name="Cancel").click()
    admin.toast("Booking cancelled")
    a.nav("Notifications")
    expect(a.page.get_by_text("cancelled by an administrator").first).to_be_visible()


def test_11_mobile_layout(browser):
    ctx = browser.new_context(viewport={"width": 390, "height": 844})
    p = ctx.new_page()
    p.goto(BASE)
    p.get_by_label("email").fill(f"e2e{RUN}s0@demo.edu"); p.get_by_label("password").fill("password123")
    p.get_by_role("button", name="Log in").click()
    p.get_by_role("button", name="Toggle navigation").click()
    p.locator("nav[aria-label=sections]").get_by_role("button", name=re.compile("Book a seat")).click()
    expect(p.locator(".page-heading h1")).to_have_text("Book a seat")
    p.screenshot(path=str(SHOTS / "mobile_book_seat.png"), full_page=True)
    ctx.close()
