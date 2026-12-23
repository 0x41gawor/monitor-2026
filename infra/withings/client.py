import hmac
import hashlib
import json
import threading
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests


class WithingsError(RuntimeError):
    """
    Withings answered, but refused. `step` and `status` are safe to show to a
    caller; the message also holds Withings' own error text, for the logs.
    """

    def __init__(self, step: str, payload: dict):
        self.step = step
        self.status = payload.get("status")
        super().__init__(
            f"Withings {step} failed: status={self.status} error={payload.get('error')}"
        )


class WithingsClient:
    BASE_URL = "https://wbsapi.withings.net"
    MEASURE_PATH = "/measure"

    # meastype ids
    WEIGHT = 1
    FAT_MASS = 8
    MUSCLE_MASS = 76

    TIMEOUT_SECONDS = 10

    # Shared by every client in the process (daily run, HTTP requests): held
    # while the token file is read or the login is renewed. See _refresh_tokens.
    _tokens_lock = threading.Lock()

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        tokens_file: str,
        timezone: str,
    ):
        self.client_id = client_id
        self.client_secret = client_secret
        self.tokens_file = tokens_file
        self.tz = ZoneInfo(timezone)

        with self._tokens_lock:
            self._load_tokens()

    # ============================================================
    # Low-level HTTP
    # ============================================================

    def _post(self, path: str, data: dict, headers: dict | None = None) -> dict:
        """
        Withings answers 200 with {"status": int, "body": {...}}.
        status 0 == ok, 401 == invalid/expired access token.
        """
        response = requests.post(
            f"{self.BASE_URL}{path}",
            data=data,
            headers=headers,
            timeout=self.TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        return response.json()

    def _measure(self, params: dict) -> dict:
        for attempt in (1, 2):
            access_token = self.access_token
            payload = self._post(
                self.MEASURE_PATH,
                {"action": "getmeas", **params},
                headers={"Authorization": f"Bearer {access_token}"},
            )

            if payload["status"] == 401 and attempt == 1:
                self._refresh_tokens(rejected=access_token)
                continue

            if payload["status"] != 0:
                raise WithingsError("getmeas", payload)
            return payload["body"]

    # ============================================================
    # Signing / token handling
    # ============================================================

    def _sign(self, *parts) -> str:
        message = ",".join(str(p) for p in parts)
        return hmac.new(
            self.client_secret.encode("utf-8"),
            message.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def _get_nonce(self) -> str:
        timestamp = int(time.time())
        payload = self._post(
            "/v2/signature",
            {
                "action": "getnonce",
                "client_id": self.client_id,
                "timestamp": timestamp,
                "signature": self._sign("getnonce", self.client_id, timestamp),
            },
        )
        if payload["status"] != 0:
            raise WithingsError("getnonce", payload)
        return payload["body"]["nonce"]

    def _load_tokens(self):
        with open(self.tokens_file, "r", encoding="utf-8") as f:
            data = json.load(f)

        self.access_token = data.get("access_token")
        self.refresh_token = data.get("refresh_token")

        if not self.access_token or not self.refresh_token:
            raise RuntimeError("Invalid Withings token file")

    def _save_tokens(self):
        text = json.dumps(
            {
                "access_token": self.access_token,
                "refresh_token": self.refresh_token,
            },
            indent=2,
        )
        # The file is mounted into the container on its own, so it can't be
        # replaced by a rename ("Device or resource busy"). Overwrite it in one
        # write and cut the rest off, so that it is never empty in between.
        with open(self.tokens_file, "r+", encoding="utf-8") as f:
            f.write(text)
            f.truncate()

    def _refresh_tokens(self, rejected: str):
        """
        Renews the login, one client at a time: a refresh token stops working
        once its successor is in use, so two renewals at once could lose the
        login. `rejected` is the access token that Withings refused; if the
        file holds another one by now, somebody renewed it: use that.
        """
        with self._tokens_lock:
            self._load_tokens()
            if self.access_token == rejected:
                self._renew_login()

    def _renew_login(self):
        nonce = self._get_nonce()

        payload = self._post(
            "/v2/oauth2",
            {
                "action": "requesttoken",
                "client_id": self.client_id,
                "nonce": nonce,
                "signature": self._sign("requesttoken", self.client_id, nonce),
                "grant_type": "refresh_token",
                "refresh_token": self.refresh_token,
            },
        )
        if payload["status"] != 0:
            raise WithingsError("token refresh", payload)

        body = payload["body"]

        # The refresh token rotates on every refresh: always store the new one
        self.access_token = body["access_token"]
        self.refresh_token = body["refresh_token"]

        self._save_tokens()

    # ============================================================
    # Helpers
    # ============================================================

    def _day_start(self, day: date) -> int:
        """Local midnight as a unix timestamp; right when the clocks change too."""
        return int(datetime(day.year, day.month, day.day, tzinfo=self.tz).timestamp())

    @staticmethod
    def _values(group: dict) -> dict:
        """{meastype: value rounded to 1 decimal} of one weigh-in."""
        return {
            m["type"]: round(m["value"] * 10 ** m["unit"], 1)
            for m in group["measures"]
        }

    # ============================================================
    # Public API
    # ============================================================

    def weights(self, first: date, last: date) -> dict[date, float]:
        """
        {day: kg} of the first weigh-in of every local day from `first` to
        `last` (both included), oldest first. Days without one are left out.
        """
        params = {
            "meastypes": str(self.WEIGHT),
            "category": 1,
            "startdate": self._day_start(first),
            "enddate": self._day_start(last + timedelta(days=1)) - 1,
        }

        groups = []
        offsets = set()
        while True:
            body = self._measure(params)
            groups += body.get("measuregrps") or []
            if not body.get("more"):
                break
            # A long range comes in pages: ask again from the given offset
            offset = body.get("offset")
            if not offset or offset in offsets:
                raise RuntimeError("Withings getmeas: more pages, but no new offset")
            offsets.add(offset)
            params = {**params, "offset": offset}

        result: dict[date, float] = {}
        for group in sorted(groups, key=lambda g: g["date"]):
            day = datetime.fromtimestamp(group["date"], self.tz).date()
            weight = self._values(group).get(self.WEIGHT)
            if weight is not None and first <= day <= last:
                result.setdefault(day, weight)
        return result

    def body_composition(self, date: str) -> dict:
        """
        First weigh-in of the given day (local time) as
        {"weight": kg, "fat": kg, "muscle": kg}; missing values are None.
        """
        day_start = datetime.fromisoformat(date).replace(tzinfo=self.tz)
        day_end = day_start + timedelta(days=1)

        body = self._measure(
            {
                "meastypes": f"{self.WEIGHT},{self.FAT_MASS},{self.MUSCLE_MASS}",
                "category": 1,
                "startdate": int(day_start.timestamp()),
                "enddate": int(day_end.timestamp()) - 1,
            }
        )

        groups = sorted(body.get("measuregrps") or [], key=lambda g: g["date"])
        if not groups:
            print(f"No body composition data for {date}")
            return {"weight": None, "fat": None, "muscle": None}

        values = self._values(groups[0])
        return {
            "weight": values.get(self.WEIGHT),
            "fat": values.get(self.FAT_MASS),
            "muscle": values.get(self.MUSCLE_MASS),
        }
