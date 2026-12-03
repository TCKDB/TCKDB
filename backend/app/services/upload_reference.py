"""Refusing an upload that cites a row the database does not have.

The condition
-------------
A deposit names an already-stored record by its **public ref** — the
statmech an interpretation was built from, the transition-state entry a
rate is anchored to, the calculation a tunneling correction was read out
of — and nothing in the database answers to that ref. The thing the
depositor pointed at is not there.

Why 404 and not 422
-------------------
The three statuses say different things to a program, and a client
retries differently for each. 422 means "your message is malformed: fix
it and resend". 409 means "your message is fine, the world is not how you
assumed". 404 means "the thing you named does not exist". A ref naming no
row is the third, and answering 422 invited a client to resend a payload
that could only ever fail again — or, worse, to treat the ref as a typo
when the real repair is to deposit the record first.

This is also what the *other* upload roots already do. ``/uploads/thermo``
answers 404 when ``existing_statmech_id`` or a source link's
``existing_calculation_id`` names no row, and ``/uploads/statmech`` does
the same; ``/uploads/kinetics`` answered 422 for the identical condition
expressed as a public ref instead of a row id. The status was a property
of *how the caller spelled the name*, which is not a distinction a
depositor can act on.

Not the same thing as a local key
----------------------------------
:mod:`app.services.local_key_resolution` refuses a ``*_key`` that names
nothing **declared in the same payload**. That stays 422 and must: the
payload is self-contained, the declared names are printed back, and a
corrected body is accepted. Here the namespace is the whole database and
no corrected body can conjure the row.

Why one code per kind of row, and not one code for all of them
---------------------------------------------------------------
``calculation_key_undeclared`` is deliberately *one* code across a dozen
fields, because they resolve against one namespace and are repaired one
way. These are the opposite case, and it is the test
:mod:`app.api.code_catalogue` already applies: a missing statmech, a
missing transition-state entry and a missing calculation are repaired by
depositing three different things through three different endpoints. Two
fields needing two different right answers is what earns two codes.
``context['field']`` still says which ref asked, because a payload can
cite several of the same kind.

Two ways of naming a row, one code per kind
-------------------------------------------
``/uploads/kinetics`` names an already-stored record by **public ref**.
``/uploads/thermo`` and ``/uploads/statmech`` name one by **row id**, in
an ``existing_*_id`` field — programmatic chaining, a client quoting back
an id this API issued it (see the schema rules' one sanctioned
exception). Both spellings arrive here.

They share a code per kind of row, and that is the point rather than an
economy. The *status* must not depend on how the
caller spelled the name — "which spelling did you use" is not a distinction
a depositor can act on. Splitting the *code* on the same axis would
reintroduce that dependence one field down: a missing statmech is repaired by depositing a statmech,
whether the payload asked for it by ``statmech_ref`` or by
``existing_statmech_id``. ``context['field']`` says which field asked,
which is the part a client actually branches on.

What the two spellings do **not** share is disclosure. A public ref is
echoed back, because the caller wrote it and quoting it is what makes the
refusal diagnosable. A row id is **not**: :func:`app.api.errors.not_found`
refuses it, on the grounds that a row
id is an implementation detail of one database instance which no public
surface is keyed on, and a client that learns to read one builds against
something TCKDB never promised to keep stable. Whoever needs it is the
operator reading the log, so ``row_id=`` logs it and returns a body that
does not contain it. That is why one function takes both parameters and
insists on exactly one: the choice of spelling *is* the choice of
disclosure rule, and separating them into two helpers would let a caller
pick the wrong pair.
"""

from __future__ import annotations

import logging

from app.api.errors import NotFoundError

logger = logging.getLogger(__name__)

#: An interpretation assignment's ``statmech_ref`` names no statmech row.
W_UNKNOWN_STATMECH_REF = "unknown_statmech_ref"

#: A ``transition_state_entry_ref`` names no transition-state entry. One
#: code for three raise sites — the TS-anchored reaction lookup, the
#: interpretation assignment and the tunneling block — because they are
#: one condition about one namespace and ``context['field']`` separates
#: them. Only the first is reachable through a route: the schema confines
#: an interpretation's ref to ``role='transition_state'``, and every such
#: ref plus the tunneling one is collected and resolved by the anchor
#: lookup before either of the other two runs. The other two stay as
#: tripwires against a future reordering, which is cheap; what is not
#: cheap is a depositor discovering the difference.
W_UNKNOWN_TRANSITION_STATE_ENTRY_REF = "unknown_transition_state_entry_ref"

#: A ``source_calculation_ref`` names no calculation row.
W_UNKNOWN_CALCULATION_REF = "unknown_calculation_ref"

#: An artifact locator — ``(calculation_ref, sha256)`` — names no stored
#: artifact. Its own code rather than :data:`W_UNKNOWN_CALCULATION_REF`
#: because the pair can fail for two reasons a depositor repairs
#: differently: the calculation is missing, or the calculation is there
#: and holds no file with that digest. ``context`` carries both halves so
#: the caller can tell which.
W_UNKNOWN_CALCULATION_ARTIFACT_REF = "unknown_calculation_artifact_ref"

#: A ``network_kinetics_ref`` names no network_kinetics row.
W_UNKNOWN_NETWORK_KINETICS_REF = "unknown_network_kinetics_ref"

