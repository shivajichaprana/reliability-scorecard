"""Read sanitized cloud-source export objects; no AWS SDK, discovery or API calls."""

from collect.model import Evidence, export_rows


def collect(source: object) -> list[Evidence]:
    return export_rows(source, "cloud")
