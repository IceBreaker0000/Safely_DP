"""Parse NASA's published missing-data table."""

from datetime import date
from html.parser import HTMLParser

PLATFORMS = {
    "MODIS": {"Terra (MODIS)", "Aqua (MODIS)"},
    "VIIRS_SNPP": {"Suomi NPP (VIIRS)"},
    "VIIRS_NOAA20": {"NOAA-20 (VIIRS)"},
    "VIIRS_NOAA21": {"NOAA-21 (VIIRS)"},
    "LANDSAT": {"Landsat", "LANDSAT", "Landsat 8", "Landsat 9"},
}


class MissingTableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self.row, self.cell = [], None, None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        if tag == "td":
            self.cell = ""

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data

    def handle_endtag(self, tag):
        if tag == "td" and self.cell is not None:
            if self.row is not None:
                self.row.append(self.cell.strip())
            self.cell = None
        if tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None


def parse_missing_table(payload):
    if (
        not isinstance(payload, dict)
        or payload.get("success") is not True
        or not isinstance(payload.get("html"), str)
    ):
        raise ValueError("NASA missing-data feed unavailable")
    parser = MissingTableParser()
    parser.feed(payload["html"])
    rows = []
    for cells in parser.rows:
        if len(cells) != 4:
            raise ValueError("NASA missing-data table format changed")
        for offset, processing in ((0, "SP"), (2, "NRT")):
            if not cells[offset] and not cells[offset + 1]:
                continue
            day = date.fromisoformat(cells[offset])
            rows.append(
                {
                    "date": str(day),
                    "satellite": cells[offset + 1],
                    "processing": processing,
                }
            )
    if payload.get("rowCount", 0) and not rows:
        raise ValueError("NASA table did not contain readable rows")
    return sorted(
        {(r["date"], r["satellite"], r["processing"]): r for r in rows}.values(),
        key=lambda r: (r["date"], r["satellite"], r["processing"]),
    )


def source_missing_days(rows, source, start, end):
    processing = "SP" if source.endswith("_SP") else "NRT"
    family = source.rsplit("_", 1)[0]
    allowed = PLATFORMS.get(family, set())
    return [
        row
        for row in rows
        if str(start) <= row["date"] <= str(end)
        and row["processing"] == processing
        and row["satellite"] in allowed
    ]
