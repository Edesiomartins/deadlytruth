"""Timeout de votação vira abstenção sem esperar o relógio real (F0.9)."""

from game.voting_rules import fill_missing_votes


def test_missing_voters_become_abstentions_without_replacing_cast_votes():
    filled = fill_missing_votes(
        ["1", "2", "3"],
        {"1": "culpado"},
    )

    assert filled == {"1": "culpado", "2": "abstencao", "3": "abstencao"}
