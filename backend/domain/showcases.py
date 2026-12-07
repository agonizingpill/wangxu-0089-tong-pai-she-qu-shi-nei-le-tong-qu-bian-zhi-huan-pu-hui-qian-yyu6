"""Pick the two public sample ballots for the post-rehearsal listening showcase.

Only evaluators whose latest consent decision says "public" may donate a sample,
and the donation must be their own original rehearsal ballot. Each decision moves
a strictly increasing per-evaluator sequence forward, so a late record carrying an
old sequence can never resurrect a ballot that was withdrawn.

Every ballot is compared against whichever sample is closer, measured by Kendall
tau distance (the number of candidate pairs whose order disagrees). The sample
pair is chosen by lexicographic optimisation:

1. minimum sum of nearest-sample distances, so a majority of listeners see an
   arrangement close to their own ballot;
2. then minimum worst-case nearest distance, so an outlier far from both samples
   is still pulled as close as possible;
3. then the lexicographically smaller evaluator codes for a deterministic result.

If fewer than two evaluators keep a public ballot, no pair can be formed and the
showcase stays empty rather than publishing a single or duplicated sample.
"""
from itertools import combinations

from pydantic import BaseModel, Field
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain.rehearsals import rehearsal
from domain.scores import Ref


class ConsentForm(BaseModel):
    evaluator_code: Ref
    decision_seq: int = Field(gt=0)
    consent: bool


class WithdrawalForm(BaseModel):
    evaluator_code: Ref
    decision_seq: int = Field(gt=0)


def kendall_tau(left: list[Ref], right: list[Ref]) -> int:
    """Count candidate pairs whose relative order differs between two rankings."""
    position = {code: index for index, code in enumerate(right)}
    ordered = [position[code] for code in left]
    distance = 0
    for index, earlier in enumerate(ordered):
        for later in ordered[index + 1:]:
            if earlier > later:
                distance += 1
    return distance


def select_pair(ballots: list[dict]) -> dict | None:
    """Choose two sample ballots from authorised evaluators (public ballots only).

    ``ballots`` must contain only eligible rows: evaluators whose latest decision
    grants consent and who handed in a complete rehearsal ballot.
    """
    if len(ballots) < 2:
        return None
    distances = {}
    for left, right in combinations(ballots, 2):
        value = kendall_tau(left["ranking"], right["ranking"])
        distances[(left["evaluator_code"], right["evaluator_code"])] = value
        distances[(right["evaluator_code"], left["evaluator_code"])] = value

    def nearest_distance(ballot, samples):
        return min(
            0 if ballot["evaluator_code"] == sample["evaluator_code"]
            else distances[(ballot["evaluator_code"], sample["evaluator_code"])]
            for sample in samples
        )

    best = None
    for pair in combinations(ballots, 2):
        nearest = [nearest_distance(ballot, pair) for ballot in ballots]
        score = (sum(nearest), max(nearest), tuple(sorted(item["evaluator_code"] for item in pair)))
        if best is None or score < best[0]:
            best = (score, pair)
    sample_a, sample_b = best[1]
    return {
        "sample_codes": [sample_a["evaluator_code"], sample_b["evaluator_code"]],
        "sample_ballots": [
            {"evaluator_code": sample_a["evaluator_code"], "ranking": list(sample_a["ranking"])},
            {"evaluator_code": sample_b["evaluator_code"], "ranking": list(sample_b["ranking"])},
        ],
        "max_pairs": len(ballots[0]["ranking"]) * (len(ballots[0]["ranking"]) - 1) // 2,
    }


def current_consents(conn, code):
    """Latest consent decision per evaluator. The table keeps only the newest seq."""
    return conn.execute(
        "SELECT evaluator_code, consent, decision_seq FROM ballot_consents "
        "WHERE rehearsal_code=%s ORDER BY evaluator_code",
        (code,),
    ).fetchall()


def _eligible_ballots(conn, code):
    """Ballots still backed by an effective public consent, ordered deterministically."""
    return conn.execute(
        "SELECT b.evaluator_code, b.ranking FROM rehearsal_ballots AS b "
        "JOIN ballot_consents AS c ON c.rehearsal_code=b.rehearsal_code "
        "AND c.evaluator_code=b.evaluator_code AND c.consent "
        "WHERE b.rehearsal_code=%s ORDER BY b.evaluator_code",
        (code,),
    ).fetchall()


