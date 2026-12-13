"""Exact weighted tier comparisons and display-only decimal percentages."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal, localcontext
from itertools import pairwise

from collect.model import fields, slug


@dataclass(frozen=True)
class Tier:
    name: str
    minimum_percent: int


@dataclass(frozen=True)
class Policy:
    tiers: tuple[Tier, ...]

    @classmethod
    def parse(cls, source: object = None) -> Policy:
        if source is None:
            return cls(
                (Tier("needs-work", 0), Tier("bronze", 70), Tier("silver", 85), Tier("gold", 95))
            )
        row = fields(source, {"version", "tiers"})
        if type(row["version"]) is not int or row["version"] != 1:
            raise ValueError("Tier policy version must be integer 1.")
        if not isinstance(row["tiers"], list) or not row["tiers"]:
            raise ValueError("Tier policy must contain thresholds.")
        tiers = []
        for item in row["tiers"]:
            entry = fields(item, {"name", "minimum_percent"})
            minimum = entry["minimum_percent"]
            if type(minimum) is not int or not 0 <= minimum <= 100:
                raise ValueError("Tier thresholds must be integer percentages from 0 to 100.")
            tiers.append(Tier(slug(entry["name"]), minimum))
        if tiers[0].minimum_percent != 0:
            raise ValueError("Tier policy must start at zero.")
        if len({tier.name for tier in tiers}) != len(tiers) or any(
            left.minimum_percent >= right.minimum_percent for left, right in pairwise(tiers)
        ):
            raise ValueError("Tier names must be unique and thresholds strictly increasing.")
        return cls(tuple(tiers))

    def classify(self, earned: int, total: int) -> str:
        counts(earned, total)
        return next(
            tier.name
            for tier in reversed(self.tiers)
            if 100 * earned >= tier.minimum_percent * total
        )

    def report(self) -> dict[str, object]:
        return {
            "version": 1,
            "tiers": [
                {"name": tier.name, "minimum_percent": tier.minimum_percent} for tier in self.tiers
            ],
        }


def counts(earned: int, total: int) -> None:
    if type(earned) is not int or type(total) is not int or not 0 <= earned <= total or total <= 0:
        raise ValueError("Weights require integers with positive total and 0 <= earned <= total.")


def percentage(earned: int, total: int) -> str:
    counts(earned, total)
    with localcontext() as context:
        context.prec = max(28, len(str(earned)) + len(str(total)) + 12)
        value = Decimal(100 * earned) / Decimal(total)
        return format(value.quantize(Decimal("0.000001"), rounding=ROUND_DOWN), "f")
