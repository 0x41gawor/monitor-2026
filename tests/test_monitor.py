"""
GET /api/v1/weight, the Withings login, the Dietonez token, the diet cells and
the web page, against a made-up Withings: no network, no .env, no real token file. Run: make test
"""
import json
import logging
import os
import tempfile
import threading
import unittest
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from zoneinfo import ZoneInfo

import requests

from app.bootstrap import build_monitor, build_withings
from app.config import load_config
from app.http import create_http_app
from infra.withings.client import WithingsClient
from infra.sheets.client import SheetsClient
from monitor.monitor import Monitor

TZ = ZoneInfo("Europe/Warsaw")
WEIGHT_KEY = "weight-key"
RUN_KEY = "run-key"
SECRET = "client-secret-xyz"


def weigh_in(local: str, kg: float | None, fat: float | None = None) -> dict:
    measures = []
    if kg is not None:
        measures.append({"type": 1, "value": round(kg * 1000), "unit": -3})
    if fat is not None:
        measures.append({"type": 8, "value": round(fat * 1000), "unit": -3})
    when = datetime.fromisoformat(local)
    if when.tzinfo is None:
        when = when.replace(tzinfo=TZ)
    return {"date": int(when.timestamp()), "measures": measures}


class FakeWithings:
    """Stands in for requests.post; refresh tokens work only once."""

    def __init__(self, groups=(), page_size=1000):
        self.groups = list(groups)
        self.page_size = page_size
        self.access, self.refresh = "access-1", "refresh-1"
        self.renewals = 0
        self.refused_renewals = 0
        self.measure_calls = []
        self.timeouts = []
        self.fail = None
        self.on_rejected = lambda: None
        self.lock = threading.Lock()

    def post(self, url, data=None, headers=None, timeout=None):
        self.timeouts.append(timeout)
        if self.fail:
            raise self.fail
        payload = getattr(self, "_" + data["action"])(data, headers)
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload)

    def _getnonce(self, data, headers):
        return {"status": 0, "body": {"nonce": "n"}}

    def _requesttoken(self, data, headers):
        with self.lock:
            if data["refresh_token"] != self.refresh:
                self.refused_renewals += 1
                return {"status": 503, "error": f"bad token {data['refresh_token']}"}
            self.renewals += 1
            self.access = f"access-{self.renewals + 1}"
            self.refresh = f"refresh-{self.renewals + 1}"
            return {"status": 0, "body": {"access_token": self.access, "refresh_token": self.refresh}}

    def _getmeas(self, data, headers):
        if headers["Authorization"] != f"Bearer {self.access}":
            self.on_rejected()
            return {"status": 401, "error": "invalid_token"}
        self.measure_calls.append(dict(data))
        types = {int(t) for t in data["meastypes"].split(",")}
        hits = [
            g for g in self.groups
            if data["startdate"] <= g["date"] <= data["enddate"]
            and types & {m["type"] for m in g["measures"]}
        ]
        hits.sort(key=lambda g: -g["date"])  # Withings sends the newest first
        start = data.get("offset", 0)
        end = start + self.page_size
        body = {"measuregrps": hits[start:end], "more": 0, "offset": 0}
        if end < len(hits):
            body.update(more=1, offset=end)
        return {"status": 0, "body": body}


class Base(unittest.TestCase):
    env: dict = {"WEIGHT_API_KEY": WEIGHT_KEY}

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tokens_file = os.path.join(tmp.name, "tokens.json")
        self.run_log_db = os.path.join(tmp.name, "runs.db")
        self.write_tokens("access-1", "refresh-1")

        required = {
            name: "x" for name in (
                "GOOGLE_HEALTH_CLIENT_ID", "GOOGLE_HEALTH_CLIENT_SECRET", "GOOGLE_CLOUD_KEY",
                "TARGET_SLEEP_START", "TARGET_SLEEP_END", "TARGET_IN_BED_TIME", "TARGET_ASLEEP_TIME",
            )
        }
        self.patch(mock.patch.dict(os.environ, {
            **required,
            "DIETONEZ_BASE_URL": "http://dietonez.test",
            "WITHINGS_CLIENT_ID": "id",
            "WITHINGS_CLIENT_SECRET": SECRET,
            "WITHINGS_TOKENS_FILE": self.tokens_file,
            "RUN_LOG_DB": self.run_log_db,
            "TIMEZONE": "Europe/Warsaw",
            "API_KEY": RUN_KEY,
            **self.env,
        }, clear=True))
        self.run_once = self.patch(mock.patch("app.http.run_once"))
        self.withings = FakeWithings()
        self.patch(mock.patch("infra.withings.client.requests.post", self.withings.post))
        self.app = create_http_app(SimpleNamespace(running=True))

    def patch(self, patcher):
        started = patcher.start()
        self.addCleanup(patcher.stop)
        return started

    def write_tokens(self, access, refresh):
        with open(self.tokens_file, "w") as f:
            json.dump({"access_token": access, "refresh_token": refresh}, f)

    def tokens(self):
        with open(self.tokens_file) as f:
            return json.load(f)

    def get(self, first="2026-11-01", last="2026-11-09", key=WEIGHT_KEY, path=None):
        path = path or f"/api/v1/weight?from={first}&to={last}"
        headers = {"X-API-Key": key} if key is not None else {}
        return self.app.test_client().get(path, headers=headers)

    def assertFails(self, response, status):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.json["status"], "fail")
        self.assertTrue(response.json["error"])