#: A ``determination_ref`` names no kinetics determination.
W_UNKNOWN_KINETICS_DETERMINATION_REF = "unknown_kinetics_determination_ref"

#: A determination's network-channel locator -- ``(network ref, channel key)`` -- names no
#: stored channel. One code for a pair, as for an artifact locator: the pair can fail because
#: the network is missing or because it holds no channel with that key, and ``context`` carries
#: both halves so the caller can tell which.
W_UNKNOWN_NETWORK_CHANNEL = "unknown_network_channel"

#: A validation entry's ``reference_solve_ref`` names no network solve the caller may see. One code, one response,
#: for a ref that names nothing and for one that names a solve the read profile hides: the refusal must not tell a
#: caller whether a solve it cannot see exists.
W_UNKNOWN_NETWORK_SOLVE_REF = "unknown_network_solve_ref"

#: A solve's ``transport_sources[].transport_ref`` names no transport record.
W_UNKNOWN_TRANSPORT_REF = "unknown_transport_ref"

#: A solve's ``channel_treatments[].high_pressure_kinetics_ref`` names no kinetics record.
W_UNKNOWN_KINETICS_REF = "unknown_kinetics_ref"

#: A ``conformer_selection.conformer_group_ref`` names no conformer group.
#: Its own code rather than
#: :data:`app.services.conformer_selection_locator.W_UNKNOWN_CONFORMER_SELECTION`,
#: by the same argument that split that code from the ambiguity one: the
#: two repairs are opposite. A ref naming nothing is repaired by
#: correcting the string the caller wrote; a real group holding no such
#: selection is repaired by depositing the selection. A group that exists
#: but belongs to another species entry is neither, and is not a 404 at
#: all -- the row is there, the request contradicts itself, and that is a
#: 422 from ``assert_owned_by``.
W_UNKNOWN_CONFORMER_GROUP_REF = "unknown_conformer_group_ref"


def unknown_reference(
    *,
    code: str,
    field: str,
    kind: str,
    ref: str | None = None,
    row_id: int | None = None,
    remedy: str,
    **extra: object,
) -> NotFoundError:
    """Build the 404 for a payload reference that resolves to nothing.

    Exactly one of ``ref`` and ``row_id`` must be given: they are the two
    ways a payload can name an already-stored row, and they carry
    different disclosure rules (see the module docstring).

    :param code: One of the ``W_UNKNOWN_*`` constants above.
    :param field: The payload path the depositor must look at, e.g.
        ``"interpretation_assignments[1].statmech_ref"``. Goes into
        ``context['field']`` as well as the sentence, because a payload
        can cite several refs of the same kind and "statmech not found"
        does not say which one.
    :param kind: The record kind, in the API's own vocabulary.
    :param ref: A **public ref** the caller supplied. Echoed into the
        message and into ``context['ref']`` — the caller wrote it, so
        quoting it is what makes the refusal diagnosable.
    :param row_id: A **database row id** the caller supplied in an
        ``existing_*_id`` field. Logged and never returned, because a row
        id is not a public surface. ``field``
        already says which citation failed, which is the half a client
        can act on.
    :param remedy: What to do about it, in one sentence.
    :param extra: Further structured context. Never a database primary
        key; a public ref or a digest is fine.
    :raises TypeError: If neither or both of ``ref`` and ``row_id`` are
        given. A programming error rather than a refusal, so it is not a
        coded 4xx: silently guessing which disclosure rule was meant is
        how a row id ends up on the wire.
    """
    if (ref is None) == (row_id is None):
        raise TypeError(
            "unknown_reference() takes exactly one of ref= (a public ref, "
            "echoed) or row_id= (a database id, logged only)."
        )
    if row_id is not None:
        # The operator's copy. Deliberately the only place the id appears:
        # the returned body must be safe to hand a client verbatim.
        logger.info(
            "404 upload reference not found: code=%s field=%s kind=%s row_id=%s",
            code,
            field,
            kind,
            row_id,
        )
        named = f"{field} does not name a {kind} in this database."
    else:
        named = f"{field} {ref!r} does not name a {kind} in this database."
    context: dict[str, object] = {"field": field, "kind": kind}
    if ref is not None:
        context["ref"] = ref
    context.update(extra)
    # No ``"code: "`` prefix on the message: the exception carries the code
    # as an attribute and the handler passes it through unparsed, which is
    # the surface every new refusal should use. Writing it in the prose as
    # well would put a second copy where a reword can silently drop it.
    return NotFoundError(f"{named} {remedy}", code=code, context=context)


__all__ = [
    "W_UNKNOWN_CALCULATION_ARTIFACT_REF",
    "W_UNKNOWN_CALCULATION_REF",
    "W_UNKNOWN_CONFORMER_GROUP_REF",
    "W_UNKNOWN_KINETICS_DETERMINATION_REF",
    "W_UNKNOWN_KINETICS_REF",
    "W_UNKNOWN_NETWORK_CHANNEL",
    "W_UNKNOWN_NETWORK_KINETICS_REF",
    "W_UNKNOWN_NETWORK_SOLVE_REF",
    "W_UNKNOWN_STATMECH_REF",
    "W_UNKNOWN_TRANSITION_STATE_ENTRY_REF",
    "W_UNKNOWN_TRANSPORT_REF",
    "unknown_reference",
]
