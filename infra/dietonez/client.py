import requests
from typing import Any, Dict


class DietonezClient:
    def __init__(self, base_url: str, api_token: str | None = None):
        """
        base_url example: http://100.20.400.30:8000
        api_token: sent as a Bearer token; without one no such header is sent
        """
        self.base_url = base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {api_token}"} if api_token else None

    # ============================================================
    # Low-level HTTP
    # ============================================================

    def _get(self, path: str, params: Dict[str, str] | None = None) -> Dict[str, Any]:
        url = f"{self.base_url}{path}"

        response = requests.get(url, params=params, headers=self.headers)
        response.raise_for_status()
        return response.json()

    # ============================================================
    # Public API
    # ============================================================

    def menu_summary(self, date: str) -> Dict[str, Any]:
        """
        Returns raw menu summary for given date.

        Expected keys (example):
        {
            "kcal": float,
            "proteins": float,
            "fats": float,
            "carbs": float
        }
        """
        return self._get(
            "/api/v1/menu/summary",
            params={"date": date},
        )
