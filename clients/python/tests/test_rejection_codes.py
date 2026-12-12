"""Client-side properties of the generated rejection-code enum.

The staleness gate lives on the server, where the register can be
imported. These are the properties a *consumer* depends on and that the
server-side gate cannot see, because the client package is what has to
keep working when it is pinned against a newer server.
"""

from __future__ import annotations

import pytest

from tckdb_client import (
    CONFLICT_REJECTION_CODES,
    REJECTION_STATUSES,
    RejectionCode,
    VALIDATION_REJECTION_CODES,
    rejection_code,
)


def test_a_member_is_the_wire_string() -> None:
    """A caller may compare against the raw ``code`` field without converting."""
    assert RejectionCode.REACTION_MASS_BALANCE_FAILED == "reaction_mass_balance_failed"
    assert str(RejectionCode.REACTION_MASS_BALANCE_FAILED.value) == (
        "reaction_mass_balance_failed"
    )


def test_member_names_are_the_upper_cased_codes() -> None:
    """The naming rule is the whole ergonomic claim, so it is checked.

    ``RejectionCode.REACTION_MASS_BALANCE_FAILED`` has to be guessable
    from the string a server sent, or a consumer goes back to pasting
    literals -- which is the failure this file exists to remove.
    """
    for member in RejectionCode:
        assert member.name == member.value.upper()


def test_an_unknown_code_is_none_rather_than_an_exception() -> None:
    """A newer server must not break an older client.

    This is the property that makes the enum safe to use in a ``match``
    at all. Servers are routinely ahead of the clients pinned against
    them, so a code added after this file was generated has to degrade to
    "a refusal I have no branch for" -- not to a ``ValueError`` raised
    inside the caller's own error handler.
    """
    assert rejection_code("some_code_added_next_year") is None
    with pytest.raises(ValueError):
        RejectionCode("some_code_added_next_year")


@pytest.mark.parametrize("value", [None, 42, b"reaction_mass_balance_failed", {}])
def test_a_non_string_code_is_none(value: object) -> None:
    """``exc.code`` is ``str | None``; a missing code is not a crash."""
    assert rejection_code(value) is None


def test_a_known_code_round_trips() -> None:
    assert rejection_code("reaction_mass_balance_failed") is (
        RejectionCode.REACTION_MASS_BALANCE_FAILED
    )


def test_every_member_says_what_status_it_arrives_at() -> None:
    """No member without an indication of what it means for retrying.

    The enum carries more than 422 and 409 members: the
    404 that names a missing record, the 426 that asks the client to
    upgrade, and the 429 that asks it to wait are exactly the
    codes whose retry advice a caller most needs. The property being
    protected is not "in one of two sets" -- it is "not told about a
    code with nothing to do about it" -- so it is asserted against the
    status map, which covers every member.

    The two named sets are then held to being *exactly* their statuses, so
    neither can quietly gain or lose a member.
    """
    orphans = sorted(
        member.value for member in RejectionCode if member not in REJECTION_STATUSES
    )
    assert not orphans, orphans

    assert VALIDATION_REJECTION_CODES == {
        member for member, statuses in REJECTION_STATUSES.items() if 422 in statuses
    }
    assert CONFLICT_REJECTION_CODES == {
        member for member, statuses in REJECTION_STATUSES.items() if 409 in statuses
    }
    assert all(statuses for statuses in REJECTION_STATUSES.values()), (
        "a member mapped to no status at all is the orphan this test exists "
        "to refuse, wearing an empty frozenset"
    )


def test_a_claim_enforced_twice_still_reports_from_both_sites() -> None:
    """The two sets must overlap, and the overlap must be dual enforcement.

    Not a partition: the atom map's element conservation and bijectivity
    are stated once at the wire boundary and again as a check constraint,
    so the same code arrives as a 422 or a 409 depending on the write
    path. Losing the overlap silently would mean a dual-enforcement claim
    had stopped reporting one code from both sites -- which happened while
    the code catalogue was being written, and this assertion is what would
    have caught it.
    """
    both = VALIDATION_REJECTION_CODES & CONFLICT_REJECTION_CODES
    assert both, (
        "No code is enforced at both the wire boundary and in the schema. That "
        "may be legitimate, but it used to be true of the atom-map checks and "
        "losing it silently would mean a dual-enforcement claim stopped "
        "reporting one code from both sites."
    )
    for member in both:
        assert REJECTION_STATUSES[member] >= {409, 422}


def test_the_enum_is_not_empty_and_covers_the_conservation_laws() -> None:
    """Guard the guard, and pin the entries a client is most likely to branch on."""
    assert len(RejectionCode) >= 10
    assert RejectionCode.REACTION_MASS_BALANCE_FAILED in VALIDATION_REJECTION_CODES
    assert RejectionCode.REACTION_CHARGE_NOT_CONSERVED in VALIDATION_REJECTION_CODES
    assert RejectionCode.ATOM_MAP_ELEMENT_NOT_CONSERVED in CONFLICT_REJECTION_CODES


def test_registration_says_which_field_was_taken() -> None:
    """Two codes, not one, and each carrying its own retry advice.

    The single obvious code for this refusal is ``UNIQUE_CONFLICT``, and
    the server can still send it -- both of these arrive as the same
    SQLSTATE, so anything classifying by SQLSTATE alone cannot do better.
    That is precisely why the pair has to be checked as a *pair*: a
    client branching on one of them is highlighting a field on a sign-up
    form, and collapsing them back into one code, or letting one drift to
    422, turns a correct highlight into the wrong one rather than into an
    error anybody sees.

    409 is the retry advice that matters here. 422 would tell a caller
    "the payload was malformed, correct it and resend"; the payload was
    fine and the name is simply spoken for, so the only useful retry is
    with a *different* username or address.
    """
    assert RejectionCode.USERNAME_TAKEN != RejectionCode.EMAIL_TAKEN
    for member in (RejectionCode.USERNAME_TAKEN, RejectionCode.EMAIL_TAKEN):
        assert member in CONFLICT_REJECTION_CODES
        assert member not in VALIDATION_REJECTION_CODES
        assert REJECTION_STATUSES[member] == frozenset({409})
        # A caller comparing against the raw ``code`` field must match.
        assert rejection_code(member.value) is member


def test_required_sources_not_approved_is_a_known_conflict_code() -> None:
    """The approval gate's refusal is catalogued with its status, and raised as a conflict."""
    import httpx
    from conftest import make_client
    from tckdb_client.errors import TCKDBConflictError

    code = "required_sources_not_approved"
    assert rejection_code(code) is RejectionCode.REQUIRED_SOURCES_NOT_APPROVED
    assert REJECTION_STATUSES[RejectionCode.REQUIRED_SOURCES_NOT_APPROVED] == {409}
    assert RejectionCode.REQUIRED_SOURCES_NOT_APPROVED in CONFLICT_REJECTION_CODES

    client, _ = make_client(lambda request: httpx.Response(409, json={"code": code, "detail": code}))
    with pytest.raises(TCKDBConflictError) as raised:
        client.approval_plan(7)
    assert raised.value.code == code
