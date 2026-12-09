"""The product list routes the reference list covers, and the URLs that reach them in the reference world."""

from __future__ import annotations

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from tests.services.scientific_read._factories import set_review

BASE = "/api/v1/scientific"
ECHO = {"include_with": "include_reference=true", "counted": "records"}

#: (route label, kind of the record the route lists, url template). ``{entry}`` / ``{reaction_entry}`` / ``{network}``.
LIST_ROUTES = [
    ("entry thermo", "thm", f"{BASE}/species-entries/{{entry}}/thermo"),
    ("entry statmech", "sm", f"{BASE}/species-entries/{{entry}}/statmech"),
    ("entry transport", "trn", f"{BASE}/species-entries/{{entry}}/transport"),
    ("reaction kinetics", "kin", f"{BASE}/reaction-entries/{{reaction_entry}}/kinetics"),
    ("thermo search", "thm", f"{BASE}/thermo/search?species_entry_ref={{entry}}"),
    ("statmech search", "sm", f"{BASE}/statmech/search?species_entry_ref={{entry}}"),
    ("transport search", "trn", f"{BASE}/transport/search?species_entry_ref={{entry}}"),
    ("kinetics search", "kin", f"{BASE}/kinetics/search?reaction_entry_ref={{reaction_entry}}"),
    ("network solve search", "nsolve", f"{BASE}/network-solves/search?network_ref={{network}}"),
    ("network kinetics search", "nkin", f"{BASE}/network-kinetics/search?network_ref={{network}}"),
]

#: The same routes by POST: (label, kind, path, body key, world key of the entity the body names).
POST_ROUTES = [
    ("thermo search", "thm", "thermo/search", "species_entry_ref", "species_entry"),
    ("statmech search", "sm", "statmech/search", "species_entry_ref", "species_entry"),
    ("transport search", "trn", "transport/search", "species_entry_ref", "species_entry"),
    ("kinetics search", "kin", "kinetics/search", "reaction_entry_ref", "reaction_entry"),
    ("network solve search", "nsolve", "network-solves/search", "network_ref", "network"),
    ("network kinetics search", "nkin", "network-kinetics/search", "network_ref", "network"),
]

#: Routes that aggregate the product records rather than list them under one parent.
ANALYTICS_ROUTES = [(f"analytics {kind}", f"{BASE}/analytics/{kind}") for kind in ("thermo", "kinetics", "statmech")]


def url_for(template: str, world, extra: str = "") -> str:
    url = template.format(
        entry=world.extra["species_entry"].public_ref,
        reaction_entry=world.extra["reaction_entry"].public_ref,
        network=world.extra["network"].public_ref,
    )
    return url + (("&" if "?" in url else "?") + extra if extra else "")


def approve_scientific(session, world) -> None:
    types = {
        "thm": SubmissionRecordType.thermo,
        "kin": SubmissionRecordType.kinetics,
        "sm": SubmissionRecordType.statmech,
        "trn": SubmissionRecordType.transport,
        "nsolve": SubmissionRecordType.network_solve,
    }
    for kind, record_type in types.items():
        set_review(
            session,
            record_type=record_type,
            record_id=world.records[f"{kind}_s"].id,
            status=RecordReviewStatus.approved,
        )