def _build_snapshot(conn, code, reason: str):
    consents = current_consents(conn, code)
    authorised = {row["evaluator_code"] for row in consents if row["consent"]}
    eligible = _eligible_ballots(conn, code)
    all_ballots = conn.execute(
        "SELECT evaluator_code, ranking FROM rehearsal_ballots WHERE rehearsal_code=%s "
        "ORDER BY evaluator_code",
        (code,),
    ).fetchall()
    pair = select_pair(eligible)
    samples = pair["sample_ballots"] if pair else []
    sample_by_code = {item["evaluator_code"]: item for item in samples}

    def nearest(ballot):
        if not samples:
            return None
        measured = [
            (kendall_tau(ballot["ranking"], item["ranking"]), item["evaluator_code"]) for item in samples
        ]
        distance, sample_code = min(measured)
        return distance, sample_code

    public_entries, private_entries = [], []
    far_threshold = (pair["max_pairs"] + 1) // 2 if pair else None
    for ballot in all_ballots:
        match = nearest(ballot)
        entry = {
            "evaluator_code": ballot["evaluator_code"],
            "consent": ballot["evaluator_code"] in authorised,
            "nearest_sample": match[1] if match else None,
            "kendall_tau": match[0] if match else None,
        }
        if match and pair:
            entry["far_from_both_samples"] = match[0] >= far_threshold
        if entry["consent"]:
            if ballot["evaluator_code"] in sample_by_code:
                entry["ranking"] = list(sample_by_code[ballot["evaluator_code"]]["ranking"])
            public_entries.append(entry)
        else:
            # Withdrawn or never-authorised ballots never expose their ordering.
            private_entries.append(entry)

    return {
        "rehearsal_code": code,
        "selection_rule": (
            "Two distinct evaluators with effective public consent each donate one original ballot. "
            "Each ballot is compared to its closer sample by Kendall tau distance; the pair minimising "
            "the sum of nearest distances wins, ties broken by the worst-case nearest distance (outliers "
            "far from both samples), then by evaluator code."
        ),
        "empty_reason": reason if not samples else None,
        "samples": samples,
        "public_ballots": public_entries,
        "private_ballots": private_entries,
        "consent_decisions": [
            {"evaluator_code": row["evaluator_code"], "consent": row["consent"], "decision_seq": row["decision_seq"]}
            for row in consents
        ],
    }


def _next_revision(conn, code):
    row = conn.execute(
        "SELECT max(showcase_revision) AS revision FROM ballot_showcases WHERE rehearsal_code=%s", (code,),
    ).fetchone()
    return (row["revision"] or 0) + 1


def decide(conn, code, form, actor):
    """Record a consent grant or withdrawal and republish the sample pair atomically."""
    rehearsal(conn, code, lock=True)
    prior = conn.execute(
        "SELECT decision_seq, consent FROM ballot_consents WHERE rehearsal_code=%s AND evaluator_code=%s",
        (code, form.evaluator_code),
    ).fetchone()
    if prior is not None and form.decision_seq <= prior["decision_seq"]:
        raise DomainError(
            409,
            "A newer consent decision already exists; stale out-of-order records cannot change the showcase",
        )
    conn.execute(
        "INSERT INTO ballot_consents(rehearsal_code,evaluator_code,consent,decision_seq,recorded_by) "
        "VALUES (%s,%s,%s,%s,%s) ON CONFLICT (rehearsal_code,evaluator_code) DO UPDATE SET "
        "consent=EXCLUDED.consent,decision_seq=EXCLUDED.decision_seq,recorded_by=EXCLUDED.recorded_by,"
        "received_at=now()",
        (code, form.evaluator_code, form.consent, form.decision_seq, actor),
    )
    revision = _next_revision(conn, code)
    reason = "Fewer than two evaluators keep an effective public ballot"
    snapshot = _build_snapshot(conn, code, reason)
    return conn.execute(
        "INSERT INTO ballot_showcases(rehearsal_code,showcase_revision,decided_by,decision_seq,consent,snapshot) "
        "VALUES (%s,%s,%s,%s,%s,%s) RETURNING *",
        (code, revision, form.evaluator_code, form.decision_seq, form.consent, Jsonb(snapshot)),
    ).fetchone()


def withdraw(conn, code, form, actor):
    return decide(conn, code, ConsentForm(
        evaluator_code=form.evaluator_code, decision_seq=form.decision_seq, consent=False,
    ), actor)


def current(conn, code):
    rehearsal(conn, code)
    row = conn.execute(
        "SELECT * FROM ballot_showcases WHERE rehearsal_code=%s ORDER BY showcase_revision DESC LIMIT 1",
        (code,),
    ).fetchone()
    if row is None:
        raise DomainError(404, "No listening showcase has been published for this rehearsal")
    return row
