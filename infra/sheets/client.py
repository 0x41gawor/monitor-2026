from dataclasses import fields
from datetime import datetime, timedelta
import gspread
from google.oauth2.service_account import Credentials
from monitor.snapshot import DaySnapshot


# ============================================================
# Colors
# ============================================================

LIGHT_BLUE_3 = {
    "red": 0.8235,
    "green": 0.8902,
    "blue": 0.9882,
}


# ============================================================
# Client
# ============================================================

class SheetsClient:
    def __init__(self, credentials_file: str, spreadsheet_key: str, worksheet: str):
        creds = Credentials.from_service_account_file(
            credentials_file,
            scopes=["https://www.googleapis.com/auth/spreadsheets"],
        )

        self.sheet = (
            gspread.authorize(creds)
            .open_by_key(spreadsheet_key)
            .worksheet(worksheet)
        )

        headers = self.sheet.row_values(4)
        self.col_idx = {h: i + 1 for i, h in enumerate(headers)}

    # ============================================================
    # Helpers
    # ============================================================

    def _find_date_row(self, date_str: str) -> int:
        col = self.col_idx["date [date]"]
        for i, v in enumerate(self.sheet.col_values(col)[4:], start=5):
            if v.strip() == date_str:
                return i
        raise RuntimeError(f"Date {date_str} not found")

    def _colnum_to_letter(self, n: int) -> str:
        """
        1 -> A
        26 -> Z
        27 -> AA
        """
        result = ""
        while n > 0:
            n, rem = divmod(n - 1, 26)
            result = chr(65 + rem) + result
        return result

    def _color_row(self, row: int, start_col: int, end_col: int, color: dict):
        start_letter = self._colnum_to_letter(start_col)
        end_letter = self._colnum_to_letter(end_col)

        self.sheet.format(
            f"{start_letter}{row}:{end_letter}{row}",
            {"backgroundColor": color},
        )

    def is_sunday(self, date_str: str) -> bool:
        return datetime.fromisoformat(date_str).weekday() == 6

    def _hex_to_rgb01(self, hex_color: str) -> dict:
        hex_color = hex_color.lstrip("#")
        if len(hex_color) != 6:
            raise ValueError(f"Invalid hex color: {hex_color}")

        r = int(hex_color[0:2], 16) / 255
        g = int(hex_color[2:4], 16) / 255
        b = int(hex_color[4:6], 16) / 255

        return {"red": r, "green": g, "blue": b}


    # ============================================================
    # Public API
    # ============================================================

    def insert_cell(self, date_str: str, header: str, value):
        row = self._find_date_row(date_str)
        col = self.col_idx[header]
        self.sheet.update_cell(row, col, value)


    def insert_day(self, date_str: str, snapshot: DaySnapshot):
        row = self._find_date_row(date_str)

        for f in fields(snapshot):
            value = getattr(snapshot, f.name)
            if value is None:
                continue

            col = self.col_idx.get(f.metadata.get("sheet"))
            if col:
                self.sheet.update_cell(row, col, value)

    def insert_week_template(self, sunday: str):
        """
        Append the week after the given Sunday, up to the next Sunday, and
        color that last row. Days that the sheet already has are not added
        again, so repeating a run changes nothing. At most one week per call.
        """
        date_col = self.col_idx["date [date]"]
        values = self.sheet.col_values(date_col)
        last_row = len(values)
        last_date = datetime.fromisoformat(values[-1]).date()

        next_sunday = datetime.fromisoformat(sunday).date() + timedelta(days=7)
        if last_date >= next_sunday:
            return

        # The sheet normally ends on a Sunday (7 new days), but after a row
        # was deleted by hand it may end on any other day (fewer)
        new_days = 7 - last_date.isoweekday() % 7

        rows = [
            [""] * (date_col - 1) + [(last_date + timedelta(days=i)).isoformat()]
            for i in range(1, new_days + 1)
        ]

        self.sheet.insert_rows(
            rows,
            row=last_row + 1,
            value_input_option="USER_ENTERED",
        )

        last_new_row = last_row + new_days

        # kolorujemy ostatni nowo dodany wiersz (od steps do carb.),
        # zakres z nagłówków, bo kolumny w arkuszu się przesuwają
        self._color_row(
            row=last_new_row,
            start_col=self.col_idx["steps [1]"],
            end_col=self.col_idx["carb. [g]"],
            color=LIGHT_BLUE_3,
        )

    def color_cell(self, date_str: str, header: str, hex_color: str):
        row = self._find_date_row(date_str) -1
        col = self.col_idx[header] -1

        color = self._hex_to_rgb01(hex_color)

        request = {
            "requests": [
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": self.sheet.id,
                            "startRowIndex": row,
                            "endRowIndex": row + 1,
                            "startColumnIndex": col,
                            "endColumnIndex": col + 1,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": color
                            }
                        },
                        "fields": "userEnteredFormat.backgroundColor",
                    }
                }
            ]
        }

        self.sheet.spreadsheet.batch_update(request)

    def read_value(self, row: int, header: str):
        """
        Atomic read of a single cell value.
        """
        col = self.col_idx[header]
        return self.sheet.cell(row, col).value
    
    def read_range(
        self,
        start_row: int,
        end_row: int,
        headers: list[str],
        ) -> list[dict[str, str]]:
        """
        Reads a rectangular range in ONE API call.
        Returns list of dicts: [{header: value, ...}, ...]
        """

        cols = [self.col_idx[h] for h in headers]
        start_col = min(cols)
        end_col = max(cols)

        start_letter = self._colnum_to_letter(start_col)
        end_letter = self._colnum_to_letter(end_col)

        rng = f"{start_letter}{start_row}:{end_letter}{end_row}"
        values = self.sheet.get(rng)

        result = []
        for row in values:
            row_dict = {}
            for h, col in zip(headers, cols):
                idx = col - start_col
                row_dict[h] = row[idx] if idx < len(row) else ""
            result.append(row_dict)

        return result

    def color_cell_by_row(self, row: int, header: str, hex_color: str):
        """
        Colors a single cell by absolute row number.
        Row is 1-based (Google Sheets convention).
        """

        row_idx = row - 1
        col_idx = self.col_idx[header] - 1

        color = self._hex_to_rgb01(hex_color)

        request = {
            "requests": [
                {
                    "repeatCell": {
                        "range": {
                            "sheetId": self.sheet.id,
                            "startRowIndex": row_idx,
                            "endRowIndex": row_idx + 1,
                            "startColumnIndex": col_idx,
                            "endColumnIndex": col_idx + 1,
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "backgroundColor": color
                            }
                        },
                        "fields": "userEnteredFormat.backgroundColor",
                    }
                }
            ]
        }

        self.sheet.spreadsheet.batch_update(request)

    def batch_color_cells(self, requests: list[dict]):
        """
        Executes a batchUpdate with multiple repeatCell requests.
        """
        if not requests:
            return

        self.sheet.spreadsheet.batch_update({
            "requests": requests
        })

    def build_color_request(self, row: int, header: str, hex_color: str) -> dict:
        """
        Builds a repeatCell request without executing it.
        Row is 1-based.
        """
        row_idx = row - 1
        col_idx = self.col_idx[header] - 1

        color = self._hex_to_rgb01(hex_color)

        return {
            "repeatCell": {
                "range": {
                    "sheetId": self.sheet.id,
                    "startRowIndex": row_idx,
                    "endRowIndex": row_idx + 1,
                    "startColumnIndex": col_idx,
                    "endColumnIndex": col_idx + 1,
                },
                "cell": {
                    "userEnteredFormat": {
                        "backgroundColor": color
                    }
                },
                "fields": "userEnteredFormat.backgroundColor",
            }
        }
