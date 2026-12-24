"""Private Self interval snapshot codec, independent of the S04 publication schema."""

from dataclasses import asdict, dataclass
from typing import Any

from app.modules.astrotype_v2.interval_adaptive import METHOD
from app.modules.astrotype_v2.interval_proof import Proof
from app.modules.astrotype_v2.time_domain import BirthDomain


@dataclass(frozen=True, slots=True)
class ProofContext:
    domain: BirthDomain
    zone_version: str
    engine: str
    rule: str
    source: str
    method: str = METHOD

    def identity(self) -> dict[str, object]:
        if not all((self.zone_version, self.engine, self.rule, self.source, self.method)):
            raise ValueError("Missing proof identity")
        return {
            "zone": self.domain.zone,
            "accuracy": self.domain.accuracy,
            "utc": [[a.isoformat(), b.isoformat()] for a, b in self.domain.spans],
            "zone_version": self.zone_version,
            "engine": self.engine,
            "rule": self.rule,
            "method": self.method,
            "source": self.source,
        }


def pack(context: ProofContext, proofs: dict[str, Proof]) -> dict[str, Any]:
    return {"context": context.identity(), "proofs": {k: asdict(v) for k, v in proofs.items()}}


def restore(context: ProofContext, payload: dict[str, Any]) -> dict[str, Proof] | None:
    if payload.get("context") != context.identity() or not isinstance(payload.get("proofs"), dict):
        return None
    result = {}
    for key, item in payload["proofs"].items():
        if not isinstance(item, dict) or set(item) != {"status", "value", "covered", "reason"}:
            return None
        proof = Proof(**item)
        if type(proof.covered) is not int or not 0 <= proof.covered <= context.domain.size:
            return None
        if proof.status == "stable":
            if proof.value is None or proof.covered != context.domain.size or proof.reason != "complete":
                return None
        elif proof.status not in ("variable", "unverified") or proof.value is not None:
            return None
        result[key] = proof
    return result
