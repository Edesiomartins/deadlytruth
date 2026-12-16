"""Regras puras da votação, sem esperar o relógio."""

from __future__ import annotations

from typing import Iterable


def fill_missing_votes(eligible_ids: Iterable[str], votes: dict[str, str] | None) -> dict[str, str]:
    """Quem não votou até o timeout se abstém. Votos já dados permanecem."""
    filled = {str(voter): vote for voter, vote in (votes or {}).items()}
    for voter_id in eligible_ids:
        filled.setdefault(str(voter_id), "abstencao")
    return filled