class Weights(Base):
    def test_first_weigh_in_of_each_day_oldest_first(self):
        self.withings.groups = [
            weigh_in("2026-11-09T07:00", 81.4),
            weigh_in("2026-11-02T20:00", 83.9),
            weigh_in("2026-11-02T07:00", 82.04),
        ]
        response = self.get()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, [
            {"date": "2026-11-02", "weight_kg": 82.0},
            {"date": "2026-11-09", "weight_kg": 81.4},
        ])
        self.assertEqual(len(self.withings.measure_calls), 1)
        self.run_once.assert_not_called()
        self.assertFalse(os.path.exists(self.run_log_db))

    def test_no_weigh_in(self):
        response = self.get()
        self.assertEqual((response.status_code, response.json), (200, []))

    def test_a_group_without_a_weight_is_skipped(self):
        self.withings.groups = [
            weigh_in("2026-11-02T06:00", None, fat=15.0),
            weigh_in("2026-11-02T07:00", 82.0),
        ]
        # Even if Withings sends a group that was not asked for
        with mock.patch.object(WithingsClient, "_measure", return_value={"measuregrps": self.withings.groups}):
            self.assertEqual(self.get().json, [{"date": "2026-11-02", "weight_kg": 82.0}])

    def test_around_midnight_and_the_edges_of_the_range(self):
        self.withings.groups = [
            weigh_in("2026-10-31T23:59:59", 90.0),
            weigh_in("2026-11-01T00:00", 80.1),
            weigh_in("2026-11-02T23:50", 80.2),
            weigh_in("2026-11-03T00:10", 80.3),
            weigh_in("2026-11-09T23:59:59", 80.4),
            weigh_in("2026-11-10T00:00", 90.0),
        ]
        self.assertEqual(
            [(d["date"], d["weight_kg"]) for d in self.get().json],
            [("2026-11-01", 80.1), ("2026-11-02", 80.2), ("2026-11-03", 80.3), ("2026-11-09", 80.4)],
        )

    def test_days_the_clocks_change(self):
        for day, following, hours in (("2026-03-29", "2026-03-30", 23), ("2026-10-25", "2026-10-26", 25)):
            with self.subTest(day):
                self.withings.measure_calls.clear()
                self.withings.groups = [
                    weigh_in(f"{day}T00:10", 80.1),
                    weigh_in(f"{day}T23:50", 80.2),
                    weigh_in(f"{following}T00:10", 80.3),
                ]
                self.assertEqual(self.get(day, day).json, [{"date": day, "weight_kg": 80.1}])
                call = self.withings.measure_calls[0]
                self.assertEqual(call["enddate"] + 1 - call["startdate"], hours * 3600)

                self.withings.groups.pop(0)
                self.assertEqual(self.get(day, following).json, [
                    {"date": day, "weight_kg": 80.2}, {"date": following, "weight_kg": 80.3},
                ])

    def test_all_pages_are_read(self):
        self.withings.page_size = 2
        self.withings.groups = [weigh_in(f"2026-11-0{d}T07:00", 80 + d / 10) for d in range(1, 6)]
        # The first weigh-in of the day comes on a later page than the second
        self.withings.groups.append(weigh_in("2026-11-04T21:00", 99.0))
        self.assertEqual(
            [d["weight_kg"] for d in self.get().json], [80.1, 80.2, 80.3, 80.4, 80.5]
        )
        self.assertEqual([c.get("offset") for c in self.withings.measure_calls], [None, 2, 4])

    def test_pages_that_never_end(self):
        with mock.patch.object(self.withings, "_getmeas", return_value={
            "status": 0, "body": {"measuregrps": [], "more": 1, "offset": 5},
        }):
            self.assertFails(self.get(), 502)

    def test_same_number_as_the_sheet(self):
        self.withings.groups = [
            weigh_in("2026-10-25T00:05", 80.149, fat=14.0),
            weigh_in("2026-10-25T12:00", 81.0, fat=14.0),
            weigh_in("2026-10-26T06:00", 79.95, fat=14.0),
            weigh_in("2026-10-27T23:59", 80.25, fat=14.0),
        ]
        rows = self.get("2026-10-25", "2026-10-27").json
        self.assertEqual(len(rows), 3)
        client = build_withings(load_config())
        for row in rows:
            self.assertEqual(client.body_composition(row["date"])["weight"], row["weight_kg"])


