"""In-memory stand-in for a psycopg dict-row connection used by the showcase tests.

It recognises only the exact statement shapes issued by ``domain.showcases`` and
``domain.rehearsals.rehearsal``; anything unexpected raises so tests cannot drift
silently away from the real SQL.
"""
from datetime import datetime, timezone

from psycopg.types.json import Jsonb


def unwrap(value):
    return value.obj if isinstance(value, Jsonb) else value


class FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


class FakeConn:
    def __init__(self):
        self.rehearsals = {"RH-DEMO": {"code": "RH-DEMO"}}
        self.ballots = {}
        self.consents = {}
        self.showcases = []
        self.users = {"operator": {"username": "operator"}}
        self._showcase_id = 0

    def execute(self, sql, params=None):
        params = params or ()
        text = " ".join(sql.split())
        if text.startswith("SELECT * FROM rehearsals"):
            return FakeResult([dict(self.rehearsals[params[0]])])
        if "max(showcase_revision)" in text:
            revisions = [row["showcase_revision"] for row in self.showcases
                         if row["rehearsal_code"] == params[0]]
            return FakeResult([{"revision": max(revisions) if revisions else None}])
        if text.startswith("SELECT evaluator_code, consent, decision_seq FROM ballot_consents"):
            rows = [dict(row) for row in self.consents.values() if row["rehearsal_code"] == params[0]]
            return FakeResult(sorted(rows, key=lambda row: row["evaluator_code"]))
        if "JOIN ballot_consents" in text:
            rows = []
            for ballot in self.ballots.values():
                consent = self.consents.get((ballot["rehearsal_code"], ballot["evaluator_code"]))
                if ballot["rehearsal_code"] == params[0] and consent and consent["consent"]:
                    rows.append({"evaluator_code": ballot["evaluator_code"], "ranking": list(ballot["ranking"])})
            return FakeResult(sorted(rows, key=lambda row: row["evaluator_code"]))
        if text.startswith("SELECT evaluator_code, ranking FROM rehearsal_ballots"):
            rows = [{"evaluator_code": key[1], "ranking": list(value["ranking"])}
                    for key, value in self.ballots.items() if value["rehearsal_code"] == params[0]]
            return FakeResult(sorted(rows, key=lambda row: row["evaluator_code"]))
        if text.startswith("SELECT * FROM ballot_showcases"):
            rows = [dict(row) for row in self.showcases if row["rehearsal_code"] == params[0]]
            return FakeResult(sorted(rows, key=lambda row: -row["showcase_revision"])[:1])
        if text.startswith("SELECT decision_seq, consent FROM ballot_consents"):
            row = self.consents.get((params[0], params[1]))
            return FakeResult([dict(row)] if row else [])
        if text.startswith("INSERT INTO ballot_consents"):
            rehearsal_code, evaluator_code, consent, decision_seq, recorded_by = params
            self.consents[(rehearsal_code, evaluator_code)] = {
                "rehearsal_code": rehearsal_code, "evaluator_code": evaluator_code, "consent": consent,
                "decision_seq": decision_seq, "recorded_by": recorded_by,
                "received_at": datetime.now(timezone.utc),
            }
            return FakeResult([dict(self.consents[(rehearsal_code, evaluator_code)])])
        if text.startswith("INSERT INTO ballot_showcases"):
            rehearsal_code, revision, decided_by, decision_seq, consent, snapshot = params
            self._showcase_id += 1
            row = {
                "id": self._showcase_id, "rehearsal_code": rehearsal_code,
                "showcase_revision": revision, "decided_by": decided_by,
                "decision_seq": decision_seq, "consent": consent,
                "created_at": datetime.now(timezone.utc), "snapshot": unwrap(snapshot),
            }
            self.showcases.append(row)
            return FakeResult([dict(row)])
        raise AssertionError(f"unexpected SQL: {text}")
