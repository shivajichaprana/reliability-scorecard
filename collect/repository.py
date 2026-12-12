"""Read local repository exports bound to an exact supplied revision; no GitHub calls."""

from collect.model import Evidence, export_rows


def collect(source: object) -> list[Evidence]:
    return export_rows(source, "repository")