class Refusals(Base):
    def test_keys(self):
        for key in (None, "", "wrong", RUN_KEY, "zażółć"):
            with self.subTest(key=key):
                self.assertFails(self.get(key=key), 401)
        self.assertEqual(self.withings.timeouts, [])

    def test_weight_key_opens_nothing_else(self):
        for path in ("/api/v1/run", "/api/v1/run?date=2026-11-01", "/api/v1/runs"):
            self.assertFails(self.get(path=path), 401)
        self.run_once.assert_not_called()
        self.assertEqual(self.get(path="/api/v1/run", key=RUN_KEY).status_code, 200)

    def test_dates(self):
        for query in (
            "", "?from=2026-11-01", "?to=2026-11-01",
            "?from=2026-11-31&to=2026-12-01", "?from=20261101&to=20261102",
            "?from=2026-11-01T00:00&to=2026-11-02", "?from=x&to=y",
            "?from=2026-11-02&to=2026-11-01",
            "?from=2026-01-01&to=2027-01-02",
        ):
            with self.subTest(query):
                self.assertFails(self.get(path="/api/v1/weight" + query), 400)
        self.assertEqual(self.withings.timeouts, [])

    def test_366_days_are_fine(self):
        self.assertEqual(self.get("2026-01-01", "2027-01-01").status_code, 200)

    def test_withings_down(self):
        for exc in (requests.ConnectionError("x"), requests.Timeout("x"), requests.HTTPError("x")):
            self.withings.fail = exc
            self.assertFails(self.get(), 502)
        self.assertEqual(set(self.withings.timeouts), {10})

    def test_refusal_tells_no_secret(self):
        self.write_tokens("old-access", "old-refresh")
        response = self.get()
        self.assertFails(response, 502)
        for secret in ("old-access", "old-refresh", SECRET, "bad token"):
            self.assertNotIn(secret, response.text)
        self.assertEqual(self.tokens(), {"access_token": "old-access", "refresh_token": "old-refresh"})

    def test_unusable_token_file(self):
        os.remove(self.tokens_file)
        response = self.get()
        self.assertFails(response, 502)
        self.assertNotIn(self.tokens_file, response.text)


class Login(Base):
    def setUp(self):
        super().setUp()
        self.withings.groups = [weigh_in("2026-11-02T07:00", 82.0)]

    def expire(self):
        """The login ran out: Withings refuses access-1, refresh-1 still works."""
        self.withings.access = "expired"

    def test_renewal(self):
        self.expire()
        self.assertEqual(self.get().status_code, 200)
        self.assertEqual(self.withings.renewals, 1)
        self.assertEqual(self.tokens(), {"access_token": "access-2", "refresh_token": "refresh-2"})

    def test_longer_old_file_leaves_nothing_behind(self):
        self.withings.refresh = "r" * 500
        self.write_tokens("access-1", "r" * 500)
        self.expire()
        self.assertEqual(self.get().status_code, 200)
        self.assertEqual(self.tokens()["refresh_token"], "refresh-2")

    def test_two_requests_and_the_daily_run_at_once(self):
        self.expire()
        # Nobody goes on before all three have been refused
        barrier = threading.Barrier(3)
        self.withings.on_rejected = lambda: barrier.wait(timeout=5)
        results = []
        jobs = [
            lambda: results.append(self.get().json[0]["weight_kg"]),
            lambda: results.append(self.get().json[0]["weight_kg"]),
            lambda: results.append(
                build_withings(load_config()).body_composition("2026-11-02")["weight"]
            ),
        ]
        threads = [threading.Thread(target=job) for job in jobs]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)

        self.assertEqual(results, [82.0] * 3)
        self.assertEqual((self.withings.renewals, self.withings.refused_renewals), (1, 0))
        self.assertEqual(self.tokens(), {"access_token": "access-2", "refresh_token": "refresh-2"})

    def test_client_made_before_somebody_else_renewed(self):
        old = build_withings(load_config())
        self.expire()
        self.get()
        self.assertEqual(old.weights(date(2026, 11, 2), date(2026, 11, 2)), {date(2026, 11, 2): 82.0})
        self.assertEqual((self.withings.renewals, self.withings.refused_renewals), (1, 0))


