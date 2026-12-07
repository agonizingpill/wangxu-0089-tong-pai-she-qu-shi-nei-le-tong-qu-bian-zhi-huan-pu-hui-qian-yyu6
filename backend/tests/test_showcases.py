from itertools import combinations

import pytest

from core.errors import DomainError
from domain import showcases
from tests.fake_db import FakeConn

EDITIONS = ["ED-A", "ED-B", "ED-C", "ED-D"]
ACTOR = "operator"
CODE = "RH-DEMO"


def add_ballot(conn, evaluator, ranking):
    conn.ballots[(CODE, evaluator)] = {"rehearsal_code": CODE, "evaluator_code": evaluator, "ranking": ranking}


def grant(conn, evaluator, seq):
    form = showcases.ConsentForm(evaluator_code=evaluator, decision_seq=seq, consent=True)
    return showcases.decide(conn, CODE, form, ACTOR)


def revoke(conn, evaluator, seq):
    form = showcases.WithdrawalForm(evaluator_code=evaluator, decision_seq=seq)
    return showcases.withdraw(conn, CODE, form, ACTOR)


def sample_codes(row):
    return [item["evaluator_code"] for item in row["snapshot"]["samples"]]


def entry(row, evaluator):
    for group in ("public_ballots", "private_ballots"):
        for item in row["snapshot"][group]:
            if item["evaluator_code"] == evaluator:
                return item
    raise KeyError(evaluator)


def test_kendall_tau_counts_disagreeing_pairs():
    assert showcases.kendall_tau(["ED-A", "ED-B", "ED-C"], ["ED-A", "ED-B", "ED-C"]) == 0
    assert showcases.kendall_tau(["ED-A", "ED-B", "ED-C"], ["ED-C", "ED-B", "ED-A"]) == 3
    assert showcases.kendall_tau(["ED-A", "ED-B", "ED-C"], ["ED-B", "ED-A", "ED-C"]) == 1


def test_showcase_stays_empty_until_two_public_consents():
    conn = FakeConn()
    add_ballot(conn, "EVAL-A", EDITIONS)
    add_ballot(conn, "EVAL-B", list(reversed(EDITIONS)))
    first = grant(conn, "EVAL-A", 1)
    assert first["snapshot"]["samples"] == []
    assert first["snapshot"]["empty_reason"] == "Fewer than two evaluators keep an effective public ballot"
    second = grant(conn, "EVAL-B", 1)
    assert sample_codes(second) == ["EVAL-A", "EVAL-B"]
    assert second["snapshot"]["empty_reason"] is None
    assert second["showcase_revision"] == 2


def test_pair_minimises_total_nearest_distance_with_worst_case_tiebreak():
    conn = FakeConn()
    base = ["ED-A", "ED-B", "ED-C", "ED-D"]
    add_ballot(conn, "EVAL-A", base)
    add_ballot(conn, "EVAL-B", ["ED-A", "ED-B", "ED-D", "ED-C"])
    add_ballot(conn, "EVAL-C", ["ED-B", "ED-A", "ED-C", "ED-D"])
    add_ballot(conn, "EVAL-D", list(reversed(base)))
    for name in ("EVAL-A", "EVAL-B", "EVAL-C", "EVAL-D"):
        row = grant(conn, name, 1)
    # Brute-force every pair: the winner must minimise the sum, then the worst case.
    rankings = {"EVAL-A": base, "EVAL-B": ["ED-A", "ED-B", "ED-D", "ED-C"],
                "EVAL-C": ["ED-B", "ED-A", "ED-C", "ED-D"], "EVAL-D": list(reversed(base))}
    scored = []
    for pair in combinations(rankings, 2):
        nearest = [min(showcases.kendall_tau(rankings[code], rankings[sample]) for sample in pair)
                   for code in rankings]
        scored.append(((sum(nearest), max(nearest), tuple(sorted(pair))), pair))
    expected = min(scored, key=lambda item: item[0])[1]
    assert sample_codes(row) == list(expected)
    # A sample's own ballot is identical to itself, so its nearest distance is zero.
    assert entry(row, expected[0])["kendall_tau"] == 0
    assert entry(row, expected[0])["nearest_sample"] == expected[0]