class WithoutTheNewVariables(Base):
    env = {}

    def test_only_the_weight_route_is_off(self):
        for key in (None, "", RUN_KEY):
            self.assertFails(self.get(key=key), 503)
        self.assertEqual(self.get(path="/api/v1/health/ready").status_code, 200)
        self.assertEqual(self.get(path="/api/v1/run", key=RUN_KEY).status_code, 200)

    def test_empty_counts_as_missing(self):
        with mock.patch.dict(os.environ, {"WEIGHT_API_KEY": " ", "DIETONEZ_API_TOKEN": ""}):
            config = load_config()
        self.assertIsNone(config.weight_api_key)
        self.assertIsNone(config.dietonez_api_token)


class DietonezToken(Base):
    def sent(self):
        """The request that really goes out for the Dietonez client Monitor builds."""
        with mock.patch("app.bootstrap.GoogleHealthClient"), mock.patch("app.bootstrap.SheetsClient"):
            client = build_monitor(load_config()).dietonez
        response = requests.Response()
        response.status_code, response._content = 200, b"{}"
        with mock.patch("requests.adapters.HTTPAdapter.send", return_value=response) as send:
            client.menu_summary("2026-11-01")
        return send.call_args.args[0]

    def test_without_a_token(self):
        request = self.sent()
        self.assertNotIn("Authorization", request.headers)
        self.assertEqual(request.url, "http://dietonez.test/api/v1/menu/summary?date=2026-11-01")

    def test_with_a_token(self):
        with mock.patch.dict(os.environ, {"DIETONEZ_API_TOKEN": "abc"}):
            request = self.sent()
        self.assertEqual(request.headers["Authorization"], "Bearer abc")
        self.assertEqual(request.url, "http://dietonez.test/api/v1/menu/summary?date=2026-11-01")


class WebPage(Base):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.web = Path(tmp.name) / "dist"
        (self.web / "assets").mkdir(parents=True)
        (self.web / "index.html").write_text("<title>Monitor</title>")
        (self.web / "assets" / "index-abc.js").write_text("1")
        (self.web.parent / "secret.txt").write_text("secret")
        self.patch(mock.patch("app.http.WEB_DIR", self.web))

    def open(self, path):
        response = self.app.test_client().get(path)
        self.addCleanup(response.close)
        return response

    def test_page_and_its_files_need_no_key(self):
        page = self.open("/")
        self.assertEqual((page.status_code, page.text), (200, "<title>Monitor</title>"))
        self.assertEqual(page.headers["Cache-Control"], "no-cache")
        self.assertIn("default-src 'self'", page.headers["Content-Security-Policy"])
        self.assertIn("immutable", self.open("/assets/index-abc.js").headers["Cache-Control"])

    def test_nothing_outside_the_page_is_served(self):
        for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt",
                     "//etc/passwd", "/.env", "/nothing", "/api/v1/nothing"):
            with self.subTest(path):
                response = self.open(path)
                self.assertNotEqual(response.status_code, 200)
                self.assertNotIn("secret", response.text)

    def test_the_api_keeps_its_answers(self):
        self.assertFails(self.open("/api/v1/run"), 401)
        self.assertFails(self.open("/api/v1/runs"), 401)

    def test_without_a_built_page(self):
        with mock.patch("app.http.WEB_DIR", self.web / "missing"):
            self.assertEqual(self.open("/").status_code, 404)
            self.assertEqual(self.open("/api/v1/health/ready").status_code, 200)


class DietInTheSheet(unittest.TestCase):
    def written(self, kcal, proteins, fats, carbs):
        """{(day, column): value} that a run for 2026-11-02 puts into the sheet."""
        health, withings, sheets, dietonez, colorer = (mock.Mock() for _ in range(5))
        health.sleep.return_value = {"sleep": [], "summary": {}}
        health.hrv.return_value = health.rhr.return_value = None
        health.steps.return_value = 9000
        withings.body_composition.return_value = {"weight": 82.0, "fat": None, "muscle": None}
        dietonez.menu_summary.return_value = {
            "kcal": kcal, "proteins": proteins, "fats": fats, "carbs": carbs,
        }
        colorer.get_color.return_value = None
        with mock.patch("builtins.print"):
            Monitor(health, withings, sheets, dietonez, colorer).insert_day("2026-11-02")
        return {call.args[:2]: call.args[2] for call in sheets.insert_cell.call_args_list}

    REST = {("2026-11-01", "steps [1]"): 9000, ("2026-11-02", "weight [kg]"): 82.0}

    def test_a_day_without_a_plan_leaves_the_diet_cells_alone(self):
        self.assertEqual(self.written(0, 0.0, 0, 0.0), self.REST)

    def test_a_plan_is_written_also_with_a_zero_in_it(self):
        self.assertEqual(self.written(2100.7, 160.2, 190.9, 0), {
            **self.REST,
            ("2026-11-01", "cal. [kcal]"): 2100,
            ("2026-11-01", "prot. [g]"): 160,
            ("2026-11-01", "fats [g]"): 190,
            ("2026-11-01", "carb. [g]"): 0,
        })


class NewWeekInTheSheet(unittest.TestCase):
    """The real SheetsClient on a made-up worksheet: a header and dates."""

    def setUp(self):
        self.dates = []
        self.colored = []
        self.client = SheetsClient.__new__(SheetsClient)
        self.client.col_idx = {"date [date]": 3, "steps [1]": 4, "carb. [g]": 9}
        self.client.sheet = mock.Mock()
        self.client.sheet.col_values.side_effect = lambda col: ["", "", "", "date [date]", *self.dates]
        self.client.sheet.insert_rows.side_effect = self.insert_rows
        self.client._color_row = lambda row, **_: self.colored.append(self.dates[row - 5])

    def insert_rows(self, rows, row, value_input_option):
        self.assertEqual(row, len(self.dates) + 5)  # right below the last date
        for cells in rows:
            self.assertEqual(cells[:-1], ["", ""])
            self.dates.append(cells[-1])

    def run_for(self, day):
        monitor = Monitor(mock.Mock(), mock.Mock(), self.client, mock.Mock(), mock.Mock())
        monitor.insert_week_if_needed(day)

    def test_a_sunday_adds_the_next_week_once(self):
        self.dates = ["2026-12-19", "2026-12-20"]
        self.run_for("2026-12-20")
        week = [f"2026-12-{d}" for d in range(21, 28)]
        self.assertEqual(self.dates, ["2026-12-19", "2026-12-20", *week])
        self.assertEqual(self.colored, ["2026-12-27"])
        for day in ("2026-12-20", "2026-12-13", "2025-10-05"):
            self.run_for(day)
        self.assertEqual(len(self.dates), 9)
        self.assertEqual(self.colored, ["2026-12-27"])

    def test_the_sheet_as_it_was_on_26_12_25(self):
        self.dates = ["2027-01-08", "2027-01-09"]
        self.run_for("2026-12-27")
        self.assertEqual(self.dates[-1], "2027-01-09")
        self.run_for("2027-01-03")
        self.assertEqual(self.dates[2:], ["2027-01-10"])
        self.assertEqual(self.colored, ["2027-01-10"])
        self.run_for("2027-01-10")
        self.assertEqual((len(self.dates), self.dates[-1]), (10, "2027-01-17"))

    def test_ends_on_a_sunday_whatever_day_was_last(self):
        for last in range(14, 21):  # Monday to Sunday
            with self.subTest(last):
                self.dates = [f"2026-12-{last}"]
                self.run_for("2026-12-20")
                self.assertEqual(self.dates[-1], "2026-12-27" if last == 20 else "2026-12-20")

    def test_at_most_one_week_and_only_on_sundays(self):
        self.dates = ["2026-12-20"]
        self.run_for("2026-12-21")
        self.assertEqual(len(self.dates), 1)
        self.run_for("2099-01-04")
        self.assertEqual(len(self.dates), 8)


if __name__ == "__main__":
    unittest.main()