def test_ballot_far_from_both_samples_is_flagged_but_still_routed_to_closer_one():
    conn = FakeConn()
    add_ballot(conn, "EVAL-A", ["ED-A", "ED-B", "ED-C", "ED-D"])
    add_ballot(conn, "EVAL-D", ["ED-D", "ED-C", "ED-B", "ED-A"])
    add_ballot(conn, "EVAL-E", ["ED-C", "ED-A", "ED-D", "ED-B"])
    for name in ("EVAL-A", "EVAL-D", "EVAL-E"):
        row = grant(conn, name, 1)
    assert sample_codes(row) == ["EVAL-A", "EVAL-D"]
    outlier = entry(row, "EVAL-E")
    # Kendall tau of 3 on six pairs reaches the "far" threshold for either sample.
    assert outlier["kendall_tau"] == 3
    assert outlier["far_from_both_samples"] is True
    assert outlier["nearest_sample"] in sample_codes(row)
    assert entry(row, "EVAL-A")["far_from_both_samples"] is False


def test_withdrawal_takes_down_whole_pair_and_reselects_from_remaining():
    conn = FakeConn()
    add_ballot(conn, "EVAL-A", EDITIONS)
    add_ballot(conn, "EVAL-B", ["ED-A", "ED-B", "ED-D", "ED-C"])
    add_ballot(conn, "EVAL-C", ["ED-B", "ED-A", "ED-C", "ED-D"])
    for name in ("EVAL-A", "EVAL-B", "EVAL-C"):
        row = grant(conn, name, 1)
    assert sample_codes(row) == ["EVAL-A", "EVAL-B"]
    updated = revoke(conn, "EVAL-A", 2)
    assert sample_codes(updated) == ["EVAL-B", "EVAL-C"]
    assert entry(updated, "EVAL-A")["consent"] is False
    assert "ranking" not in entry(updated, "EVAL-A")
    again = revoke(conn, "EVAL-B", 2)
    assert again["snapshot"]["samples"] == []
    assert again["snapshot"]["empty_reason"] == "Fewer than two evaluators keep an effective public ballot"


def test_stale_out_of_order_consent_cannot_resurrect_a_withdrawn_ballot():
    conn = FakeConn()
    add_ballot(conn, "EVAL-A", EDITIONS)
    add_ballot(conn, "EVAL-B", list(reversed(EDITIONS)))
    grant(conn, "EVAL-A", 1)
    grant(conn, "EVAL-B", 1)
    revoke(conn, "EVAL-A", 2)
    # A late-arriving copy of the old seq=1 grant must be rejected.
    stale = showcases.ConsentForm(evaluator_code="EVAL-A", decision_seq=1, consent=True)
    with pytest.raises(DomainError) as exc:
        showcases.decide(conn, CODE, stale, ACTOR)
    assert exc.value.status == 409
    latest = showcases.current(conn, CODE)
    assert "EVAL-A" not in sample_codes(latest)
    assert entry(latest, "EVAL-A")["consent"] is False
    # A genuinely newer grant can re-publish.
    restored = grant(conn, "EVAL-A", 3)
    assert sample_codes(restored) == ["EVAL-A", "EVAL-B"]


def test_only_original_ballots_of_consenting_evaluators_are_published():
    conn = FakeConn()
    add_ballot(conn, "EVAL-A", EDITIONS)
    add_ballot(conn, "EVAL-B", ["ED-A", "ED-B", "ED-D", "ED-C"])
    add_ballot(conn, "EVAL-C", ["ED-B", "ED-A", "ED-C", "ED-D"])
    grant(conn, "EVAL-A", 1)
    row = grant(conn, "EVAL-B", 1)
    snapshot = row["snapshot"]
    assert {item["evaluator_code"] for item in snapshot["samples"]} == {"EVAL-A", "EVAL-B"}
    for sample in snapshot["samples"]:
        assert set(sample["ranking"]) == set(EDITIONS)
    private = entry(row, "EVAL-C")
    assert private["consent"] is False
    # Distances to the public samples may be shown for transparency, but the
    # ordering of a non-consenting ballot must never leave the service.
    assert "ranking" not in private
    assert private["nearest_sample"] in {"EVAL-A", "EVAL-B"}
    assert isinstance(private["kendall_tau"], int)
    with pytest.raises(AssertionError):
        FakeConn().execute("SELECT nope")
