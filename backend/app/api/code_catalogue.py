"""Every code the API can put in the ``code`` field of an error body.

Why this exists, and why it is not the scientific check register
----------------------------------------------------------------
:mod:`app.scientific_checks` enumerates the positions TCKDB takes about
chemistry. Its inclusion test is "could this check be wrong in an
interesting way?", and membership *is* the claim that a check encodes a
scientific decision — so an entry that fails the test dilutes every other
entry. That register is also the project's validation claim.

The register and the set of codes the API can return are different sets. A
role/type mismatch, an ownership refusal and ``missing_filter`` are real
codes a client must be able to branch on, and none of them can be wrong
in an interesting way — so the register correctly refuses them. A client's
``RejectionCode`` enum generated from the register alone could not import
them, and the register cannot be asked to choose between diluting a
scientific claim and leaving real codes unbranchable.

This module is the second set. It enumerates codes; it says nothing about
chemistry. The register is an *annotated subset* of it, and
``backend/tests/api/test_api_code_catalogue.py`` checks the containment:
every code the register declares must exist here, and this list must stay
several times the size of that one, so "the catalogue" and "the register"
cannot quietly converge into a single list again.

There is deliberately no ``scientific`` flag on :class:`ApiCode`. Folding
the two lists into one with a boolean is the design this replaces: it
would make the scientific claim a one-word edit, which is exactly what
the register's inclusion test exists to prevent. Membership *here* is
cheap because it claims nothing; membership *there* stays expensive
because it claims a position a referee could argue with.

What is not in scope
--------------------
The ``code`` field of an *error* body, and nothing else. TCKDB puts codes
in successful responses too — ``UploadWarning``, the contribution-bundle
dry run's messages, the reproducibility rubric's warnings — and those are
a different contract with a different meaning: the deposit was accepted.
Listing them here, under a module a client reads to find out what refused
its request, would be the same category error as putting them in an enum
named ``RejectionCode``.

What an entry deliberately does not carry
-----------------------------------------
No prose describing what the code means. The refusal already has a
sentence — the one the depositor receives — and copying it here would
create a second copy to keep in step, which is drift with extra steps.
:attr:`ApiCode.origin` names the module that defines the literal, and the
drift guard checks the literal is still in it, so a reader is one grep
from the real message and a rename fails CI. Where a *fact* needs
recording that the site cannot state itself, :attr:`ApiCode.note` records
it — and those notes are few on purpose.

Nor any line numbers or rendered paths in the generated client file. See
``backend/scripts/generate_client_rejection_codes.py`` for why a gate that
fires on cosmetic movement is worse than no gate.

Which codes owe a client structured facts
-----------------------------------------
Every entry also carries a :class:`Shape`: whether the code names a
*thing* or a *relationship between things*, and therefore whether the
envelope's ``context`` owes a client anything. The rule and its reasoning
live on that class. What belongs here is the part a reader of *this list*
needs -- the borderline calls -- because a classification whose hard cases
are undocumented is one the next person re-litigates from scratch.

The cap family is among the relationships -- see the first borderline group
below. (The ten statmech_*/thermo_*
levels-of-theory codes added for the R1-R6 rule set in
``app/services/calculation_levels.py`` are all relationships too --
each names two calculations, two levels of theory, or a role and a
count that its own code does not already state.)

The groups where the call was genuinely arguable, and the argument:

* **Caps are relationships.** ``limit_too_large``,
  ``offset_too_large``, ``geometry_too_large``, ``smiles_too_long``,
  ``export_all_cap_exceeded``, ``ml_export_all_cap_exceeded``,
  ``query_too_expensive`` and
  ``composed_search_candidate_limit_exceeded`` are relationships even
  though the rule's discriminator is *conflict, mismatch, ambiguity* and a
  cap breach is none of those.

  The argument: **a limit refusal that does not state the limit
  is un-actionable.** A client that wants to retry must guess, or a human
  must go and read documentation -- and every one of these caps is a
  *setting* or a module constant, so on a deployment that lowers
  ``public_max_limit`` there is no document that has the right number in
  it. That is the same defect diagnosed in "Tell 'no such selection' from
  'which selection?'": advice that cannot be followed teaches people to
  stop reading advice.

  Publishing a cap is not a security concern. It is discoverable in about
  three requests by halving the value; the control is the cap being
  *enforced*, not the cap being secret; and it describes TCKDB's own
  configuration rather than anybody's data.

  What may **not** be published is the other number, and the rule for
  that is on :class:`Shape` -- see "The disclosure line". Four of the
  eight publish a threshold and deliberately publish nothing else.
* **A code that names both its fields is a thing.**
  ``parameter_value_requires_key``,
  ``canonical_parameter_value_requires_key`` and
  ``unsupported_ranking_for_calculation_type`` are each about two fields
  and each *names* both, so a ``context`` would be the code spelled a
  second way.
* **"Taken" is a thing.** ``email_taken``, ``username_taken`` and
  ``release_tag_taken`` imply a second claimant, but only one party is
  identifiable and the code says which field it is -- which is why the
  first two are separate codes. The other claimant is another
  principal's row and is not ours to disclose.
* **``artifact_integrity_failed`` is a thing**, although it is a digest
  comparison. Its name states a property of one artifact, and the two
  digests are custody evidence for an operator -- recorded in
  ``artifact_integrity_event``, not handed to a caller who can act on
  neither. Its response body is pinned empty for exactly that reason.
* **``invalid_structure_query`` is a thing** because only one of its two
  conditions has a second thing (``mode`` not accepting a query kind); the
  other is an unparseable SMILES. A code that owes facts on one path and
  not the other should be split, which is a bigger decision than a
  classification.
* **``supersedes_same_record`` is a relationship** although it fires
  because two things are the *same* rather than different. The test the
  rule applies is whether the code asserts something about two things and
  names neither, and it does.
* **``tckdb_client_version_unsupported`` is a relationship that is
  deliberately not populated.** Its two facts are already
  machine-readable, in a ``detail`` that is a dict rather than a sentence
  -- see :attr:`Surface.detail_object`. That is why
  :attr:`ApiCode.owes_context` is a property and not a bare comparison
  against :attr:`Shape.relationship`.

Why completeness is checked, not claimed
----------------------------------------
A catalogue that asserts it is complete and is not would be exactly the
kind of check-that-cannot-fail this repository keeps finding. Codes reach
this file by four different routes, and no one of them is enough:

* **A static scan of raise sites** (:data:`Surface.coded_exception`,
  :data:`Surface.message_prefix`) finds every code written as a literal
  where the refusal is raised. It is the bulk of the catalogue and it is
  closed under inspection.
* **A scan cannot see a code minted from a variable.** Four mechanisms do
  exactly that: the :mod:`app.services.calculation_ownership` guards
  (:func:`~app.services.calculation_ownership.assert_owned_by` and its two
  typed wrappers)
  and ``scientific_read.handles.reconcile_id_ref`` both take their code as
  a *parameter*, ``tckdb_schemas.stationary_point`` raises with whichever
  code its blocking finding carries, and the integrity handler looks its
  code up by PostgreSQL constraint name. That is twenty-two codes the scan
  is blind to, and the ``*_handle_conflict`` family was
  found only by the
  observer below. Six of them have been brought back into
  static view: the scan reads a ``*_code=`` argument at
  any call, not only at a ``raise``, so the codes handed to
  ``reconcile_id_ref`` are seen where they are written. That matters
  because five of those six are emitted by no test — the observer's
  record across the three gates holds 101 distinct ``(status, code)``
  pairs and only ``level_of_theory_handle_conflict`` among them — and a
  runtime observer can only see what the suite provokes. For the rest the
  guard
  checks the *defining* module instead, which is where the literal
  actually lives. The nineteenth,
  ``freq_list_exceeds_geometry_degrees_of_freedom``, shows why that is the
  right key rather than a convenience: its literal lives in
  ``tckdb_schemas.frequency_completeness`` while the ``raise`` that
  carries it lives in ``stationary_point``, so no scan of raise sites
  could attribute it to the module a reader needs to open.
* **A handler, a middleware or a route writes the body itself** and names
  the code in a literal there — twenty-one of these, none of them at a
  ``raise``. They are found by reading the small number of places that
  build an error body, which is a closed set because the exception
  handlers are registered in one function.
* **A runtime observer** in ``backend/tests/conftest.py`` records the
  ``code`` of every error response the test suite produces and fails the
  test that emits one this catalogue does not list. That is what makes
  the completeness claim falsifiable rather than asserted, and it is the
  only one of the four that can catch a code assembled at request time.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

#: Codes of the form ``http_<status>``, produced by
#: :func:`app.api.errors._http_exception_handler` whenever an
#: ``HTTPException`` carries a plain-string detail with no ``"code: "``
#: prefix. Enumerating each status separately would be noise: the code
#: carries nothing the HTTP status line does not already say, which is
#: also why the family is not exported to a client.
STATUS_FALLBACK_PATTERN = re.compile(r"^http_\d{3}$")


class Surface(str, Enum):
    """How a code gets into the response body.

    This is a statement about mechanism, not about importance. It is what
    makes the catalogue's completeness checkable: each value implies a
    different way of finding the codes that use it, and a code whose
    surface is misdeclared fails its guard.
    """

    #: The raiser attached the code to the exception and the handler
    #: passes it through unparsed — a
    #: :class:`~tckdb_schemas.coded_error.CodedValidationError` at 422, or
    #: an :class:`app.api.errors.NotFoundError` carrying ``code=`` at 404.
    #: The only surface where nothing reads English.
    coded_exception = "coded_exception"

    #: The raiser wrote ``"code: message"`` and the envelope promoted the
    #: token in the code position. The read API's published convention —
    #: see :mod:`app.api.error_contract` for what "code position" means
    #: and why the rule had to be narrowed to it.
    message_prefix = "message_prefix"

    #: An ``HTTPException`` whose ``detail`` is a *dict* carrying its own
    #: ``code`` key, lifted by :func:`app.api.error_contract.detail_code`.
    detail_object = "detail_object"

    #: A route, middleware or exception handler writes the body itself and
    #: names the code in a Python literal.
    response_literal = "response_literal"

    #: HTTP 409, keyed on the PostgreSQL constraint name the driver
    #: reports. The code is looked up from the scientific check register's
    #: :class:`~app.scientific_checks.DatabaseConstraint` declarations, so
    #: these are the one surface where the register is the source.
    database_constraint = "database_constraint"

    #: HTTP 409 classified only by SQLSTATE, because no register entry
    #: names the constraint that fired. Says *which kind* of consistency
    #: rule refused the write, not which rule.
    sqlstate_category = "sqlstate_category"

    #: The handler had nothing more specific to say and used its
    #: ``fallback_code``. Catalogued because the API emits it, excluded
    #: from the client enum because branching on it tells a caller
    #: nothing the HTTP status did not.
    generic_fallback = "generic_fallback"

    #: Not a code. A ``f"{context}: "`` prefix whose ``context`` happens
    #: to be a snake_case identifier, so it occupies the code position and
    #: the envelope reports it as though it were a contract. Recorded
    #: rather than hidden, and never exported to a client — a fabricated
    #: code that looks real is worse than an honestly generic one.
    #:
    #: **No entry uses this today.** Rewording is the better fix, and the two
    #: messages that had this shape (``create_applied_group_additivity`` and
    #: ``keyset_predicate``) are reworded: they say what went wrong
    #: instead of naming the function it went wrong in, and a message
    #: with no token in the code position is not an accidental prefix at
    #: all. Cataloguing one is the second-best fix: it stops
    #: the token being *promoted* while leaving a depositor to
    #: read a function name. The value stays because the classification
    #: is what makes recording the next one cheaper than hiding it.
    accidental_prefix = "accidental_prefix"


class Reach(str, Enum):
    """Whether a *request* can produce this code.

    :class:`Surface` says how a code gets into a body. This says whether
    anything a caller can send makes it get there at all, and the two are
    independent. Keeping them apart is what lets the catalogue stay
    complete while the client enum stays honest: this module enumerates
    what exists, and ``RejectionCode`` answers "what might I get back".

    Three-way, not two: catalogued and client-facing (a caller can
    provoke it); catalogued and not client-facing (a real guard no
    request can trip); not catalogued at all (not a code). The middle
    case had no spelling before, so a guard could only be recorded by
    telling clients they might receive it, or by deleting the entry and
    leaving the next reader to rediscover the literal.

    This governs the client enum and nothing else. It is deliberately
    *not* consulted by :data:`app.api.error_contract.MESSAGE_PREFIX_CODES`
    — promotion is a question about whether a message declared a code,
    and gating that on reachability would degrade a refusal the day
    somebody made it reachable and forgot to reclassify.
    """

    #: A caller can provoke it with a request. The default, because the
    #: overwhelming majority of codes are refusals of something a
    #: depositor did.
    request = "request"

    #: No request can produce it: the branch compares against a value the
    #: request path established itself, or names a state nothing sets.
    #: Catalogued, because the literal exists and a reader who greps it
    #: deserves an answer; never exported, because an enum member a
    #: client can import and branch on but never receive is a lie in the
    #: contract.
    #:
    #: Not a defect to clean up. Several of these guard an ownership rule
    #: that no current write path can break because the calculation was
    #: scoped to the target three lines above the check — and in a
    #: database where a mis-attached calculation is a scientific error
    #: rather than a crash, a cheap tripwire against a bug five lines up
    #: is worth keeping. What is not worth keeping is telling a client it
    #: might receive one.
    #:
    #: Every entry carrying this value must state *why* in its
    #: :attr:`ApiCode.note`, and the reason has to be a property of the
    #: code rather than of the test suite. "No test provokes it" is not
    #: one: three quarters of the codes no test reaches are ordinary
    #: refusals nobody has got round to, and classifying those as guards
    #: would hide them from clients for the wrong reason entirely.
    guard = "guard"


class Replay(str, Enum):
    """Whether sending the identical request again could ever succeed.

    Why this is **declared and not derived**, unlike every other
    classification in this module
    -----------------------------------------------------------------
    :attr:`ApiCode.is_client_facing` is a property because
    :attr:`~ApiCode.status`, :attr:`~ApiCode.surface` and
    :attr:`~ApiCode.reach` already determine it. This is not derivable
    from anything an entry holds, and the pair that forced the field
    proves it: ``artifact_storage_unavailable`` and
    ``artifact_object_missing`` are both reported by one handler, from one
    exception type, about one subsystem, and they need opposite answers.
    The 503 is a store that did not answer, so waiting is exactly right.
    The 502 is a committed row pointing at bytes that are gone, so waiting
    is a loop that cannot terminate. No field distinguishes them because
    the distinction is a fact about the failure, not about the entry.

    So it is a declaration, and it carries a declaration's obligations:
    :attr:`Replay.never_succeeds` requires a :attr:`ApiCode.note` saying
    what makes the condition deterministic, for the reason
    :attr:`Reach.guard` requires one. An unexplained claim is the kind
    that rots, and this claim tells a client to stop trying.

    Why it is not the client's ``RejectionCode`` enum
    ------------------------------------------------
    Because these are 5xx codes and that enum means "a refusal of
    something the caller did". Widening
    :attr:`ApiCode.is_client_facing` to admit them would move seven
    entries into an enum named for rejections, three of which
    (``database_unavailable``, ``query_timeout``,
    ``schema_not_initialized``) refuse nothing at all. The retry question
    and the branch-on-it question are genuinely different questions, and
    the honest answer is a second export rather than one wider set — see
    ``clients/python/src/tckdb_client/rejection_codes.py``.
    """

    #: Replaying might work. The default, and the only safe default: a
    #: client that stops retrying a genuinely transient failure because
    #: nobody classified it is a worse outcome than the wasted attempts
    #: this field exists to prevent.
    may_succeed = "may_succeed"

    #: The condition is deterministic. The identical request will meet the
    #: identical answer however long the caller waits, so a retry
    #: schedule is a loop with no exit. Emitted to clients as
    #: ``NON_RETRYABLE_CODES`` and consulted by
    #: :meth:`tckdb_client.retry.RetryPolicy.code_is_retryable`.
    #:
    #: Only worth declaring where the status would otherwise *invite* a
    #: retry. Marking a 422 is true and inert — no client retries a 422 —
    #: and an inert declaration is a comment with a type, so the guard in
    #: ``backend/tests/api/test_api_code_catalogue.py`` refuses one.
    never_succeeds = "never_succeeds"


class Shape(str, Enum):
    """Whether the code names a *thing* or a *relationship between things*.

    Why this classification and not "does it have ``context`` yet"
    -------------------------------------------------------------
    The error contract tells clients to branch on :attr:`ApiCode.code` and
    read the envelope's structured ``context``, never the prose ``detail``
    — see :mod:`app.api.error_contract`. That advice is right, and for a
    large part of this catalogue ``context`` is an empty object, so the
    advice reduced to "read this empty dict" and the only place the reason
    lived was the prose a client was told not to parse.

    The obvious repair — populate ``context`` everywhere — is wrong. Most
    refusals have nothing to put there. The rule says
    which do:

        A code naming a **relationship** — conflict, mismatch, ambiguity —
        needs ``context``, because it asserts something about two or more
        things and names none of them. A code naming a **thing** —
        ``unknown_X``, ``missing_Y`` — does not, because the name is the
        whole message.

    ``unknown_release`` is complete as it stands: a client that reads the
    code knows exactly what happened and what to fix. ``state_conflict``
    is not: it says two things disagreed and names neither, so without
    ``context`` the only way to find out which is to read English.

    What this field is, and what it is not
    --------------------------------------
    It is a statement about the **code**, in the same way :class:`Surface`
    is a statement about mechanism: a fact that does not change when the
    implementation does. It is deliberately *not* a record of whether the
    obligation has been met — that is measured from the response body by
    the per-code wire tests, not declared here, because a declaration
    would go stale in the direction that hides work rather than the
    direction that fails.

    So a :attr:`relationship` entry with an empty ``context`` today is a
    known gap, not a lie: the classification is what makes the gap
    countable, and nothing in the test suite asserts that any such
    ``context`` *stays* empty. Pinning the empty object would make every
    future improvement cost a red test, which is why the suite carefully
    does not do it.

    Why the default is :attr:`thing`, and why that is safe
    -----------------------------------------------------
    Because most codes are things (measured: roughly four in seven, and
    it was five in eight before the cap family moved), so
    declaring the majority case would be noise of the kind
    :attr:`Reach.request` and :attr:`Replay.may_succeed` also avoid. The
    risk a default carries is the opposite of theirs, though: an
    unclassified *relationship* would read as a thing and quietly excuse
    itself from the obligation.

    That is closed by :data:`RELATIONSHIP_WORDS` and its guard in
    ``backend/tests/api/test_api_code_catalogue.py``. A code whose *name*
    contains a word that can only describe a relation between two things
    must declare :attr:`relationship`; the guard covers the spellings the
    codes here actually use, and it is the reason a new ``*_mismatch``
    cannot arrive classified as a thing by omission. The converse is not
    guarded and cannot be: plenty of relationships are spelled without
    one of those words — ``atom_map_not_a_bijection``,
    ``selection_already_stands``, ``multiple_structure_queries`` — so
    those are declared by hand and the declaration is the judgement.

    The disclosure line
    -------------------
    Deciding a code is a relationship settles that it owes ``context``.
    It does not settle *what goes in it*, and for the cap family the two
    questions come apart, because a cap refusal compares two numbers of
    different kinds. The rule:

        **Publish the THRESHOLD. Never publish the MEASURED VALUE that
        crossed it, where that value describes the corpus rather than the
        caller's own request.**

    A configured cap is a fact about TCKDB, and one a client must have to
    retry. A measured count is a fact about **how much data exists** —
    precisely the enumeration exposure that rules out sequential integer
    primary keys as public identifiers: they leak the total count of
    objects (and roughly the upload schedule) of every table. A refusal that reports an exact match
    count turns any filter into a free census endpoint, which is worse
    than a primary key: a key leaks the count once, a countable refusal
    leaks it per query, forever, and cheaply.

    Three categories, and only the third is withheld:

    * **The threshold** — ``limit_max``, ``offset_max``, ``max_atoms``,
      ``max_length``, ``cap``, ``max_traversable``. TCKDB's own
      configuration. Always published.
    * **The caller's own request echoed back** — the ``limit`` they sent,
      the ``offset`` they sent, the length of the SMILES they sent.
      Telling someone they asked for 5000 discloses nothing they did not
      already know. Published.
    * **A server-side measurement of the corpus** — how many records
      matched, how many rows exist, how many entries a table holds.
      Logged, never published, and absent from ``detail`` as well as
      ``context``: ``detail`` is published too, so omitting it from one
      and not the other would be decorative.

    The discriminator between the second and third categories is not
    "did the server compute it" — the server computes the second as well.
    It is **what the number is about**. A geometry's atom count is
    chemistry: a property of one molecule the caller named, and strictly
    less than the same endpoint returns for any request under the cap. A
    ``len(...)`` over rows TCKDB stores is holdings. The first is
    published; the second is not.

    Four codes sit on the withheld side and carry the threshold alone:
    ``export_all_cap_exceeded``, ``ml_export_all_cap_exceeded``,
    ``query_too_expensive`` and
    ``composed_search_candidate_limit_exceeded``. That the count is
    *absent* is asserted per code in
    ``backend/tests/api/test_api_query_caps.py``, because an omission is
    the one property no other test notices when it is lost.
    """

    #: The name is the whole message. A client that reads the code knows
    #: what happened; ``context`` would repeat it in a second spelling.
    #: The default.
    thing = "thing"

    #: The code asserts a disagreement, a collision or an ambiguity
    #: between two or more things and names none of them, so ``context``
    #: is the only place the *which* can live. What goes in it is the
    #: things themselves — a field path, a public ref, a declared local
    #: key, a count — and never an internal identifier: not a database
    #: primary key, and not a
    #: raw database constraint name either. Both are logged instead, for
    #: the same reason: they are ours, not the depositor's, they do not
    #: survive a restore or a rename, and no public surface is keyed on
    #: them. A constraint that deserves a public contract earns a code of
    #: its own through the scientific check register — see
    #: :func:`app.api.errors._integrity_error_handler`.
    relationship = "relationship"


#: Words that can only describe a relation between two or more things.
#: A code whose name contains one of these must declare
#: :attr:`Shape.relationship`; the guard over this constant lives in
#: ``backend/tests/api/test_api_code_catalogue.py``.
#:
#: Deliberately short, and deliberately not "every word that hints at a
#: comparison". ``too_large``, ``exceeds`` and ``requires`` were all
#: considered and left out: each compares a supplied value against a
#: server-side limit or a sibling field that the *code itself already
#: names*, so the name is the whole message and forcing them into
#: :attr:`Shape.relationship` would turn a judgement into an accident of
#: vocabulary. See the borderline notes in the module docstring.
RELATIONSHIP_WORDS: tuple[str, ...] = (
    "ambiguous",
    "conflict",
    "contradicts",
    "disagree",
    "mismatch",
    "not_conserved",
)


#: Statuses a client may reasonably replay, so the statuses where a
#: :attr:`Replay.never_succeeds` declaration changes an outcome rather
#: than merely being true. Mirrors
#: :data:`tckdb_client.retry.DEFAULT_RETRY_STATUS_CODES`, spelled again
#: here because ``backend/app`` must not import the client package —
#: the same one-way rule that keeps ``clients/python`` free of ``app``.
#: Widening the client's set can only make this conservative; narrowing
#: it is what the guard over this constant is watching for.
REPLAYABLE_STATUSES: frozenset[int] = frozenset({429, 502, 503, 504})


@dataclass(frozen=True)
class ApiCode:
    """One code the API can report, and how it gets there.

    :param code: The wire string, exactly as it appears in the body.
        Changing it changes a published contract.
    :param status: The HTTP status that carries it. A code enforced in
        two places can arrive at two statuses — the atom map's claims are
        stated at the wire boundary and again as a check constraint — and
        that gets two entries, because the retry advice differs and a
        client reads it off the status.
    :param surface: The mechanism — see :class:`Surface`.
    :param origin: Repo-relative module that *defines* the literal, with
        no line number (a line-number anchor turns a cosmetic edit into a
        red gate; see :attr:`app.scientific_checks.PythonCheck.location`
        for the incident). Where a code is minted from a variable this is
        the module holding the constant, not the module that raises.
    :param reach: Whether a request can produce it — see :class:`Reach`.
        Defaults to :attr:`Reach.request`, so the classification costs
        nothing to the entries where it is uninteresting and has to be
        written down where it is not.
    :param replay: Whether replaying the request could succeed — see
        :class:`Replay`. The one classification here that is declared
        rather than derived, because nothing an entry holds implies it.
        Defaults to :attr:`Replay.may_succeed`, which is the fail-safe
        direction.
    :param shape: Whether the code names a thing or a relationship
        between things, and therefore whether it owes a client a populated
        ``context`` — see :class:`Shape`. Declared, because no other field
        implies it; defaults to :attr:`Shape.thing` with
        :data:`RELATIONSHIP_WORDS` guarding the omission that would matter.
    :param note: A fact the site cannot state about itself. Deliberately
        rare — this is an enumeration, not a second copy of the refusal
        messages. Required on every :attr:`Reach.guard` entry, because
        "no request can produce this" is a claim and an unexplained claim
        is the kind that rots — and on every
        :attr:`Replay.never_succeeds` entry, for the same reason.
    """

    code: str
    status: int
    surface: Surface
    origin: str
    reach: Reach = Reach.request
    replay: Replay = Replay.may_succeed
    shape: Shape = Shape.thing
    note: str | None = None

    @property
    def owes_context(self) -> bool:
        """Whether a client is owed structured facts beside this code.

        True exactly for :attr:`Shape.relationship`. A separate property
        rather than a bare comparison so the obligation has a name the
        tests and the client-facing docs can both cite, and so that
        narrowing it later — should a relationship code turn out to state
        its things in a structured ``detail`` instead, as
        ``tckdb_client_version_unsupported`` does — is one edit here rather
        than a search for ``is Shape.relationship``.
        """
        return self.shape is Shape.relationship

    @property
    def is_client_facing(self) -> bool:
        """Whether a client should be able to import and branch on this.

        This answers *can a caller branch on it*, not *should a caller retry
        it*. Those are different questions, and answering both with one rule
        would leave a 5xx a client genuinely needs with nowhere to go: ``artifact_object_missing`` is
        correctly refused here — the caller did nothing wrong, so there is
        no branch for them to write — while being precisely the code a
        retry layer must recognise. The second question is answered by
        :attr:`replay` and exported separately; see
        :func:`never_retryable`.

        Derived, never declared. A 5xx is not a refusal of anything the
        caller did; a generic fallback repeats the status; an accidental
        prefix is not a contract at all; and a guard no request can trip
        is a code the caller will never see, so a branch written for it
        is a branch that never runs — the same silent non-event a
        hard-coded typo produces, which is what generating this enum
        exists to remove. Everything else is a refusal a caller can act
        on, and the point of this module is that acting on it must not
        require hard-coding a string.
        """
        return (
            400 <= self.status < 500
            and self.reach is Reach.request
            and self.surface
            not in {
                Surface.generic_fallback,
                Surface.accidental_prefix,
            }
        )

    @property
    def is_replay_futile(self) -> bool:
        """Whether a client's retry layer should refuse to replay this.

        The :attr:`replay` declaration, narrowed to the entries where it
        does any work. Two conditions beyond the declaration itself:

        * :attr:`Reach.request`, because a code no request can produce is
          a code no retry layer will ever be handed — the same reason a
          guard is not exported to the client enum.
        * A status in :data:`REPLAYABLE_STATUSES`, because a client does
          not retry the others anyway. Marking a 422 ``never_succeeds``
          is true and changes nothing, and publishing it would grow the
          exported set with entries that cannot be observed to matter.

        Note that this is *not* the complement of anything: an entry that
        is neither client-facing nor replay-futile is the ordinary case —
        a transient 5xx a client should keep retrying and has no branch
        for.
        """
        return (
            self.replay is Replay.never_succeeds
            and self.reach is Reach.request
            and self.status in REPLAYABLE_STATUSES
        )


#: Every code the API can report, ordered by code so a diff is readable.
#:
#: Adding one is cheap on purpose: an entry claims only that the code
#: exists and where it comes from. That is the whole point of separating
#: this from :mod:`app.scientific_checks`, whose entries claim something a
#: referee could argue with and must stay expensive.
CATALOGUE: tuple[ApiCode, ...] = (
    ApiCode("account_has_credential", 409, Surface.message_prefix,
            "backend/app/services/auth.py",
            note="An invite link or a re-issue was asked for an account that already has a password; a password reset is not an invite."),
    ApiCode("account_inactive", 409, Surface.message_prefix,
            "backend/app/api/routes/admin_accounts.py",
            note="Re-issuing an invite link for a disabled account. Redeeming a link for one answers the sentence login gives, with no code."),
    ApiCode("account_not_allowlisted", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "An app_user row is not in the author allowlist the build was given. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("account_request_failed", 500, Surface.message_prefix,
            "backend/app/services/account_requests.py",
            note="The database refused a request-form write or a decision; the message names no value and a retry will meet the same refusal."),
    ApiCode("account_request_group_action_invalid", 422, Surface.message_prefix,
            "backend/app/services/account_requests.py"),
    ApiCode("account_request_group_required", 422, Surface.message_prefix,
            "backend/app/services/account_requests.py"),
    ApiCode("account_request_not_found", 404, Surface.coded_exception,
            "backend/app/services/account_requests.py"),
    ApiCode("account_request_not_pending", 409, Surface.message_prefix,
            "backend/app/services/account_requests.py"),
    ApiCode("account_request_queue_full", 503, Surface.message_prefix,
            "backend/app/services/account_requests.py",
            note="Pending requests have reached ACCOUNT_REQUEST_MAX_PENDING. Retrying can succeed once a maintainer decides some."),
    ApiCode("account_request_unavailable", 503, Surface.message_prefix,
            "backend/app/services/account_requests.py",
            note="The database was briefly unable to take a request-form write or a decision (lock, timeout or lost connection); retrying can succeed."),
    ApiCode("account_requests_closed", 403, Surface.message_prefix,
            "backend/app/api/routes/account_requests.py"),
    ApiCode("account_role_not_invitable", 409, Surface.message_prefix,
            "backend/app/api/routes/admin_accounts.py",
            note="A re-issue was asked for a maintainer or curator account; only a plain contributor account gets an invite link."),
    ApiCode("actor_outside_allowlist", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "A row's actor column resolves to a user outside the author allowlist. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("alembic_heads_ambiguous", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard, shape=Shape.relationship,
            note=(
                "The Alembic script directory has more than one head. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("ambiguous_conformer_selection_locator", 422, Surface.coded_exception,
            "backend/app/services/conformer_selection_locator.py",
            shape=Shape.relationship,
            note=(
                "Several rows matched the locator and none is named. 422 rather than 409 because every candidate "
                "exists: the request is under-determined, not in conflict. unknown_conformer_selection is the 'none "
                "matched' counterpart, at 404. context reports match_count, differs_by, discriminator, "
                "discriminator_values and locator_can_express -- the things that differ across the candidates, never "
                "their ids. The locator carries an optional conformer_group_ref and filters on it when supplied, so a "
                "refusal that names it as the discriminator lists the cg_ refs to choose between."
            )),
    ApiCode("applied_energy_correction_source_calculation_owner_mismatch", 422, Surface.coded_exception,
            "backend/app/services/calculation_ownership.py",
            shape=Shape.relationship,
            note=(
                "/uploads/computed-reaction resolves source_calculation_key in a namespace spanning every species and "
                "the transition state, then attaches the correction to one of them; both of its ownership comparisons "
                "call the shared guard. The other call sites read from a key map built for the target's own owner and "
                "cannot produce it."
            )),
    ApiCode("applied_energy_correction_source_key_undeclared", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/local_key_codes.py"),
    ApiCode("applied_energy_correction_value_conflict", 422, Surface.coded_exception,
            "backend/app/services/energy_correction_resolution.py",
            shape=Shape.relationship,
            note=(
                "An applied correction with the same target, source, scheme or "
                "scale factor, role and temperature is already stored with a "
                "different total or component breakdown. context carries the "
                "record kind, the role, the target and scheme public refs, the "
                "stored and sent totals with units, and which of value and "
                "components differ. The sentence says either 'its component "
                "breakdown differs from the one sent' (totals equal) or 'its "
                "total differs from the one sent' with both totals, then a "
                "remedy: 'If the value depends on this deposit's geometry or "
                "calculation, name the source calculation (source_calculation_key) "
                "so each deposit's correction is recorded separately.', or, on "
                "the standalone transition-state route, which cannot name one, "
                "'The values for one scheme and role on one transition state "
                "must agree.'"
            )),
    ApiCode("archive_release_artifacts_differ", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "The release artifacts inside the evidence archive do not match the emitted members. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("archive_unreadable", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "The evidence archive could not be read back from the output directory. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("arrhenius_a_units_molecularity_mismatch", 422, Surface.coded_exception,
            "backend/app/chemistry/units.py",
            shape=Shape.relationship),
    ApiCode("artifact_decompressed_too_large", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/artifact.py",
            shape=Shape.relationship),
    ApiCode("artifact_decompression_failed", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/artifact.py"),
    ApiCode("artifact_empty", 422, Surface.coded_exception,
            "backend/app/services/artifact_storage.py"),
    ApiCode("artifact_encoded_payload_too_large", 422, Surface.coded_exception,
            "backend/app/services/artifact_storage.py",
            shape=Shape.relationship),
    ApiCode("artifact_integrity_failed", 502, Surface.response_literal,
            "backend/app/api/errors.py",
            replay=Replay.never_succeeds,
            note=(
                "Replay.never_succeeds because the verification compares stored bytes against a digest recorded when "
                "they were accepted, and both sides are fixed: the same request meets the same mismatch forever. The "
                "handler's own sentence says so -- 'retrying will not clear it'. 502 is in the client's default retry "
                "set, so the code is declared never_succeeds to contradict it. Repair is an operator restoring the "
                "object, not a caller waiting."
            )),
    ApiCode("artifact_invalid_base64", 422, Surface.coded_exception,
            "backend/app/services/artifact_persistence.py"),
    ApiCode("artifact_not_utf8_text", 422, Surface.coded_exception,
            "backend/app/services/artifact_storage.py"),
    ApiCode("artifact_sha256_mismatch", 422, Surface.coded_exception,
            "backend/app/services/artifact_storage.py",
            shape=Shape.relationship),
    ApiCode("artifact_size_mismatch", 422, Surface.coded_exception,
            "backend/app/services/artifact_storage.py",
            shape=Shape.relationship),
    ApiCode("artifact_too_large", 422, Surface.coded_exception,
            "backend/app/services/artifact_storage.py",
            shape=Shape.relationship),
    ApiCode("artifact_total_encoded_payload_too_large", 422, Surface.coded_exception,
            "backend/app/services/artifact_storage.py",
            shape=Shape.relationship),
    ApiCode("artifact_total_size_too_large", 422, Surface.coded_exception,
            "backend/app/services/artifact_storage.py",
            shape=Shape.relationship),
    ApiCode("artifact_zstd_declaration_missing", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/artifact.py",
            shape=Shape.relationship),
    ApiCode("artifact_object_missing", 502, Surface.response_literal,
            "backend/app/api/errors.py",
            replay=Replay.never_succeeds,
            note=(
                "Replay.never_succeeds: the store answered, and what it answered was that the key is not there. "
                "Waiting changes nothing; only an operator putting the object back does. It and "
                "artifact_storage_unavailable leave one handler, from one exception type, with opposite retry advice. "
                "Told apart by ArtifactStorageUnavailable.missing, set from the S3 error code in load_artifact_bytes; "
                "the exception type is not split, so every opportunistic 'except ArtifactStorageUnavailable' still "
                "catches both. 502 rather than 404 or 410 although the bytes are gone: the request was well formed "
                "and the artifact record is still published, so the failure is TCKDB's custody and not the caller's "
                "mistake. 404 would collide with this route's unknown-digest answer, and 410 would invite a client to "
                "drop the reference that makes reclaim_restore possible. Its sibling artifact_integrity_failed sits "
                "at the same status; the two differ in which artifact_integrity_event finding was recorded "
                "(object_missing vs digest/size mismatch) and therefore in what an operator does next."
            )),
    ApiCode("artifact_storage_full", 507, Surface.response_literal,
            "backend/app/api/errors.py",
            note=(
                "The store answered, and it has no room. Told apart from 'it did not answer' (503) and 'the object is "
                "not there' (502) by ArtifactStorageUnavailable.full, set from the store's own error code in "
                "artifact_storage._raise_write_refusal, or, for SeaweedFS's generic InternalError, from the store's "
                "own report of its free disk and volume slots when S3_SEAWEEDFS_MASTER_URL is set. TCKDB reports 507 for "
                "a quota refusal as for a disk refusal, because an upstream 4xx classifies the store's own API call "
                "and not the depositor's request. 507 "
                "rather than a second code at 503 because the status must carry the advice on its own: 507 is "
                "registered with exactly this meaning (RFC 4918) and is absent from "
                "tckdb_client.retry.DEFAULT_RETRY_STATUS_CODES, so a pinned client and a non-Python caller both stop "
                "retrying without knowing this code exists. Left at the Replay.may_succeed default: never_succeeds "
                "would be a false claim, because a full store is not deterministic -- an operator frees space and the "
                "identical request then succeeds."
            )),
    ApiCode("artifact_storage_unavailable", 503, Surface.response_literal,
            "backend/app/api/errors.py",
            note=(
                "The store did not answer, and retrying is the right response. Left at the Replay.may_succeed "
                "default. A store that answered 'no such key' is artifact_object_missing. SeaweedFS, the default "
                "store, answers a full store (disk, volume slots, or an enforced bucket quota) with a generic "
                "InternalError 500 that cannot be told apart from a transient fault, so a full SeaweedFS store lands "
                "here rather than at artifact_storage_full, and retrying does not help until an operator frees space. "
                "The detail says so: 'If this persists, the store may be full.' That holds only where "
                "S3_SEAWEEDFS_MASTER_URL is unset or the store does not answer; otherwise TCKDB asks the store for "
                "its room and a full SeaweedFS reaches artifact_storage_full."
            )),
    ApiCode("atom_map_atoms_unaccounted_for", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/reaction_atom_map.py",
            shape=Shape.relationship),
    ApiCode("atom_map_contradicts_irc_mapping", 422, Surface.coded_exception,
            "backend/app/services/reaction_atom_map.py",
            shape=Shape.relationship),
    ApiCode("atom_map_element_not_conserved", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/reaction_atom_map.py",
            shape=Shape.relationship),
    ApiCode("atom_map_element_not_conserved", 409, Surface.database_constraint,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/reaction_atom_map.py",
            shape=Shape.relationship,
            note=(
                "Two entries, and both are real. The claim is stated once at "
                "the wire boundary and again as a check constraint, so which "
                "status a depositor sees depends on the write path rather "
                "than on what they did wrong. The origin is the same for "
                "both because the literal has one home: the register names "
                "the constraint by importing this constant, not by "
                "respelling the code."
            )),
    ApiCode("atom_map_geometry_unparseable", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/reaction_atom_map.py"),
    ApiCode("atom_map_indices_not_geometry_relative", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/reaction_atom_map.py",
            shape=Shape.relationship),
    ApiCode("atom_map_inferred_requires_note", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/reaction_atom_map.py"),
    ApiCode("atom_map_not_a_bijection", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/reaction_atom_map.py",
            shape=Shape.relationship),
    ApiCode("atom_map_not_a_bijection", 409, Surface.database_constraint,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/reaction_atom_map.py",
            shape=Shape.relationship),
    ApiCode("atom_map_participant_not_declared", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/reaction_atom_map.py"),
    ApiCode("atom_map_without_transition_state", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/reaction_atom_map.py"),
    ApiCode("author_allowlist_empty", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "No --author-account was given. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("bac_total_requires_components", 422, Surface.coded_exception,
            "backend/app/services/energy_correction_resolution.py",
            shape=Shape.relationship,
            note=(
                "A bac_total correction with no component breakdown, on a target where 'no bonds were summed' cannot "
                "be established: a transition state entry always (no bond assignment exists for a saddle point), or a "
                "species entry whose SMILES carries at least one bond. Scoped to bac_petersson -- a bac_melius total "
                "does not decompose into a stable per-component breakdown even for a bonded species, so a "
                "componentless Melius total is left alone on either kind of target."
            )),
    ApiCode("browse_parameter_removed", 422, Surface.coded_exception,
            "backend/app/schemas/reads/removed_parameters.py",
            shape=Shape.relationship,
            note=(
                "collapse and selection_policy asked a browse read or an export to pick one record. Neither "
                "exists: reads list every matching record in display order and the select endpoints answer "
                "'give me one'. context carries the parameter and the select endpoint, when there is one."
            )),
    ApiCode("assessment_input_check_limit", 422, Surface.coded_exception,
            "backend/app/api/routes/scientific/_response.py",
            shape=Shape.relationship,
            note=(
                "check_inputs=true on a thermo or kinetics list re-evaluates every stored assessment on the page, so it is "
                "allowed for at most 10 records. Ask for limit=10 or fewer, or drop check_inputs: a list then compares the "
                "rubric version only and reports state inputs_unchecked."
            )),
    ApiCode("check_inputs_not_supported", 422, Surface.coded_exception,
            "backend/app/api/routes/scientific/_response.py",
            shape=Shape.relationship,
            note=(
                "check_inputs was sent to a route that does not compare stored assessments' inputs (a search, or a by-ref "
                "statmech or transport read, which always compares them). It is refused rather than ignored, so a caller never "
                "believes a check ran. It is supported on the thermo and kinetics entry-scoped lists with include=assessments."
            )),
    ApiCode("check_inputs_needs_assessments", 422, Surface.coded_exception,
            "backend/app/api/routes/scientific/_response.py",
            shape=Shape.relationship,
            note=(
                "check_inputs=true compares the inputs of the assessments include=assessments returns; it needs "
                "include=assessments."
            )),
    ApiCode("anonymous_body_too_large", 413, Surface.response_literal,
            "backend/app/api/anonymous_body_limit.py",
            shape=Shape.relationship,
            note=(
                "Any POST/PUT/PATCH under /api/ from a caller with no valid credential (no API key, or an unknown or "
                "revoked one; no live session cookie) whose body is over settings.anonymous_max_body_bytes. Written by "
                "AnonymousBodyLimitMiddleware, an ASGI middleware, because the refusal has to come before the body is "
                "read: FastAPI parses a body before authentication runs. The message tells the caller to authenticate; "
                "a valid credential lifts the allowance. context carries max_bytes and, when the request declared a "
                "Content-Length, given_bytes. Not applied to the selected-network-export route, which keeps "
                "network_export_body_too_large."
            )),
    ApiCode("invite_already_used", 410, Surface.message_prefix,
            "backend/app/services/auth.py"),
    ApiCode("invite_expired", 410, Surface.message_prefix,
            "backend/app/services/auth.py"),
    ApiCode("invite_invalid", 404, Surface.message_prefix,
            "backend/app/services/auth.py",
            note="An unknown token and a revoked one answer alike."),
    ApiCode("invite_not_found", 404, Surface.message_prefix,
            "backend/app/api/routes/admin_accounts.py"),
    ApiCode("orcid_taken", 409, Surface.message_prefix,
            "backend/app/services/account_requests.py",
            note="Approval only. The ORCID iD on a request is the requester's claim and is not checked; an account that holds it blocks the approval."),
    ApiCode("request_body_too_large", 413, Surface.response_literal,
            "backend/app/api/proxy_body_limit.py",
            shape=Shape.relationship,
            note=(
                "Not raised by the API: written by the frontend nginx (frontend/nginx.conf) when a body is over its "
                "client_max_body_size, 100m on the upload, job and calculation-artifact routes and 10m on every other "
                "/api/ route, before the request reaches the API. The envelope is hand-written in the config; "
                "proxy_body_limit.py describes it and a test pins the two together. context carries max_bytes, the cap "
                "of the route that refused. The API's own 413s keep their codes. Cloudflare's 100,000,000-byte edge "
                "limit answers with its own HTML page and no code."
            )),
    ApiCode("bundle_too_large", 413, Surface.response_literal,
            "backend/app/api/bundle_limits.py",
            shape=Shape.relationship,
            note=(
                "POST /bundles/dry-run and /bundles/submit. Cap family. Written by BundleBodyLimitMiddleware, an ASGI "
                "middleware, because the cap has to hold before the body is parsed. context carries max_bytes "
                "(settings.bundle_max_body_bytes) and, when the request declared a Content-Length, given_bytes -- the "
                "caller's own figure; a chunked body declares none and is refused as soon as it passes the cap, so no "
                "count is known."
            )),
    ApiCode("bundle_too_many_records", 422, Surface.coded_exception,
            "backend/app/api/bundle_limits.py",
            shape=Shape.relationship,
            note=(
                "POST /bundles/dry-run and /bundles/submit. Cap family. context carries max_records "
                "(settings.bundle_max_records) and records, the bundle's own thermo plus kinetics upload count. "
                "Enforced after parsing: the count is a property of the parsed model, and bundle_too_large is what "
                "bounds the cost of parsing."
            )),
    ApiCode("calculation_dependency_cycle", 409, Surface.response_literal,
            "backend/app/api/errors.py",
            shape=Shape.relationship,
            note=(
                "Raised by the calculation_dependency acyclicity trigger, "
                "keyed on the constraint name the "
                "trigger reports. context names the refused edge's "
                "parent_calculation and child_calculation by public_ref."
            )),
    ApiCode("calculation_geometry_conformer_mismatch", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/bundle_source_rules.py",
            shape=Shape.relationship,
            note=(
                "A species-side calculation states a conformer_key and a "
                "geometry_key that belong to different conformers: it says it "
                "is evidence for one conformer and that it ran on another's "
                "geometry. Neither key wins; the deposit is refused. Raised by "
                "the request schemas of /uploads/computed-reaction and "
                "/uploads/networks/pdep, the only two where a calculation "
                "can state both keys, for a species' calculations and for a "
                "conformer's own primary calculation (which is filed under its "
                "conformer and ran on its geometry, so a stated key must say "
                "so). context carries the calculation key, "
                "both keys and geometry_conformer_key, the conformer the "
                "geometry actually belongs to. A geometry_key that names no "
                "conformer's geometry is not this case "
                "(geometry_key_unresolved)."
            )),
    ApiCode("calculation_input_geometry_mismatch", 422, Surface.coded_exception,
            "backend/app/services/calculation_resolution.py",
            shape=Shape.relationship,
            note=(
                "A freq or sp states the geometry it ran on (its geometry_key, "
                "or on a computed-species bundle the geometry of its conformer) "
                "and declares explicit input_geometries that do not include "
                "it. Compared as the same structure by the rule energies are "
                "grouped with (a moved copy of an atom, or a rigidly moved "
                "polyatomic structure, is the same). An opt is exempt: its input is a starting guess. "
                "Raised by the workflows, where the geometry rows are known."
            )),
    ApiCode("calculation_geometry_composition_mismatch", 422, Surface.coded_exception,
            "backend/app/services/calculation_geometry_composition.py",
            shape=Shape.relationship,
            note=(
                "A geometry linked to a calculation is not made of the atoms "
                "of the subject the calculation is filed under. One code "
                "across both owner kinds -- a species entry's own formula, or "
                "a transition state's reaction reactant sum -- because the "
                "field is the same geometry link and the repair is the same "
                "sentence; context['owner_kind'] says which reference "
                "disagreed. Distinct from "
                "species_geometry_composition_mismatch (a conformer geometry "
                "against its species entry) and "
                "transition_state_composition_mismatch (the saddle point a "
                "TS entry is resolved from): those are repaired in a "
                "payload's identity block, this one on a calculation."
            )),
    ApiCode("calculation_geometry_isotope_mismatch", 422, Surface.coded_exception,
            "backend/app/services/calc_isotopes.py",
            shape=Shape.relationship,
            note=(
                "A calculation geometry's isotope counts differ from its "
                "subject's (species entry, or a transition state's reactants). "
                "Sibling of calculation_geometry_composition_mismatch."
            )),
    ApiCode("calculation_handle_conflict", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/handles.py",
            shape=Shape.relationship),
    ApiCode("calculation_key_undeclared", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/local_key_codes.py",
            note=(
                "One code for every bundle field that names a calculation by "
                "local key -- thermo and statmech source links, a torsion's "
                "rotor scan, a dependency's parent, IRC evidence, a PDep "
                "solve's energies, barriers and source calculations -- "
                "because they resolve against one namespace and are repaired "
                "one way: declare the calculation, or fix the spelling "
                "against the list the refusal prints. context['field'] says "
                "which one asked. That is the test the ownership family "
                "fails, where two fields need two different right answers. "
                "An applied energy correction's source key keeps its own "
                "older code for the same reason in reverse: there, a "
                "conformer name and a calculation name are one repair."
            )),
    ApiCode("calculation_output_log_contradiction", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/output_log_absence.py",
            shape=Shape.relationship,
            note=(
                "A calculation states output_log_absence: not_produced and also carries an output_log artifact. Raised "
                "by the bundle request schemas for an inline artifact and by POST /calculations/{calculation_ref}/"
                "artifacts for one attached later. Context carries the artifact's index (and, on the attach route, the "
                "calculation_ref). Also raised for the statement on an assembled composite, which no program ran; the context "
                "then names field and composite_assembly instead."
            )),
    ApiCode("calculation_software_is_workflow_tool", 422, Surface.coded_exception,
            "backend/app/services/calculation_resolution.py",
            note=(
                "A calculation declared a workflow tool (Arkane, ARC or RMG) as the program that ran it. Refused, not "
                "routed: the electronic-structure program that produced the output is absent, and moving the declared "
                "value into workflow_tool_release would leave the calculation claiming none. context names the "
                "declared_name and the workflow_tool it matched. Scoped to calculations only -- a thermo, statmech or "
                "kinetics record's analysis software_release (fed by analysis_software_release) is not checked."
            )),
    ApiCode("calculation_software_release_required", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/calculation.py",
            note=(
                "A calculation names no software_release. The release names the program that produced the numbers, so "
                "every calculation carries one except an assembled composite (arithmetic over other deposited "
                "calculations, run by no program)."
            )),
    ApiCode("candidate_rights_basis_incompatible", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            shape=Shape.relationship,
            note=(
                "Raised at publish over the records the release would ship "
                "beside its selections -- every scientific candidate for a "
                "covered subject -- so a curator can tell a record they chose from "
                "one they did not. The sibling without the candidate_ prefix "
                "is the same test on the standing selections."
            )),
    ApiCode("candidate_rights_basis_missing", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            shape=Shape.relationship),
    ApiCode("canonical_parameter_value_requires_key", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/calculations_search.py"),
    ApiCode("client_sort_not_supported", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/common.py"),
    ApiCode("conformer_key_undeclared", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/local_key_codes.py",
            note=(
                "A calculation's 'conformer_key' -- the field that says which "
                "basin the calculation is evidence for. Distinct from "
                "'applied_energy_correction_source_key_undeclared', which also "
                "spans conformer names but answers a different question (where "
                "a correction came from) and is pinned on /uploads/conformers."
            )),
    ApiCode("composed_search_candidate_limit_exceeded", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/common.py",
            shape=Shape.relationship,
            note=(
                "Two raise sites in collect_bounded_pages, and they are not "
                "the same disclosure question. The first compares the "
                "*match count* against public_max_offset + page_size: the "
                "bound is published as context['max_traversable'] and the "
                "match count is logged, because a filter that can be turned "
                "into an exact row count is a census endpoint TCKDB does "
                "not offer. The second simply ran past the offset bound and "
                "measures nothing, so it publishes offset_max. Both carry "
                "resource."
            )),
    ApiCode("composed_search_invalid_page", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/common.py",
            shape=Shape.relationship),
    ApiCode("composed_search_pagination_changed", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/common.py",
            shape=Shape.relationship),
    ApiCode("composed_search_pagination_stalled", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/common.py",
            shape=Shape.relationship),
    ApiCode("composite_assembled_cannot_be_primary", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/calculation.py",
            note=(
                "An assembled composite was sent as a conformer's or "
                "transition state's primary calculation. The primary is the "
                "run that produced the geometry; only a program-run composite "
                "can be one. Send the assembled composite as an additional "
                "calculation."
            )),
    ApiCode("composite_assembled_not_accepted", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/calculation.py",
            note=(
                "composite_result.assembly='assembled' at a level of theory that is not a user-built scheme sent "
                "inline (level_of_theory.composite_scheme): a named method such as CBS-QB3 is a program_run "
                "composite, and an assembled one needs a recipe to be checked against."
            )),
    ApiCode("composite_e0_inconsistent", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/calculation.py",
            shape=Shape.relationship,
            note=(
                "e0_hartree differs from electronic_energy_hartree + "
                "recipe_zpe_hartree by more than the printed-precision tolerance "
                "(1.5e-6 hartree), with all three "
                "present. Context carries the difference and the tolerance."
            )),
    ApiCode("composite_input_duplicate", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/composite_scheme_rules.py",
            shape=Shape.relationship,
            note=(
                "Two composite_result.inputs fill the same slot of the same "
                "term. Context carries the term_key, slot and cardinal_number."
            )),
    ApiCode("composite_input_edge_is_derived", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/workflows/computed_species_upload.py",
            note=(
                "depends_on declared role 'composite_input'. The server writes "
                "that edge from composite_result.inputs, one per slot, so an "
                "edge declared here would be evidence with no slot behind it."
            )),
    ApiCode("composite_input_geometry_mismatch", 422, Surface.coded_exception,
            "backend/app/services/composite_input_resolution.py",
            shape=Shape.relationship,
            note=(
                "Two inputs of an assembled composite, or an input and the "
                "composite itself, that both declare a geometry declare "
                "different ones. An input that declares none is a warning, "
                "composite_input_geometry_undeclared, not this. Context names "
                "the inputs as the depositor wrote them."
            )),
    ApiCode("composite_input_level_mismatch", 422, Surface.coded_exception,
            "backend/app/services/composite_input_resolution.py",
            shape=Shape.relationship,
            note=(
                "An input calculation ran at a different level of theory than "
                "the slot of the scheme it fills (merged spellings of one "
                "level are followed on both sides). Context carries the "
                "term_key, slot and both levels as method/basis."
            )),
    ApiCode("composite_input_missing", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/composite_scheme_rules.py",
            note=(
                "An assembled composite names no calculation for a slot of its "
                "scheme (or names no inputs at all). Context lists the "
                "unfilled slots as term_key/slot[/cardinal]."
            )),
    ApiCode("composite_input_owner_mismatch", 422, Surface.coded_exception,
            "backend/app/services/calculation_ownership.py",
            shape=Shape.relationship,
            note=(
                "An input of an assembled composite belongs to another species or transition-state entry than the "
                "composite. A composite and its inputs share one owner entry."
            )),
    ApiCode("composite_input_reference_invalid", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/calculation.py",
            note=(
                "A composite_result.inputs entry names its calculation by both "
                "calculation_key and calculation_ref, or by neither."
            )),
    ApiCode("composite_input_slot_unknown", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/composite_scheme_rules.py",
            shape=Shape.relationship,
            note=(
                "A composite_result.inputs entry names a term_key, slot or "
                "cardinal_number the calculation's composite_scheme does not "
                "have. Context lists the scheme's slots."
            )),
    ApiCode("composite_input_type_invalid", 422, Surface.coded_exception,
            "backend/app/services/composite_input_resolution.py",
            shape=Shape.relationship,
            note=(
                "An input of an assembled composite is not a single point or "
                "an optimisation. Context carries the calculation_type found."
            )),
    ApiCode("composite_inputs_require_assembled", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/calculation.py",
            note=(
                "composite_result.inputs on a program_run composite. A program "
                "printed that number; there is no arithmetic over other "
                "calculations to evidence."
            )),
    ApiCode("composite_level_not_scheme_bound", 422, Surface.coded_exception,
            "backend/app/services/composite_result_resolution.py",
            note=(
                "A composite calculation's level of theory is bound to no "
                "composite scheme. In this release only a catalogued named "
                "composite method is bound."
            )),
    ApiCode("composite_program_run_requires_software", 422, Surface.coded_exception,
            "backend/app/services/composite_result_resolution.py"),
    ApiCode("composite_result_requires_composite_type", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/calculation.py"),
    ApiCode("composite_scheme_malformed", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/composite_scheme_rules.py",
            shape=Shape.relationship,
            note=(
                "A user-built composite scheme's shape is wrong: a formula without its exponent, a slot the operation "
                "does not take, a duplicate term key, an empirical term, a kind that does not match its terms, or "
                "method-level fields sent next to the scheme. context.rule names which."
            )),
    ApiCode("composite_scheme_named_method_not_sendable", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/composite_scheme_rules.py",
            note=(
                "composite_scheme.kind='named_method' is the server's own kind "
                "for a catalogued program recipe. Send the method's name as "
                "level_of_theory.method instead."
            )),
    ApiCode("composite_scheme_nested", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/composite_scheme_rules.py",
            shape=Shape.relationship,
            note=(
                "An input level of a user-built composite scheme is itself "
                "composite: it carries its own composite_scheme, names a "
                "catalogued composite method such as CBS-QB3, or resolves to a "
                "level bound to a scheme. A composite is built from ordinary "
                "levels of theory."
            )),
    ApiCode("composite_term_position_unknown", 422, Surface.coded_exception,
            "backend/app/services/composite_result_resolution.py",
            shape=Shape.relationship,
            note=(
                "A deposited term names a position the calculation's scheme "
                "does not have. Context carries the unknown positions and the "
                "scheme's own."
            )),
    ApiCode("composite_terms_do_not_sum", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/calculation.py",
            shape=Shape.relationship,
            note=(
                "The deposited terms do not sum to electronic_energy_hartree "
                "within the printed-precision tolerance, max(1e-6, 5e-7 * "
                "(terms + 1)) hartree. Context carries the difference and the "
                "tolerance."
            )),
    ApiCode("composite_total_mismatch", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/composite_total.py",
            shape=Shape.relationship,
            note=(
                "An assembled composite's deposited electronic_energy_hartree "
                "is not what its scheme gives for the stored energies of the "
                "calculations it names, beyond max(1e-6, 5e-7 * n) hartree (n "
                "= the deposited total plus every stored number consumed). "
                "Context carries both totals, the difference and the "
                "tolerance; the recomputed value is never stored."
            )),
    ApiCode("composite_total_required", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/calculation.py",
            note=(
                "An assembled composite deposited no electronic_energy_hartree. The total is deposited and only "
                "checked by recomputation; TCKDB stores no value it computed."
            )),
    ApiCode("composite_type_requires_composite_result", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/calculation.py"),
    ApiCode("curation_policy_version_conflict", 409, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            shape=Shape.relationship,
            note=(
                "409, not the 422 a bare ReleaseCurationError would reach. The raise site says ReleaseStateConflict "
                "and the route reads the status off the class."
            )),
    ApiCode("curator_task_not_found", 404, Surface.coded_exception,
            "backend/app/services/machine_review/curator_task_lifecycle.py"),
    ApiCode("current_password_incorrect", 403, Surface.message_prefix,
            "backend/app/api/routes/auth.py",
            note="Changing a password with the wrong current one. The session is still good, so this is not a 401."),
    ApiCode("cursor_offset_conflict", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/keyset.py",
            shape=Shape.relationship),
    ApiCode("cursor_query_mismatch", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/keyset.py",
            shape=Shape.relationship),
    ApiCode("data_integrity_error", 500, Surface.generic_fallback,
            "backend/app/api/errors.py"),
    ApiCode("database_error", 503, Surface.generic_fallback,
            "backend/app/api/errors.py",
            note=(
                "The operational-error handler's fallback_code, and it is unreachable: that handler always passes an "
                "explicit code (database_unavailable; query_timeout on SQLSTATE 57014; record_immutable on 55000), "
                "and error_envelope reads the fallback only when code is falsy. Listed because a future edit that "
                "stops setting code would emit it, and an enumeration that omits a fallback goes stale silently."
            )),
    ApiCode("database_request_failed", 500, Surface.response_literal,
            "backend/app/api/errors.py",
            note=(
                "Any driver error that is neither an IntegrityError (409) nor "
                "an OperationalError (503): a trigger raising at commit "
                "(P0001), a DataError, a ProgrammingError. The body carries "
                "no SQLSTATE, statement or driver text."
            )),
    ApiCode("database_unavailable", 503, Surface.response_literal,
            "backend/app/api/errors.py"),
    ApiCode("dirty_tree", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "Tracked paths differ from HEAD; a deposit binds a commit, not a working tree. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("doi_already_recorded", 409, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            shape=Shape.relationship,
            note=(
                "Recording the DOI the release already cites succeeds; only a *different* one refuses, because a "
                "citation is already pointing somewhere. There is no corrected body -- the deposit would have to be "
                "redone."
            )),
    ApiCode("domain_error", 400, Surface.generic_fallback,
            "backend/app/api/errors.py"),
    ApiCode("dry_run_contended", 503, Surface.response_literal,
            "backend/app/api/errors.py",
            note=(
                "Only /bundles/dry-run, which rehearses submit inside a rolled-back savepoint. The rehearsal waits at "
                "most a short lock_timeout for another transaction's lock and runs with a shorter deadlock_timeout "
                "than a real submit, so when the two collide the dry run is the one that gives way rather than "
                "delaying or deadlocking the submit. It decided nothing about the bundle; context.reason is "
                "lock_timeout or deadlock, and the response carries Retry-After: 1. Left at the Replay.may_succeed "
                "default: waiting for the other writer to finish is exactly what clears it."
            )),
    ApiCode("electronic_state_label_invalid", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/electronic_state.py",
            note="context names the field, the accepted shapes and the length cap; the refused value is never echoed."),
    ApiCode("species_smiles_invalid", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/species_smiles.py",
            note=(
                "Raised by the wire validator on a molecule's smiles and by the backend identity chokepoint "
                "(drawn_identity_mol_from_smiles), so uploads, lookups and species filters all answer it; "
                "the filters still accept a printable-ASCII label and refuse only non-ASCII, '~', '*', "
                "inner whitespace and out-of-range numbers. "
                "context.problem is whitespace, outside_alphabet, wildcard_atom, isotope_out_of_range, "
                "hydrogen_count_out_of_range or charge_out_of_range, with the 0-based position; the SMILES is "
                "never echoed. Structure-search surfaces answer invalid_structure_query instead."
            )),
    ApiCode("email_taken", 409, Surface.message_prefix,
            "backend/app/api/routes/auth.py",
            note=(
                "Registration and account approval, and paired with username_taken. Both arrive at 23505 -- a unique violation says "
                "nothing about which rule fired -- so the two are told apart by the constraint name psycopg reports "
                "in exc.orig.diag, not by the SQLSTATE and not by parsing the driver's message. A sign-up form can "
                "then highlight the input at fault. Discloses nothing registration does not already disclose by "
                "refusing at all -- and that argument covers this endpoint only."
            )),
    ApiCode("enthalpy_declaration_without_content", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/enthalpy_reference.py",
            shape=Shape.relationship),
    ApiCode("enthalpy_quantity_not_storable_here", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/enthalpy_reference.py",
            shape=Shape.relationship),
    ApiCode("enthalpy_reference_kind_unrecognized", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/enthalpy_reference.py",
            shape=Shape.relationship),
    ApiCode("energy_correction_scheme_frequency_level_not_applicable", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/energy_correction.py",
            shape=Shape.relationship,
            note=(
                "frequency_level_of_theory sent on a scheme kind that does not take one: a frequency level is "
                "accepted only on bac_petersson and bac_melius. context.scheme_kind names the kind."
            )),
    ApiCode("energy_correction_scheme_frequency_level_without_energy_level", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/energy_correction.py",
            shape=Shape.relationship,
            note=(
                "frequency_level_of_theory sent without level_of_theory: a "
                "frequency half with no energy half is not a key."
            )),
    ApiCode("energy_correction_scheme_identity_conflict", 409, Surface.message_prefix,
            "backend/app/api/routes/admin.py",
            shape=Shape.relationship,
            note=(
                "The admin attach-provenance route "
                "(PATCH /admin/energy-correction-schemes/{ref}/provenance) "
                "fills a null source_literature_id/software_release_id/"
                "workflow_tool_release_id on an existing scheme row. If the "
                "resulting tuple collides with another scheme's full "
                "identity under uq_energy_correction_scheme_identity (or its "
                "_revised sibling, for a scheme with a data_revision), the "
                "write is refused rather than silently merging two rows."
            )),
    ApiCode("energy_correction_scheme_literature_already_set", 409, Surface.message_prefix,
            "backend/app/api/routes/admin.py",
            note=(
                "Same admin route as energy_correction_scheme_identity_"
                "conflict, and its sibling _software_already_set / "
                "_workflow_tool_release_already_set. Per-field, "
                "append-only: refuses to overwrite a value already "
                "recorded on the row rather than silently ignoring or "
                "replacing it."
            )),
    ApiCode("energy_correction_scheme_software_already_set", 409, Surface.message_prefix,
            "backend/app/api/routes/admin.py"),
    ApiCode(
        "energy_correction_scheme_workflow_tool_release_already_set", 409,
        Surface.message_prefix, "backend/app/api/routes/admin.py",
    ),
    ApiCode("energy_transfer_scope_columns_disagree", 409, Surface.database_constraint,
            "backend/app/scientific_checks/declarations.py",
            shape=Shape.relationship),
    ApiCode("export_all_cap_exceeded", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/export.py",
            shape=Shape.relationship,
            note=(
                "One of the four codes that publish the threshold and withhold the measurement. context carries cap "
                "and record_type; the count that crossed it is an unfiltered row count over reaction_entry -- the "
                "corpus total -- so it is logged and appears in neither context nor detail. See the disclosure line "
                "on Shape."
            )),
    ApiCode("export_chemkin_naming_policy_unsupported", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/mechanism_plan.py",
            note=(
                "The CHEMKIN export was asked for naming_policy public_ref. A CHEMKIN species name is limited to "
                "context.limit characters and a public ref is longer; the Cantera YAML export takes the policy."
            )),
    ApiCode("export_chemkin_species_name_too_long", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/mechanism_plan.py",
            note=(
                "A species of a CHEMKIN export has a name longer than context.limit characters, the name field of "
                "a NASA-7 card. context.species lists the species-entry refs; the Cantera YAML export has no limit."
            )),
    ApiCode("export_energy_unit_unknown", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/mechanism_plan.py",
            note=(
                "A mechanism export was asked for an activation-energy unit it does not write. context.accepted "
                "lists the accepted values of energy_units."
            )),
    ApiCode("export_no_reaction_direction", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/mechanism_plan.py",
            note=(
                "A CHEMKIN or Cantera export would hold no reaction and at least one kinetics record in it states "
                "neither forward nor reverse. context.reactions counts the reactions with a kinetics record and "
                "context.without_direction those whose record states no one-way direction."
            )),
    ApiCode("export_no_species_entry", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/mechanism_plan.py",
            note=(
                "A Cantera export would hold no species entry: no species in it has a thermo record the file can "
                "state, and Cantera does not load a file with no species. context.species counts the species of the "
                "export and context.species_entries those the file would hold (0). "
                "context.species_with_thermo_not_exportable counts the species whose thermo records were all left "
                "out because they do not state the equilibrium ensemble with a formation enthalpy reference, and that "
                "no lower min_review_status would give an exportable record. "
                "context.species_with_only_reference_thermo counts the species whose every qualifying thermo "
                "record is reference tier, whatever the review floor, which an export leaves out unless it is named, "
                "include_reference is set and min_review_status admits it."
            )),
    ApiCode("export_ref_reference_tier", 422, Surface.coded_exception,
            "backend/app/api/routes/scientific/export.py",
            shape=Shape.relationship,
            note=(
                "A CHEMKIN or Cantera export named a thermo / transport / kinetics record that is reference tier "
                "without the include_reference query parameter. context.reference_refs lists each record kind and "
                "ref, context.include_with names what to send, and context.min_review_status is the floor, which "
                "applies to a named reference-tier record like any other."
            )),
    ApiCode("export_ref_unmatched", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/export.py",
            shape=Shape.relationship,
            note=(
                "A CHEMKIN export named a thermo / transport / kinetics ref that is not a candidate of any "
                "species or reaction in the export. context.unmatched lists each record kind and ref. "
                "context.min_review_status is set when one of them is a reference-tier record named with "
                "include_reference: it is a candidate only at a review floor it can reach, which is never approved."
            )),
    ApiCode("export_selection_ambiguous", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/export.py",
            shape=Shape.relationship,
            note=(
                "A format that holds one record per species or reaction (CHEMKIN) was asked to export subjects "
                "with several candidate records and was not told which. The exporter never picks on its own. "
                "context.ambiguous names each subject with its candidate refs; context.resolve_with lists the "
                "ways out (filters, select endpoint, explicit refs). When the request named a stored ordering "
                "for thermo and the first tier of a species tied, its entry also carries tied_refs and ordering."
            )),
    ApiCode("export_seed_empty", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/export.py"),
    ApiCode("export_seed_unresolved", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/export.py"),
    ApiCode("freq_list_exceeds_geometry_degrees_of_freedom", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/frequency_completeness.py",
            shape=Shape.relationship,
            note=(
                "One of two codes that module reports, and the only one that "
                "refuses. Its sibling freq_list_incomplete_for_geometry is an "
                "UploadWarning on an accepted 201 and is deliberately absent "
                "from this catalogue, which enumerates error bodies only. "
                "Minted from a variable: raise_for_blocking_findings reports "
                "whichever code its blocking finding carries, so the scan "
                "cannot see it and the origin is the defining module."
            )),
    ApiCode("freq_mode_index_not_unique", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/calculation.py",
            shape=Shape.relationship,
            note=(
                "Catalogued but deliberately absent from the scientific "
                "check register, unlike its file neighbour "
                "freq_n_imag_disagrees_with_modes. A repeated mode_index is "
                "a malformed list -- a concatenated serialisation, a "
                "restarted counter -- and asserts nothing about the "
                "potential energy surface, so it fails the register's "
                "inclusion test. That is the case this module exists for: a "
                "code a client must branch on, about no chemistry at all."
            )),
    ApiCode("freq_n_imag_disagrees_with_modes", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/calculation.py",
            shape=Shape.relationship),
    ApiCode("generators_name_collision", 422, Surface.message_prefix,
            "backend/app/services/deposit/generator_spec.py",
            reach=Reach.guard,
            note=(
                "The registry's top-level package has the name of a top-level package of the checkout and would shadow it on a reproducer's import path. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) through the deposit service, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("generators_outside_package", 422, Surface.message_prefix,
            "backend/app/services/deposit/generator_spec.py",
            reach=Reach.guard,
            note=(
                "The registry imported a source file under --generator-root that is not in its top-level package, so the deposit would not carry it. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) through the deposit service, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("generators_outside_root", 422, Surface.message_prefix,
            "backend/app/services/deposit/generator_spec.py",
            reach=Reach.guard,
            note=(
                "The registry's module, or a file of its package, does not lie under --generator-root. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) through the deposit service, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("generators_required", 422, Surface.message_prefix,
            "backend/app/services/deposit/generator_spec.py",
            reach=Reach.guard,
            note=(
                "--generators was not passed. "
                "Raised by backend/scripts/ops/build_publication_deposit.py (build) and backend/scripts/ops/generate_expected_outputs.py, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("generators_root_required", 422, Surface.message_prefix,
            "backend/app/services/deposit/generator_spec.py",
            reach=Reach.guard,
            note=(
                "--generator-root was not passed to the deposit builder. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py), an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("generators_spec_invalid", 422, Surface.message_prefix,
            "backend/app/services/deposit/generator_spec.py",
            reach=Reach.guard,
            note=(
                "--generators is not a module.path:attr naming an importable, non-empty mapping of name to callable. "
                "Raised by backend/scripts/ops/build_publication_deposit.py (build) and backend/scripts/ops/generate_expected_outputs.py, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("geometry_isotope_symbol_conflict", 422, Surface.coded_exception,
            "backend/app/chemistry/geometry.py",
            shape=Shape.relationship),
    ApiCode("geometry_key_unresolved", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/local_key_codes.py",
            note=(
                "The one member of the local-key family that does not say "
                "'undeclared'. A geometry key is declared on a species "
                "conformer or a transition state and resolved as the workflow "
                "walks those owners, so a TS calculation naming a later TS's "
                "geometry names something the payload really contains and the "
                "workflow really cannot resolve -- calling that undeclared "
                "would be false."
            )),
    ApiCode("geometry_too_large", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/geometry.py",
            shape=Shape.relationship,
            note=(
                "context carries max_atoms (settings.max_geometry_atoms_public) and atoms (the requested geometry's "
                "own atom count). The second is not the withheld kind of measurement: it is a property of one record "
                "the caller named, and strictly less than this endpoint returns for any request under the cap."
            )),
    ApiCode("git_status_failed", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "git status could not be run in the repository root. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("group_has_members", 409, Surface.message_prefix,
            "backend/app/services/contributor_groups.py"),
    ApiCode("group_merge_into_self", 409, Surface.message_prefix,
            "backend/app/services/contributor_groups.py"),
    ApiCode("group_name_taken", 409, Surface.message_prefix,
            "backend/app/services/contributor_groups.py",
            note="Names are compared ignoring case and across every group status, so a merged or retired name is not reusable."),
    ApiCode("group_not_active", 409, Surface.message_prefix,
            "backend/app/services/contributor_groups.py"),
    ApiCode("group_not_found", 404, Surface.coded_exception,
            "backend/app/services/contributor_groups.py"),
    ApiCode("handle_not_found", 404, Surface.coded_exception,
            "backend/app/services/scientific_read/calculation_paths.py"),
    ApiCode("handle_type_mismatch", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/handles.py",
            shape=Shape.relationship,
            note=(
                "Two ref prefixes that are not the same one, neither of them named. Raised as CodedValueError with "
                "message_prefix=True, so the code is declared on the exception rather than promoted out of the "
                "sentence. Its *_handle_conflict neighbours in the same module mint their code from "
                "reconcile_id_ref's conflict_code parameter and are still read from the sentence."
            )),
    ApiCode("hessian_method_contradicts_input_deck", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/hessian_method_detection.py",
            shape=Shape.relationship,
            note=(
                "A calculation's recorded freq.hessian_method disagrees with the method its attached "
                "input deck states, or the input an attached output log echoes (analytic, finite_difference_gradient or finite_difference_energy: "
                "any two different parsed methods, since their tolerances differ). context.recorded "
                "and context.input_deck are those HessianMethod tokens, or 'analytic' / 'numerical' "
                "when the recorded value is a loose spelling; context.calculation_key names the "
                "bundle calculation; context.stated_in is 'input' (a deck) or 'output_log' (a log's echo)."
            )),
    ApiCode("hessian_not_found", 404, Surface.coded_exception,
            "backend/app/api/routes/calculations.py"),
    ApiCode("idempotency_conflict", 409, Surface.response_literal,
            "backend/app/api/errors.py",
            shape=Shape.relationship),
    ApiCode("idempotency_in_progress", 409, Surface.response_literal,
            "backend/app/api/errors.py",
            shape=Shape.relationship,
            reach=Reach.guard,
            note=(
                "The ternary that mints it has one live arm. "
                "IdempotencyConflict.in_progress defaults to False and the "
                "one construction site never passes it, so no response can "
                "carry this code. Not a milestone that has not arrived: "
                "the code is optional, and the approach chosen, a "
                "unique constraint plus the integrity handler, does not need "
                "it. It is a contingency, and app/api/idempotency.py names "
                "the change that would make it live."
            )),
    ApiCode("include_not_implemented_yet", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/calculations.py"),
    ApiCode("integrity_conflict", 409, Surface.generic_fallback,
            "backend/app/api/errors.py",
            shape=Shape.relationship),
    ApiCode("invalid_cursor", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/keyset.py"),
    ApiCode("invalid_formula", 422, Surface.coded_exception,
            "backend/app/chemistry/formula_query.py",
            note=(
                "A formula= filter on a species, thermo or species-calculations read whose text is not a molecular "
                "formula. context carries reason (empty, lowercase_symbol, unknown_element, isotope_symbol, "
                "unexpected_character, unbalanced_parenthesis, empty_group, zero_count, invalid_charge), position "
                "(0-based, in the text with surrounding whitespace removed) and, for unknown_element, symbol. The "
                "message never repeats the typed text."
            )),
    ApiCode("invalid_handle", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/handles.py"),
    ApiCode("invalid_idempotency_key", 400, Surface.response_literal,
            "backend/app/api/errors.py"),
    ApiCode("invalid_pagination", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/common.py"),
    ApiCode("invalid_property_kind", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/observations.py",
            note=(
                "GET /scientific/species-entries/{id}/observations?property_kind= "
                "was given a token that is not a MolecularPropertyKind member."
            )),
    ApiCode("invalid_range", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/analytics.py",
            shape=Shape.relationship),
    ApiCode("invalid_structure_query", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/structure_search.py",
            note=(
                "Most of the RDKit parsing/mode-compatibility raise sites "
                "moved to structure_query.py so /species/browse's own "
                "structure filter (species.py's _apply_structure_filter) "
                "could reuse them rather than fork a second copy -- see "
                "that module's docstring. structure_search.py keeps this "
                "origin honest on its own regardless: its "
                "_run_substructure_query / _run_similarity_query "
                "pragma-guarded fallback branches still write the "
                "literal directly. Same sharing pattern as "
                "missing_version_parent below."
            )),
    ApiCode("invalid_temperature_range", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/common.py",
            shape=Shape.relationship,
            note=(
                "Raised as CodedValueError with message_prefix=True so it carries the two bounds in context, as its "
                "sibling invalid_range in scientific_read/analytics.py does."
            )),
    ApiCode("irc_result_not_found", 404, Surface.coded_exception,
            "backend/app/services/scientific_read/calculation_paths.py"),
    ApiCode("kinetics_additive_component_needs_group", 422, Surface.coded_exception,
            "backend/app/workflows/kinetics.py",
            shape=Shape.relationship,
            note=(
                "A standalone kinetics upload (or its job) states a determination by key whose role is "
                "additive_component, so it would store one term of a sum alone. context carries field and "
                "representation_role. A contribution bundle states the group of terms and is not refused."
            )),
    ApiCode("kinetics_barrierless_correction_factor_out_of_range", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_barrierless.py",
            shape=Shape.relationship,
            note=(
                "The VRC-TST dynamical correction factor is not greater than 0 and at most 1. context carries field."
            )),
    ApiCode("kinetics_barrierless_field_not_for_method", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_barrierless.py",
            shape=Shape.relationship,
            note=(
                "A barrierless block states a field or file that belongs to another method. context carries method and fields, the names of the contradicting fields."
            )),
    ApiCode("kinetics_barrierless_file_label_invalid", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_barrierless.py",
            shape=Shape.relationship,
            note=(
                "A vrc_flux file states no mess_barrier_label, another kind of file states one, or the flux files of one rate name more than one barrier. context carries kind."
            )),
    ApiCode("kinetics_barrierless_ilt_cites_ilt", 422, Surface.coded_exception,
            "backend/app/services/kinetics_barrierless.py",
            shape=Shape.relationship,
            note=(
                "The high-pressure-limit rate an inverse Laplace transform cites is itself an inverse Laplace transform. context carries field and kinetics_ref."
            )),
    ApiCode("kinetics_barrierless_ilt_rate_not_citable", 422, Surface.coded_exception,
            "backend/app/services/kinetics_barrierless.py",
            shape=Shape.relationship,
            note=(
                "The high-pressure-limit rate an inverse Laplace transform cites is rejected or deprecated. context carries field and kinetics_ref."
            )),
    ApiCode("kinetics_barrierless_ilt_rate_not_high_pressure_limit", 422, Surface.coded_exception,
            "backend/app/services/kinetics_barrierless.py",
            shape=Shape.relationship,
            note=(
                "The rate an inverse Laplace transform cites does not declare pressure_context high_p_limit. context carries field, kinetics_ref and pressure_context."
            )),
    ApiCode("kinetics_barrierless_ilt_rate_of_other_reaction", 422, Surface.coded_exception,
            "backend/app/services/kinetics_barrierless.py",
            shape=Shape.relationship,
            note=(
                "The rate an inverse Laplace transform cites is a rate of another reaction. context carries field and kinetics_ref."
            )),
    ApiCode("kinetics_barrierless_method_not_barrierless", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_barrierless.py",
            shape=Shape.relationship,
            note=(
                "barrierless.method is the treatment of a path through a saddle point (rrkm or variational_tst). context carries method."
            )),
    ApiCode("kinetics_barrierless_not_computed", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_barrierless.py",
            shape=Shape.relationship,
            note=(
                "A fit states a barrierless method and a scientific_origin other than computed. context carries scientific_origin."
            )),
    ApiCode("kinetics_barrierless_protocol_contradiction", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_barrierless.py",
            shape=Shape.relationship,
            note=(
                "A fit states a barrierless method and a protocol method_kind of saddle_point_tst. context carries method_kind and method."
            )),
    ApiCode("kinetics_barrierless_path_coordinate_invalid", 422, Surface.coded_exception,
            "backend/app/services/kinetics_barrierless.py",
            shape=Shape.relationship,
            note=(
                "The path coordinate of a variational rate names an atom the adduct does not have. context carries field and atom_count."
            )),
    ApiCode("kinetics_barrierless_symmetry_contradiction", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_barrierless.py",
            shape=Shape.relationship,
            note=(
                "A barrierless block states more facets sampled than facets in total, or identical fragments with different symmetry numbers. context carries method and fields."
            )),
    ApiCode("kinetics_barrierless_symmetry_incomplete", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_barrierless.py",
            shape=Shape.relationship,
            note=(
                "A barrierless block states master_equation_symmetry_factor without the fragment symmetry numbers, identical_fragments and (vrc_tst) the facet counts it is made of, or states only one of facets_sampled and facets_total. context carries method and fields."
            )),
    ApiCode("kinetics_barrierless_with_transition_state", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_barrierless.py",
            shape=Shape.relationship,
            note=(
                "A fit states a barrierless method beside a saddle point: a ts_energy, freq or irc link, tunneling, a transition_state interpretation or determination, or a bundle that carries a transition_state; also a network channel treatment of vrc_tst, variational_tst_scan or capture beside a transition_state_key. context carries method and fields or field."
            )),
    ApiCode("kinetics_reaction_path_point_invalid", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_barrierless.py",
            shape=Shape.relationship,
            note=(
                "A reaction_path_point link states no path_ordinal or path_coordinate_angstrom, another role states one, or two points of one fit share an ordinal. context carries fields."
            )),
    ApiCode("kinetics_reaction_path_scan_needs_barrierless", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_barrierless.py",
            shape=Shape.relationship,
            note=(
                "A calculation is linked as reaction_path_scan or reaction_path_point on a fit that states no barrierless method. context carries field."
            )),
    ApiCode("kinetics_arrhenius_a_not_positive", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_arrhenius.py",
            shape=Shape.relationship,
            note=(
                "A lone Arrhenius expression (a single or modified Arrhenius rate, a falloff limit, or a PLOG "
                "pressure with one entry) has a pre-exponential factor that is not above zero, or any term, "
                "including a term of a sum, has a non-finite one. A term of a sum may have either finite sign. "
                "context carries field, a, expression (single or term_of_sum) and reason (not_positive or "
                "not_finite)."
            )),
    ApiCode("kinetics_arrhenius_sum_not_positive", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_arrhenius.py",
            shape=Shape.relationship,
            note=(
                "A sum of Arrhenius terms (a DUPLICATE set, the PLOG entries sharing one pressure, or the total of the "
                "PLOG terms of a multi_plog record) is not finite "
                "and above zero at a temperature it is judged at: both ends of the stated range and points uniform "
                "in 1/T between them, or the 300 to 3000 K window when a bound is missing and the sum is not above "
                "zero there at any point, or not finite at one. context carries field, pressure_bar (PLOG only), "
                "temperature_k, k, reason (not_positive or not_finite), range (stated or window), tmin_k and tmax_k."
            )),
    ApiCode("kinetics_arrhenius_sum_units_differ", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_arrhenius.py",
            shape=Shape.relationship,
            note=(
                "The terms of one sum of Arrhenius terms (a DUPLICATE set, the PLOG entries sharing one pressure, or "
                "the entries of all the terms of a multi_plog record) "
                "state different units of A once an omitted unit takes the record's, or the fit's rate_units. "
                "context carries field, pressure_bar (PLOG only) and units (the distinct values, not_stated for "
                "an omitted one)."
            )),
    ApiCode("kinetics_bath_gas_at_high_pressure_limit", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_bath_gas.py",
            shape=Shape.relationship,
            note=(
                "A bath gas was given for a rate whose pressure_context is high_p_limit, where "
                "it has no meaning. context.field names the bath gas."
            )),
    ApiCode("kinetics_bath_gas_duplicate_species", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_bath_gas.py",
            shape=Shape.relationship,
            note=(
                "Two bath-gas components name the same species (by content, by bundle key, or "
                "after resolving to the same species entry). context.field and context.first "
                "name the two components. Also raised by backend/app/services/kinetics_bath_gas.py."
            )),
    ApiCode("kinetics_bath_gas_mole_fraction_sum", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/kinetics_bath_gas.py",
            shape=Shape.relationship,
            note=(
                "A kinetics bath gas whose mole fractions do not sum to 1 within 1e-9, the same "
                "rule as a network solve's bath gas. context carries the sum and the tolerance."
            )),
    ApiCode("kinetics_declaration_contradicts_record", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/kinetics_declarations.py",
            shape=Shape.relationship),
    ApiCode("kinetics_declaration_invalid", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/kinetics_declarations.py"),
    ApiCode("kinetics_declaration_version_unsupported", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/kinetics_declarations.py"),
    ApiCode("kinetics_determination_invalid", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/kinetics_declarations.py",
            shape=Shape.relationship,
            note="context.missing names direction or source when the record joins a determination without it."),
    ApiCode("kinetics_determination_mismatch", 422, Surface.coded_exception,
            "backend/app/services/kinetics_declaration_resolution.py",
            shape=Shape.relationship,
            note="context.reason names reaction, direction, source, target or role."),
    ApiCode("kinetics_energy_level_contradiction", 422, Surface.coded_exception,
            "backend/app/services/calculation_levels.py",
            shape=Shape.relationship,
            note=(
                "A declared kinetics energy_level_of_theory disagrees with the level of a "
                "linked reactant, product or transition-state energy calculation on a level-identity field, "
                "or the open-shell participants' spin treatments disagree (context.reason is "
                "open_shell_reference_mixed) or a stated spin treatment is not the open-shell reference "
                "(declared_spin_differs; with no open-shell participant it must match the closed-shell ones). "
                "Closed-shell participants do not constrain spin when an open-shell one exists. The kinetics "
                "counterpart of thermo_energy_level_contradiction."
            )),
    ApiCode("kinetics_interpretation_conformer_selection_owner_mismatch", 422, Surface.coded_exception,
            "backend/app/services/calculation_ownership.py",
            shape=Shape.relationship,
            note=(
                "Two raise sites, one repair: cite a conformer record "
                "belonging to the right species entry. The first holds the "
                "resolved selection to the interpretation subject's entry; "
                "the second, added with the locator's conformer_group_ref, "
                "holds the named conformer group to the entry the locator "
                "itself names -- a locator whose two halves contradict each "
                "other. Not a new code, by the argument the sibling "
                "kinetics_interpretation_statmech_owner_mismatch already "
                "carries: context['field'] separates them "
                "(...conformer_selection versus "
                "...conformer_selection.conformer_group_ref) and the "
                "corrective action is the same. 422 and not 404 because "
                "the group exists -- a 404 would tell a depositor to "
                "deposit a row they can already read."
            )),
    ApiCode("kinetics_interpretation_statmech_owner_mismatch", 422, Surface.coded_exception,
            "backend/app/services/calculation_ownership.py",
            shape=Shape.relationship,
            note=(
                "One code, two comparisons: a reactant/product assignment "
                "is held to the participant's species entry and a "
                "transition-state one to the declared TS entry. Not two "
                "entries, because the field and the repair are the same "
                "-- name the statmech belonging to this subject -- and "
                "which owner disagreed is already in context['owner_kind']."
            )),
    ApiCode("kinetics_protocol_calculation_owner_mismatch", 422, Surface.coded_exception,
            "backend/app/services/kinetics_declaration_resolution.py",
            shape=Shape.relationship),
    ApiCode("reaction_reversible_parameter_removed", 422, Surface.coded_exception,
            "backend/app/services/reaction_resolution.py",
            note=(
                "The reversible query parameter of the reaction lookups and the reaction list. A reaction's "
                "identity holds no reversibility; each kinetics record states its own."
            )),
    ApiCode("reactant_side_not_a_side_of_entry", 422, Surface.coded_exception,
            "backend/app/services/kinetics_selection/public.py",
            shape=Shape.relationship,
            note=(
                "A kinetics selection names the side its rate consumes as species-entry refs. They must be one "
                "whole side of the reaction entry; context.sides lists both."
            )),
    ApiCode("species_entry_ref_contradicts_query", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/named_entries.py",
            shape=Shape.relationship,
            note=(
                "reactant_entry_refs / product_entry_refs on the reaction lookups and the reaction and kinetics "
                "searches. A ref's species is not among the SMILES given for its side, more refs are named than the "
                "side's SMILES hold, or the entry is on no side of the reaction the query matches. context carries "
                "side, species_entry_ref and reason (species_not_among_the_side, more_refs_than_the_side_holds or "
                "not_on_the_reaction)."
            )),
    ApiCode("kinetics_selection_population_too_large", 422, Surface.coded_exception,
            "backend/app/services/kinetics_selection/loader.py",
            note="context.visible_candidates and context.limit; the search is refused, never truncated."),
    ApiCode("last_admin_demotion", 409, Surface.message_prefix,
            "backend/app/api/routes/admin.py",
            note=(
                "PATCH /admin/users/{user_id}/role refuses to take admin from the archive's only active admin. No "
                "route grants the role back once nobody holds it, so the request would be unrecoverable through the "
                "API: repair means running scripts/bootstrap_admin.py against the database, which needs shell access "
                "to the host. Shape is a thing, not a relationship -- the code names the whole situation and the "
                "repair (promote someone else first) follows from the name, so there is nothing for context to carry. "
                "The refusal is scoped to the last admin: auth requires is_active and the route requires admin, so "
                "the caller is always an active admin and any demotion of someone else leaves one standing by "
                "construction."
            )),
    ApiCode("last_group_membership", 409, Surface.message_prefix,
            "backend/app/services/contributor_groups.py",
            note="An account keeps at least one group, so ending its only live membership is refused."),
    ApiCode("level_of_theory_handle_conflict", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/handles.py",
            shape=Shape.relationship),
    ApiCode("level_of_theory_method_is_compound", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/fragments/refs.py",
            note=(
                "level_of_theory.method contains '//': an energy//geometry pair (the 'x//y' shorthand some producers use) written as "
                "one method name. That is two ordinary levels of theory; the producer sends the single-point and the "
                "optimization levels as separate calculations. Context carries the field and the value sent."
            )),
    ApiCode("level_of_theory_method_with_composite_scheme", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/composite_scheme_rules.py",
            shape=Shape.relationship,
            note=(
                "A level of theory sent both method and composite_scheme. "
                "Exactly one: a program's own method (a named composite method "
                "is sent by name, with no definition) or a recipe defined "
                "inline."
            )),
    ApiCode("level_of_theory_requires_method_or_composite_scheme", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/composite_scheme_rules.py",
            note=(
                "A level of theory sent neither method nor composite_scheme."
            )),
    ApiCode("limit_too_large", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/common.py",
            shape=Shape.relationship,
            note=(
                "A limit above the hosted cap is recoverable by resending the same query with a smaller page size; a "
                "negative offset is a caller bug. The two have different repairs, so they are separate codes. Unreachable through a GET route "
                "in the shipped configuration, where MAX_LIMIT and public_max_limit are both 200 and Query(le=200) "
                "refuses anything larger first -- reachable through a POST search body, and through any GET on a "
                "deployment that lowers public_max_limit. Published with its limit: context carries limit_max (a "
                "setting) and limit (the caller's own value)."
            )),
    ApiCode("lowest_energy_across_levels", 422, Surface.coded_exception,
            "backend/app/api/routes/lookup.py",
            shape=Shape.relationship,
            note=(
                "/lookup/calculations and /lookup/species-calculation with selection=lowest_energy, when the "
                "calculations that have an energy span more than one level of theory. Absolute energies from "
                "different levels are never compared, so the lookup refuses instead of warning and returning a "
                "winner. context carries the levels found (level_of_theory_ref, method, basis) and the candidate "
                "count; the remedy is to filter to one level or to use a select endpoint."
            )),
    ApiCode("lowest_energy_unavailable", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/species_calculations_search.py",
            note=(
                "Also raised by /lookup/calculations and /lookup/species-calculation (selection=lowest_energy) "
                "when none of the matching calculations has a recorded energy."
            )),
    ApiCode("machine_review_curator_requests_disabled", 403, Surface.coded_exception,
            "backend/app/services/machine_review/jobs.py"),
    ApiCode("machine_review_disabled", 409, Surface.coded_exception,
            "backend/app/services/machine_review/jobs.py"),
    ApiCode("machine_review_job_conflict", 409, Surface.coded_exception,
            "backend/app/services/machine_review/jobs.py",
            shape=Shape.relationship,
            note=(
                "The submission already has a queued or running job. context.open_job holds its status, provider_key, "
                "step_count, cancel_requested, created_at and started_at; GET /machine-review/jobs?submission_id= lists it first."
            )),
    ApiCode("machine_review_job_not_cancellable", 409, Surface.coded_exception,
            "backend/app/services/machine_review/jobs.py"),
    ApiCode("machine_review_job_not_found", 404, Surface.coded_exception,
            "backend/app/services/machine_review/jobs.py"),
    ApiCode("machine_review_job_not_owned", 403, Surface.coded_exception,
            "backend/app/services/machine_review/jobs.py"),
    ApiCode("machine_review_lesson_not_found", 404, Surface.coded_exception,
            "backend/app/services/machine_review/lessons.py"),
    ApiCode("machine_review_lesson_retired", 409, Surface.coded_exception,
            "backend/app/services/machine_review/lessons.py"),
    ApiCode("machine_review_lesson_unknown_check_code", 422, Surface.coded_exception,
            "backend/app/services/machine_review/lessons.py"),
    ApiCode("machine_review_mode_off", 409, Surface.coded_exception,
            "backend/app/services/machine_review/jobs.py"),
    ApiCode("machine_review_not_allowed_for_user", 403, Surface.coded_exception,
            "backend/app/services/machine_review/jobs.py"),
    ApiCode("machine_review_provider_not_configured", 409, Surface.coded_exception,
            "backend/app/services/machine_review/jobs.py"),
    ApiCode("machine_review_remote_runner_unavailable", 409, Surface.coded_exception,
            "backend/app/services/machine_review/jobs.py"),
    ApiCode("manifest_already_frozen", 409, Surface.message_prefix,
            "backend/app/services/release/manifest.py",
            note=(
                "No route reaches it, because POST /publish calls publish_release first and that raises "
                "release_not_draft. The branch is live all the same -- a service-level test calls freeze_manifest "
                "directly -- so it keeps an entry."
            )),
    ApiCode("manifest_not_frozen", 404, Surface.message_prefix,
            "backend/app/api/routes/scientific/releases.py"),
    ApiCode("missing_filter", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/artifacts_search.py"),
    ApiCode("missing_identifier", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/species.py"),
    ApiCode("missing_reaction_search_filter", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/reactions.py"),
    ApiCode("missing_structure_query", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/structure_search.py"),
    ApiCode("missing_version_parent", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/meta.py",
            note=(
                "Shared by /meta/software-versions, /meta/workflow-tool-versions and /species/browse: a version "
                "filter (software_version= / workflow_tool_version=) was supplied without its named parent (software= "
                "/ workflow_tool=). Named which field like missing_identifier does, not a relationship -- there is "
                "nothing on the other side to compare it against."
            )),
    ApiCode("ml_export_all_cap_exceeded", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/ml_dataset.py",
            shape=Shape.relationship,
            note=(
                "The ML surface's own cap, and the same call as its native "
                "sibling export_all_cap_exceeded: context carries cap and "
                "record_type, and the species_entry row count that crossed "
                "it is logged rather than published."
            )),
    ApiCode("ml_export_lot_unresolved", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/ml_dataset.py"),
    ApiCode("ml_export_seed_empty", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/ml_dataset.py"),
    ApiCode("ml_export_seed_unresolved", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/ml_dataset.py"),
    ApiCode("micro_reaction_key_undeclared", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/local_key_codes.py"),
    ApiCode("multiple_structure_queries", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/structure_search.py",
            shape=Shape.relationship,
            note=(
                "An ambiguity code; context['supplied'] names the fields it was ambiguous between. Its neighbour "
                "missing_structure_query stays message_prefix and empty on purpose: it names a thing (no query was "
                "supplied) and the code is the whole message. Also raised by species.py's "
                "_select_browse_structure_query for /species/browse's own (narrower, two-field) "
                "query_smiles/query_smarts ambiguity -- same context shape, same repair (supply one, not both). "
                "missing_structure_query is NOT similarly shared: the browse structure filter is optional, so "
                "supplying neither field is not an error there."
            )),
    ApiCode("n_imag_contradicts_minimum", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/stationary_point.py",
            shape=Shape.relationship),
    ApiCode("network_channel_key_undeclared", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/local_key_codes.py"),
    ApiCode("network_channel_kind_mismatch", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/network_channel_kind.py",
            shape=Shape.relationship,
            note="context names the channel's local key, the supplied kind and the kind derived from its states."),
    ApiCode("network_channel_high_pressure_kinetics_without_ilt", 422, Surface.coded_exception,
            "backend/app/schemas/workflows/network_pdep_upload.py",
            shape=Shape.relationship,
            note="A channel treatment other than inverse_laplace_transform cites a high_pressure_kinetics_ref."),
    ApiCode("network_channel_ilt_kinetics_not_citable", 422, Surface.coded_exception,
            "backend/app/services/network_solve_links.py",
            shape=Shape.relationship,
            note=(
                "The kinetics record a channel treatment cites is rejected or deprecated. "
                "context.review_status says which."
            )),
    ApiCode("network_channel_ilt_kinetics_not_high_pressure_limit", 422, Surface.coded_exception,
            "backend/app/services/network_solve_links.py",
            shape=Shape.relationship,
            note="context carries the cited kinetics ref and its pressure_context."),
    ApiCode("network_channel_ilt_kinetics_reaction_mismatch", 422, Surface.coded_exception,
            "backend/app/services/network_solve_links.py",
            shape=Shape.relationship,
            note="The cited kinetics record is a rate of another reaction than the path's."),
    ApiCode("network_channel_ilt_kinetics_required", 422, Surface.coded_exception,
            "backend/app/schemas/workflows/network_pdep_upload.py",
            shape=Shape.relationship,
            note="An inverse_laplace_transform treatment cites no high_pressure_kinetics_ref."),
    ApiCode("network_channel_treatment_inconsistent", 422, Surface.coded_exception,
            "backend/app/services/network_solve_links.py",
            shape=Shape.relationship,
            note="Two paths that are one reaction through one transition state state different treatments; context names both entries."),
    ApiCode("network_channel_treatment_path_undeclared", 422, Surface.coded_exception,
            "backend/app/schemas/workflows/network_pdep_upload.py",
            shape=Shape.relationship,
            note="context names the channel, micro reaction and transition state keys of the path."),
    ApiCode("network_declaration_invalid", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/network_declarations.py",
            shape=Shape.relationship,
            note="context.field names the declaration (solve.target, determination, ...)."),
    ApiCode("network_declaration_version_unsupported", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/network_declarations.py"),
    ApiCode("network_energy_source_type_mismatch", 422, Surface.coded_exception,
            "backend/app/services/network_energy_sources.py",
            shape=Shape.relationship),
    ApiCode("network_energy_source_subject_mismatch", 422, Surface.coded_exception,
            "backend/app/services/network_energy_sources.py",
            shape=Shape.relationship,
            note=(
                "A network solve's state energy, channel barrier or "
                "well_energy / barrier_energy source link cites a calculation "
                "owned by a subject other than the one the energy is stated for "
                "(a species outside the state, another transition state, or a "
                "species calculation for a barrier). Distinct from "
                "network_energy_source_type_mismatch: that one is about the "
                "calculation's type, this one about whose calculation it is."
            )),
    ApiCode("network_state_energy_sum_mismatch", 422, Surface.coded_exception,
            "backend/app/services/network_energy_sources.py",
            shape=Shape.relationship,
            note=(
                "A network solve's state energy cites one calculation per "
                "participant and contradicts the sum of the stored energies, "
                "weighted by stoichiometry, beyond both printed precision "
                "(max(1e-6, 5e-7 * n) hartree; n = 1 + the sum of the "
                "stoichiometric coefficients on an absolute zero, 2 + both "
                "states' coefficient sums for a difference on a shared "
                "lowest_state / entrance_channel zero) and the honest-rounding "
                "allowance: half of energy_precision_kj_mol (1 kcal/mol when "
                "not stated) per stated energy, plus 1e-6 of the value on an "
                "absolute energy. Between the two the energy is stored as not "
                "compared (stated_precision_unknown) and the upload warns. On "
                "a shared zero any pair of states beyond the allowance refuses; "
                "the context names the outlier (else the state with most bad "
                "pairs) and lists its partners, and with two states either may "
                "be wrong. A sum that cannot be formed is not refused: the "
                "energy is stored as not compared and the upload warns."
            )),
    ApiCode("network_kinetics_batch_evaluate_grid_too_large", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/network_kinetics_batch_evaluate.py",
            shape=Shape.relationship,
            note=(
                "The network-scoped batch evaluate endpoint's own cap, "
                "distinct from network_kinetics_evaluate_grid_too_large: "
                "that one bounds one fit's own (temperature_k x "
                "pressure_bar) grid (reused here unchanged as a per-fit "
                "pre-check) and is raised from network_kinetics.py; this "
                "one bounds fit_count * grid_size, since the batch "
                "endpoint evaluates every stored fit for the network with "
                "no channel filter to shrink fit_count. Context carries "
                "fit_count, grid_size, total_points and cap."
            )),
    ApiCode("network_kinetics_evaluate_grid_too_large", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/network_kinetics.py",
            shape=Shape.relationship,
            note=(
                "Same shape as export_all_cap_exceeded: context carries "
                "grid_size (len(temperature_k) * len(pressure_bar)) and cap "
                "(settings.public_max_limit) so a client can see by how much "
                "it overshot rather than re-deriving the cap from the docs. "
                "Also raised (reused, same code) by "
                "network_kinetics_batch_evaluate.py's per-fit pre-check "
                "ahead of the batch endpoint's own aggregate cap "
                "(network_kinetics_batch_evaluate_grid_too_large)."
            )),
    ApiCode("network_kinetics_evaluate_invalid_point", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/network_kinetics.py",
            note=(
                "Wraps app.chemistry.network_kinetics_eval.KineticsEvaluationError "
                "-- a requested (T, P) point or a stored fit's own bounds are "
                "non-finite/non-positive, so the point cannot be evaluated at "
                "all (distinct from in_range=False, which is a valid "
                "evaluation outside the fit's stated range)."
            )),
    ApiCode("network_kinetics_evaluate_missing_pressure", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/network_kinetics.py"),
    ApiCode("network_kinetics_evaluate_missing_temperature", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/network_kinetics.py"),
    ApiCode("network_kinetics_evaluate_model_kind_not_supported", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/network_kinetics.py",
            note=(
                "network_kinetics.model_kind is tabulated: the record is a table, "
                "which is read, not evaluated; evaluate a fit of its determination."
            )),
    ApiCode("network_kinetics_rate_units_missing", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/network_kinetics.py",
            note=(
                "network_kinetics.rate_units is a nullable column; a row "
                "that never recorded it is refused rather than served with "
                "an unlabeled k, per the unit policy (docs/unit_policy.md)."
            )),
    ApiCode("network_export_body_too_large", 413, Surface.response_literal,
            "backend/app/api/export_limits.py",
            shape=Shape.relationship,
            note=(
                "POST /scientific/networks/{ref}/kinetics/export-selected. Written by NetworkExportBodyLimitMiddleware, "
                "an ASGI middleware, because the cap has to hold before the manifest is parsed. context carries "
                "max_bytes (the selection snapshot bound plus a fixed allowance) and, when the request declared a "
                "Content-Length, given_bytes."
            )),
    ApiCode("network_export_choice_not_allowed", 422, Surface.coded_exception,
            "backend/app/services/network_selection/export.py",
            shape=Shape.relationship,
            note=(
                "context.reason says which: not_the_selected_node, outside_leading_front, administrative_choice_not_accepted (the default), outcome_selects_nothing or not_an_eligible_node. An administrative choice never bypasses a conflict or an empty selection."
            )),
    ApiCode("network_export_manifest_invalid", 422, Surface.coded_exception,
            "backend/app/services/network_selection/export.py",
            shape=Shape.relationship,
            note=(
                "context.reason says which: incomplete, too_large, network_mismatch, request_unreadable, replay_failed or not_a_document. The submitted manifest is checked against its own captured inputs, never only its digest."
            )),
    ApiCode("network_export_manifest_stale", 422, Surface.coded_exception,
            "backend/app/services/network_selection/export.py",
            shape=Shape.relationship,
            note=(
                "context.differs names the sections (network, solves, assessments, decision, outcome, policy, request, read_profile, population, review_states) that differ from what the server holds; run a fresh selection."
            )),
    ApiCode("network_export_representation_choice_invalid", 422, Surface.coded_exception,
            "backend/app/services/network_selection/export.py",
            shape=Shape.relationship,
            note=(
                "context names the duplicated, ineligible, missing and several-per-member choices: exactly one eligible fit for every member, nothing else."
            )),
    ApiCode("network_export_unsupported_form", 422, Surface.coded_exception,
            "backend/app/services/network_selection/export.py",
            shape=Shape.relationship,
            note=(
                "context.forms lists each fit (or species) that cannot be serialised and why; a native export keeps every form. Equation collisions are reported, never added as DUPLICATE."
            )),
    ApiCode("network_selection_population_too_large", 422, Surface.coded_exception,
            "backend/app/services/network_selection/bounds.py",
            shape=Shape.relationship,
            note=(
                "context.bound names which versioned limit was exceeded, with the visible count and the limit; "
                "a count of solves or fits the read profile hides is never reported."
            )),
    ApiCode("network_selection_snapshot_too_large", 422, Surface.coded_exception,
            "backend/app/services/network_selection/bounds.py",
            shape=Shape.relationship),
    ApiCode("network_solve_bath_gas_missing", 422, Surface.coded_exception,
            "backend/app/schemas/workflows/network_pdep_upload.py",
            note="A computed solve states no bath gas; context names the field. A reported solve is not asked."),
    ApiCode("network_solve_method_missing", 422, Surface.coded_exception,
            "backend/app/schemas/workflows/network_pdep_upload.py",
            note="A computed solve states no me_method; context names the field. A reported solve is not asked."),
    ApiCode("network_solve_method_note_missing", 422, Surface.coded_exception,
            "backend/app/schemas/workflows/network_pdep_upload.py",
            note="me_method is 'other' and the solve has no note saying which method; asked of every solve kind."),
    ApiCode("network_solve_reported_requires_literature", 409, Surface.database_constraint,
            "backend/app/scientific_checks/declarations.py"),
    ApiCode("network_solve_software_missing", 422, Surface.coded_exception,
            "backend/app/schemas/workflows/network_pdep_upload.py",
            note=(
                "A computed solve names no software_release, or one with no version; context names the field. "
                "A workflow_tool_release does not stand in for it. A reported solve is not asked."
            )),
    ApiCode("network_solve_transport_no_lennard_jones", 422, Surface.coded_exception,
            "backend/app/services/network_solve_links.py",
            shape=Shape.relationship,
            note="The cited transport record holds no sigma and epsilon."),
    ApiCode("network_solve_transport_not_citable", 422, Surface.coded_exception,
            "backend/app/services/network_solve_links.py",
            shape=Shape.relationship,
            note=(
                "The transport record a solve cites by transport_ref is rejected or deprecated. "
                "context.review_status says which."
            )),
    ApiCode("network_solve_transport_species_mismatch", 422, Surface.coded_exception,
            "backend/app/services/network_solve_links.py",
            shape=Shape.relationship,
            note="The cited transport record belongs to another species entry."),
    ApiCode("network_solve_transport_species_outside_solve", 422, Surface.coded_exception,
            "backend/app/services/network_solve_links.py",
            shape=Shape.relationship,
            note="The species is neither a state participant of the network nor a bath gas of the solve."),
    ApiCode("network_solve_transport_undeclared", 422, Surface.coded_exception,
            "backend/app/services/network_solve_links.py",
            shape=Shape.relationship,
            note="The species has no transport block in the upload and no transport_ref was given."),
    ApiCode("network_state_duplicate_composition", 422, Surface.coded_exception,
            "backend/app/workflows/network_pdep.py",
            shape=Shape.relationship),
    ApiCode("network_state_duplicate_participant", 422, Surface.coded_exception,
            "backend/app/workflows/network_pdep.py",
            shape=Shape.relationship),
    ApiCode("network_state_key_undeclared", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/local_key_codes.py"),
    ApiCode("network_state_surface_mismatch", 422, Surface.coded_exception,
            "backend/app/workflows/network_pdep.py",
            shape=Shape.relationship),
    ApiCode("network_state_surface_undetermined", 422, Surface.coded_exception,
            "backend/app/workflows/network_pdep.py",
            shape=Shape.relationship),
    ApiCode("network_table_axis_units_not_bar_kelvin", 422, Surface.coded_exception,
            "backend/app/schemas/workflows/network_pdep_upload.py",
            shape=Shape.relationship,
            note="context.field names the pressure_units or temperature_units that is not bar or kelvin."),
    ApiCode("network_table_origin_refit", 422, Surface.coded_exception,
            "backend/app/schemas/workflows/network_pdep_upload.py",
            shape=Shape.relationship,
            note="A tabulated record declares fit_origin refit."),
    ApiCode("network_table_point_duplicate", 422, Surface.coded_exception,
            "backend/app/schemas/workflows/network_pdep_upload.py",
            shape=Shape.relationship,
            note="context.field names the repeated point."),
    ApiCode("network_table_point_outside_stated_range", 422, Surface.coded_exception,
            "backend/app/schemas/workflows/network_pdep_upload.py",
            shape=Shape.relationship,
            note="context.field names the point outside the temperature or pressure range the table states."),
    ApiCode("network_table_point_not_positive_finite", 422, Surface.coded_exception,
            "backend/app/schemas/workflows/network_pdep_upload.py",
            shape=Shape.relationship,
            note="context.field names the point whose temperature, pressure or rate is not finite and above zero."),
    ApiCode("network_table_rate_units_contradict_order", 422, Surface.coded_exception,
            "backend/app/schemas/workflows/network_pdep_upload.py",
            shape=Shape.relationship,
            note="The table's rate units are of another order than the source state of its channel."),
    ApiCode("network_table_rate_units_missing", 422, Surface.coded_exception,
            "backend/app/schemas/workflows/network_pdep_upload.py",
            shape=Shape.relationship),
    ApiCode("network_well_not_single_species", 422, Surface.coded_exception,
            "backend/app/workflows/network_pdep.py",
            shape=Shape.relationship),
    ApiCode("no_exact_tag", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "HEAD carries no exact tag; a deposit must be built from a tagged commit. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("non_finite_value", 422, Surface.message_prefix,
            "backend/app/services/release/artifacts.py"),
    ApiCode("not_a_git_repository", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "The repository root is not a git checkout. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("observation_identity_already_set", 422, Surface.message_prefix,
            "backend/app/services/observation_identity_attach.py",
            shape=Shape.thing,
            note=(
                "A curator tried to attach a species-entry identity to a molecular_property_observation that already "
                "carries one. Correction is supersession: deposit a corrected observation instead of repointing this "
                "row."
            )),
    ApiCode("observation_identity_attach_requires_submission", 422, Surface.message_prefix,
            "backend/app/services/observation_identity_attach.py",
            shape=Shape.relationship,
            note=(
                "A curator attach succeeded validation but the observation "
                "is linked to no submission, so there is nowhere to record "
                "the curation fact as a SubmissionAuditEvent -- the attach "
                "is refused rather than silently proceeding without an "
                "audit trail."
            )),
    ApiCode("observation_identity_hint_conflict", 422, Surface.coded_exception,
            "backend/app/services/observation_identity_attach.py",
            shape=Shape.relationship,
            note=(
                "The observation carries its own identity_hint.inchikey and its connectivity block (the InChIKey's "
                "first, hyphen-delimited segment) disagrees with the attach target species's own InChIKey. Only the "
                "connectivity block is compared -- a hint with no stereo layer can still be attached to a stereo-"
                "specific entry (the isomer case this tool is for) -- but a different molecular skeleton is refused "
                "rather than silently attached."
            )),
    ApiCode("observation_identity_target_not_ground_state_minimum", 422, Surface.coded_exception,
            "backend/app/services/observation_identity_attach.py",
            shape=Shape.relationship,
            note=(
                "The target must be a ground-state minimum entry of its species; it need not be the unique one, "
                "because the curator's choice of which entry it is resolves the isomer ambiguity this tool exists "
                "for. An observation carries no stereo/excited-state resolution of its own, so attaching it to a non-"
                "minimum or non-ground-state target would silently claim specificity the source data does not have."
            )),
    ApiCode("observation_rights_basis_incompatible", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard, shape=Shape.relationship,
            note=(
                "A molecular-property observation about a species the release "
                "covers is licensed under a deposit attested for a different "
                "data_license than the release being deposited. Raised by the "
                "publication-deposit builder (backend/scripts/ops/"
                "build_publication_deposit.py) or the deposit service it wraps, "
                "an operator CLI with no HTTP route. No request can receive it. "
                "Catalogued so a client can import the spelling and so the "
                "closure guard checks it still exists; reclassify before "
                "exposing deposit building through an API. Sibling of "
                "rights_basis_incompatible (backend/app/services/release/"
                "curation.py) applied to a record type that is never a release "
                "selection candidate -- molecular_property_observation is not "
                "in SELECTABLE_RECORD_TYPES or CANDIDATE_SOURCES, so the "
                "publish-time gate in curation.py structurally cannot see one; "
                "this is the gate for the one place an observation does travel "
                "under a release's name, the evidence archive bundled into its "
                "deposit."
            )),
    ApiCode("observation_rights_basis_missing", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard, shape=Shape.relationship,
            note=(
                "A molecular-property observation about a species the release "
                "covers is linked to no submission, or to one with no standing "
                "rights attestation. Same operator-CLI-only reach and "
                "reclassify-before-exposing note as "
                "observation_rights_basis_incompatible above."
            )),
    ApiCode("offset_too_large", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/common.py",
            shape=Shape.relationship,
            note=(
                "The sibling of limit_too_large, and the reason they are two codes rather than one: retrying with a "
                "smaller offset returns different rows, so this one is not recoverable by resending. Reachable on any "
                "paginated read against the shipped configuration -- offset carries no upper bound at the route, so "
                "settings.public_max_offset is the only one. context carries offset_max (a setting) and offset (the "
                "caller's own)."
            )),
    ApiCode("output_log_signature_unrecognized", 422, Surface.coded_exception,
            "backend/app/services/artifact_storage.py",
            shape=Shape.relationship),
    ApiCode("output_not_empty", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "The output directory already has content. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("orientation_requires_reaction_sides", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/reactions.py",
            shape=Shape.relationship,
            note=(
                "GET /scientific/reactions/browse with orientation=as_queried or opposite and neither reactant_smiles "
                "nor product_smiles. An orientation is relative to the sides a query names. context carries the "
                "orientation sent."
            )),
    ApiCode("owner_missing", 404, Surface.coded_exception,
            "backend/app/services/scientific_read/calculations.py"),
    ApiCode("parameter_renamed", 422, Surface.coded_exception,
            "backend/app/schemas/reads/removed_parameters.py",
            shape=Shape.relationship,
            note=(
                "temperature_min / temperature_max on the thermo and kinetics reads are refused; the parameters "
                "are coverage_temperature_min_k / coverage_temperature_max_k. They never filtered records; they "
                "set the window temperature_coverage is computed against. context carries the old and the new name."
            )),
    ApiCode("parameter_value_requires_key", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/calculations_search.py"),
    ApiCode("path_search_result_not_found", 404, Surface.coded_exception,
            "backend/app/services/scientific_read/calculation_paths.py"),
    ApiCode("post_search_fields_must_be_in_body", 422, Surface.message_prefix,
            "backend/app/api/routes/scientific/artifacts.py"),
    ApiCode("pressure_alias_conflict", 422, Surface.message_prefix,
            "backend/app/schemas/reads/scientific_kinetics.py",
            shape=Shape.relationship),
    ApiCode("query_timeout", 503, Surface.response_literal,
            "backend/app/api/errors.py"),
    ApiCode("query_too_expensive", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/provenance.py",
            shape=Shape.relationship,
            note=(
                "Published threshold-only. context carries section (which sub-array was the offender) and cap. "
                "len(block) -- how many calculations, geometries, artifacts, conformer groups or atom-map pairs TCKDB "
                "holds for the requested record -- is a count of the corpus, not a property of the caller's request, "
                "so it is logged. A caller who could read it off a cheap refusal would have a row-counting oracle."
            )),
    ApiCode("rate_limit_exceeded", 429, Surface.response_literal,
            "backend/app/api/rate_limit.py"),
    ApiCode("rationale_required", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py"),
    ApiCode("reaction_charge_not_conserved", 422, Surface.coded_exception,
            "backend/app/services/reaction_resolution.py",
            shape=Shape.relationship),
    ApiCode("reaction_entry_null_reaction", 422, Surface.coded_exception,
            "backend/app/services/reaction_resolution.py",
            shape=Shape.relationship),
    ApiCode("reaction_family_conflict", 422, Surface.coded_exception,
            "backend/app/services/reaction_resolution.py",
            shape=Shape.relationship,
            note=(
                "A kinetics upload anchored to an already-deposited reaction entry names a reaction "
                "family other than the one that entry states. context carries recorded_family and "
                "supplied_family only for a side that is a seeded vocabulary name; depositor-supplied "
                "family text is never echoed."
            )),
    ApiCode("reaction_family_near_match", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/reaction_family.py",
            shape=Shape.relationship,
            note=(
                "A reaction family name that is not in the seeded list but is close to one or more listed names, "
                "on a payload that does not set reaction_family_not_listed. context.suggested_families lists up "
                "to three listed names, best first; the name sent travels only under depositor_supplied."
            )),
    ApiCode("reaction_mass_balance_failed", 422, Surface.coded_exception,
            "backend/app/services/reaction_resolution.py",
            shape=Shape.relationship),
    ApiCode("record_deleted", 410, Surface.coded_exception,
            "backend/app/services/record_deletion.py",
            note=(
                "The public ref named a record an admin deleted. 410 rather than 404: the ref existed and will not "
                "come back. context carries record_type, public_ref and deleted_at; the admin's free-text reason "
                "travels only under admin_supplied.reason."
            )),
    ApiCode("record_deletion_cited", 409, Surface.coded_exception,
            "backend/app/services/record_deletion.py",
            shape=Shape.relationship,
            note=(
                "Another record cites the one being deleted. context.cited_by lists each citer's record_type, "
                "public_ref and the table.column that cites it; a citer with no ref of its own (an applied energy correction) "
                "is named by the record it belongs to."
            )),
    ApiCode("record_is_reference_tier", 404, Surface.coded_exception,
            "backend/app/services/scientific_read/reference_tier.py",
            note=(
                "A detail read named a reference-tier record: a product record whose stored evidence basis is not calculations "
                "with output files. Repeat the read with include_reference=true to have it served under reference_record. "
                "context carries record_type and include_with."
            )),
    ApiCode("reference_paging_requires_include_reference", 422, Surface.coded_exception,
            "backend/app/api/routes/scientific/_reference.py",
            note=(
                "reference_offset, reference_limit or reference_cursor was sent without include_reference=true. They page the "
                "reference list, which is returned only with the switch. context carries parameters and include_with."
            )),
    ApiCode("include_reference_needs_scientific_route", 422, Surface.coded_exception,
            "backend/app/api/routes/_legacy_reads.py",
            note=(
                "include_reference=true on a legacy list that returns a bare array: it has no place for a separate reference "
                "list. context carries scientific_route, the route that returns one."
            )),
    ApiCode("record_deletion_in_published_release", 409, Surface.coded_exception,
            "backend/app/services/record_deletion.py",
            shape=Shape.relationship,
            note="context.releases lists the tag and release_ref of each published release selecting the record."),
    ApiCode("record_deletion_type_not_supported", 422, Surface.coded_exception,
            "backend/app/services/record_deletion.py"),
    ApiCode("record_has_no_subject", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py"),
    ApiCode("record_immutable", 409, Surface.response_literal,
            "backend/app/api/errors.py",
            note=(
                "SQLSTATE 55000 from a database guard: an accepted record's science, an append-only table, or a "
                "record-review or record-deletion invariant. The body carries no SQLSTATE, statement, row id or "
                "public ref; the guard's message is logged."
            )),
    ApiCode("record_not_approved", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py"),
    ApiCode("record_has_evidence_gaps", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            note=(
                "Selecting a record for a release, or publishing a release "
                "whose standing selection is a record, that leaves a field "
                "unstated that approval needs (a named evidence gap), "
                "derived from the record's stored columns. Its own code, "
                "and 422 like record_not_approved beside it in the "
                "release-curation family; evidence_gaps_open is the "
                "record-review 409 with a context. "
                "State the field on the record, or select a different "
                "candidate."
            )),
    ApiCode("record_ref_not_selectable", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py"),
    ApiCode("record_subject_mismatch", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            shape=Shape.relationship),
    ApiCode("record_type_not_selectable", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py"),
    ApiCode("reaction_entry_handle_conflict", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/handles.py",
            shape=Shape.relationship),
    ApiCode("reaction_handle_conflict", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/handles.py",
            shape=Shape.relationship),
    ApiCode("reference_conflict", 409, Surface.sqlstate_category,
            "backend/app/api/errors.py",
            shape=Shape.relationship),
    ApiCode("release_artifact_corrupt", 500, Surface.message_prefix,
            "backend/app/api/routes/scientific/releases.py"),
    ApiCode("release_artifact_digest_differs", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "An immutable release artifact re-hashed to a different digest than its manifest records. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("release_manifest_digest_differs", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "The release manifest document re-hashed to a different digest than the row records. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("release_not_draft", 409, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            note=(
                "A published release is immutable and cited; no corrected body makes a second publish or a late "
                "selection succeed, so 409 rather than 422. It raises ReleaseStateConflict, and the route reads the "
                "status off the class."
            )),
    ApiCode("release_not_found", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "No dataset release with the requested tag exists. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("release_not_frozen", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "The release has no immutable manifest yet. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("release_not_published", 409, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            note=(
                "Raised from two modules: curation.py refuses to withdraw or attach a DOI to a release that was never "
                "published, and manifest.py refuses to make one immutable. Both state the same condition, so they share a "
                "code and a status; the curation.py literal is the one the drift guard checks."
            )),
    ApiCode("release_not_verified", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "verify_release reported a problem for the release. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("release_scoping_not_implemented", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/profile.py"),
    ApiCode("release_selection_reference_tier", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            note=(
                "Raised at selection, at supersession and at publish when the record is reference tier (its stored "
                "evidence basis is not a scientific one). It runs before the approval check, so a reference-tier "
                "record is refused under this code and not as record_not_approved. At publish it names the "
                "selection and the record. Select a scientific candidate."
            )),
    ApiCode("release_selects_nothing", 422, Surface.message_prefix,
            "backend/app/services/release/manifest.py"),
    ApiCode("release_tag_taken", 409, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            note=(
                "409 for the same reason as curation_policy_version_conflict: it raises ReleaseStateConflict, which "
                "the route maps to 409. A tag that is taken is taken; there is no corrected body, only a different "
                "tag."
            )),
    ApiCode("release_withdrawn", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "The release has been withdrawn and must not be deposited. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("request_validation_error", 422, Surface.generic_fallback,
            "backend/app/api/errors.py"),
    ApiCode("resource_not_found", 404, Surface.generic_fallback,
            "backend/app/api/errors.py"),
    ApiCode("revision_mismatch", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard, shape=Shape.relationship,
            note=(
                "The database alembic_version differs from the Alembic script head. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("rights_attestation_not_depositor", 403, Surface.message_prefix,
            "backend/app/services/rights.py",
            note=(
                "A depositor_agreement is the depositor's own statement: only "
                "the account that created the submission may record one. A "
                "curator who needs to cover the deposit records one of the "
                "other basis kinds under their own name instead."
            )),
    ApiCode("rights_attestation_requires_curator", 403, Surface.message_prefix,
            "backend/app/services/rights.py"),
    ApiCode("rights_basis_incompatible", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            shape=Shape.relationship,
            note=(
                "Compatibility is an exact, case-insensitive match of the "
                "attested license identifier with the release's data_license. "
                "No lattice: CC0-1.0 does not satisfy a CC-BY-4.0 release, "
                "because deciding that is a legal judgement this code does "
                "not encode."
            )),
    ApiCode("rights_basis_missing", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            shape=Shape.relationship,
            note=(
                "Raised on selection and again at publish. Covers both a "
                "record linked to a submission with no standing attestation "
                "and a record linked to no submission at all: in either case "
                "nobody has agreed to license it, and a release may not."
            )),
    ApiCode("rights_license_blank", 422, Surface.message_prefix,
            "backend/app/services/rights.py"),
    ApiCode("rights_source_terms_required", 422, Surface.message_prefix,
            "backend/app/services/rights.py"),
    ApiCode("scan_result_not_found", 404, Surface.coded_exception,
            "backend/app/services/scientific_read/calculation_paths.py"),
    ApiCode("schema_not_initialized", 503, Surface.response_literal,
            "backend/app/api/routes/health.py"),
    ApiCode("scf_stability_source_calculation_owner_mismatch", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/bundle_source_rules.py",
            shape=Shape.relationship,
            note=(
                "scf_stability.source_calculation_key names a calculation owned by another species entry or "
                "transition state than the calculation carrying the verdict. Reachable on /uploads/computed-reaction, "
                "whose key namespace spans every species and the transition state; the request schema and "
                "services/scf_stability_sources.py raise the same code and context."
            )),
    ApiCode("scf_stability_source_conformer_unanchored", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/bundle_source_rules.py",
            shape=Shape.relationship,
            note=(
                "Exactly one of the calculation carrying an scf_stability verdict "
                "and the job named as having measured it is tied to a conformer, so "
                "the same-conformer rule cannot hold. (Neither tied is an absence "
                "and only warns: scf_stability_source_conformer_unverified.) Said apart from "
                "scf_stability_source_geometry_mismatch, whose truth is that both "
                "are anchored and the anchors differ. Raised by "
                "/uploads/computed-reaction's request schema and by "
                "services/scf_stability_sources.py with the same context."
            )),
    ApiCode("scf_stability_source_cycle", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/bundle_source_rules.py",
            shape=Shape.relationship,
            note=(
                "scf_stability.source_calculation_key links close a ring (a "
                "says b measured it, b says a did). context.cycle lists the "
                "depositor's own keys in order. Raised by both bundle request "
                "schemas and by services/scf_stability_sources.py."
            )),
    ApiCode("scf_stability_source_geometry_mismatch", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/bundle_source_rules.py",
            shape=Shape.relationship,
            note=(
                "The job named by scf_stability.source_calculation_key ran on "
                "another conformer than the calculation carrying the verdict. "
                "The sibling of thermo_sp_geometry_mismatch: one stability "
                "analysis describes one wavefunction at one geometry. Raised "
                "by the request schemas and by "
                "services/scf_stability_sources.py with the same context."
            )),
    ApiCode("selection_already_stands", 409, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            shape=Shape.relationship,
            note=(
                "This and selection_already_superseded are the same refusal seen from the two ends of a chain -- a "
                "row already exists that blocks the write -- so both are 409."
            )),
    ApiCode("selection_already_superseded", 409, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            shape=Shape.relationship,
            note=(
                "Supersession chains stay linear, so the row to replace is the one that currently stands -- a "
                "different URL, not a different body."
            )),
    ApiCode("selection_no_longer_approved", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py"),
    ApiCode("selection_source_withdrawn", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            note=(
                "Raised when a record is selected or superseded in and again when the release is published. It names "
                "the record and each rejected or deprecated record that withdraws it, through a chain of required "
                "sources or directly, by public ref and status. A source that was never approved or was reopened "
                "for review does not raise it."
            )),
    ApiCode("server_response_invalid", 500, Surface.response_literal,
            "backend/app/api/errors.py",
            note=(
                "The server failed its own response model; the request was not at fault. Two sources, one handler: "
                "FastAPI's ResponseValidationError (what a route returned does not fit its response_model) and "
                "ServerFaultRoute, the route class that turns a pydantic ValidationError escaping an endpoint into "
                "ServerFaultError when the failing model is a response or read model (a read model built from a row "
                "that does not fit it); any other model keeps its 422. Fixed text, empty context; the errors go to "
                "the server log. data_integrity_error has its own meaning: a stored row combination the serializer "
                "cannot represent."
            )),
    ApiCode("smiles_too_long", 422, Surface.coded_exception,
            "backend/app/schemas/reads/scientific_kinetics_search.py",
            shape=Shape.relationship,
            note=(
                "Two sites -- this one and the reaction-search twin -- raise the wire package's CodedValidationError "
                "rather than the backend's subclass, because app.schemas.reads sits on the wire side. context carries "
                "max_length (a module constant) and length (the caller's own string, measured). The string is not "
                "echoed."
            )),
    ApiCode("source_pin_missing", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "A required source pin file (environment.yml, uv.lock, Dockerfile, licences, CITATION.cff) is absent. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("sp_energy_component_derived", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/sp_energy_components.py",
            note=(
                "correlation_excluding_triples was sent as a stored "
                "single-point component. It is derived from correlation and "
                "triples under the row's own convention; a composite scheme "
                "term may read it by name, but nothing stores it."
            )),
    ApiCode("sp_energy_component_duplicate", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/sp_energy_components.py"),
    ApiCode("sp_energy_component_not_on_sp", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/sp_energy_components.py",
            note=(
                "sp_energy_components sent on a calculation whose type is not 'sp'. The parts of an electronic energy "
                "belong to the single point that produced them."
            )),
    ApiCode("sp_energy_component_total_mismatch", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/sp_energy_components.py",
            shape=Shape.relationship,
            note=(
                "A 'total' component differs from the single point's electronic_energy_hartree by more than 1e-6 Eh. "
                "Context carries both values and the tolerance."
            )),
    ApiCode("sp_energy_components_do_not_sum", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/sp_energy_components.py",
            shape=Shape.relationship,
            note=(
                "reference + correlation differs from the single point's electronic_energy_hartree by more than 1e-6 "
                "Eh. When a triples component is also sent, reference + correlation + triples may match instead "
                "(programs differ on whether the printed correlation includes (T)). Context carries the values, both "
                "sums and the tolerance. TCKDB compares; it never stores a sum it formed."
            )),
    ApiCode("sp_energy_components_require_energy", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/sp_energy_components.py",
            note=(
                "sp_energy_components sent without the single point's electronic_energy_hartree. The parts come from "
                "the same output as the energy; without it a log could fill the energy after the checks had run."
            )),
    ApiCode("species_entry_handle_conflict", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/handles.py",
            shape=Shape.relationship),
    ApiCode("species_geometry_composition_mismatch", 422, Surface.coded_exception,
            "backend/app/services/species_resolution.py",
            shape=Shape.relationship),
    ApiCode("species_geometry_isotope_mismatch", 422, Surface.coded_exception,
            "backend/app/services/species_resolution.py",
            shape=Shape.relationship),
    ApiCode("species_handle_conflict", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/handles.py",
            shape=Shape.relationship),
    ApiCode("species_key_undeclared", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/local_key_codes.py"),
    ApiCode("species_kind_conflict", 422, Surface.coded_exception,
            "backend/app/services/species_resolution.py",
            shape=Shape.relationship),
    ApiCode("species_multiplicity_parity_mismatch", 422, Surface.coded_exception,
            "backend/app/chemistry/species.py",
            shape=Shape.relationship,
            note=(
                "Raised where a species' identity is resolved when its multiplicity has the parity of its electron "
                "count, counted on the stored structure and the declared charge. context.electron_count and "
                "multiplicity say which; the SMILES is never echoed. A free electron and a pseudo-species are exempt."
            )),
    ApiCode("species_name_duplicate", 409, Surface.message_prefix,
            "backend/app/services/species_name_curation.py",
            note="The species already has a live name with the same normalised form; a retired name does not count."),
    ApiCode("species_name_invalid", 422, Surface.coded_exception,
            "backend/app/services/species_name_curation.py",
            note=(
                "The name is empty, over 128 characters, holds a character a name search could not send, or has no "
                "letter or digit."
            )),
    ApiCode("species_name_query_invalid", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/species_name_search.py"),
    ApiCode("species_smiles_charge_mismatch", 422, Surface.coded_exception,
            "backend/app/chemistry/species.py",
            shape=Shape.relationship),
    ApiCode("species_smiles_dative_acceptor_hydrogens", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/chemistry/smiles_reading.py",
            shape=Shape.relationship,
            note=(
                "Raised where a depositor's SMILES text becomes a molecule when the acceptor of a dative bond is "
                "written without brackets and its hydrogen count differs from the reading without the bond, since "
                "RDKit counts a dative bond toward the acceptor's valence. A dative N->O is exempt: it is stored "
                "as [N+][O-]. Text TCKDB stored is read without this check, since RDKit writes N->[BH2] as B<-N. "
                "context.acceptor_element, context.acceptor_hydrogens and "
                "context.acceptor_hydrogens_without_dative describe the first such acceptor; the SMILES is never "
                "echoed."
            )),
    ApiCode("species_smiles_hydrogen_dative_donor", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/chemistry/smiles_reading.py",
            shape=Shape.relationship,
            note=(
                "Raised where a depositor's SMILES text becomes a molecule when a dative bond is donated by a "
                "hydrogen with formal charge 0 or above, which has no lone pair; a hydride may donate. The advice "
                "is to leave that contact out of the SMILES. "
                "context.hydrogen_donor_charges lists the donors' charges; the SMILES is never echoed."
            )),
    ApiCode("species_smiles_hydrogen_folded", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/chemistry/smiles_reading.py",
            shape=Shape.relationship,
            note=(
                "Raised where a depositor's SMILES text becomes a molecule (the identity chokepoint) and on a "
                "species or transition-state unmapped_smiles, when RDKit's default reading drops a charge, a "
                "non-single bond or an atom written on a hydrogen. context.readable_with_hydrogens, "
                "hydrogen_charges, hydrogen_bonds and hydrogen_atoms_dropped say what was lost; the SMILES is "
                "never echoed. context.isotope_blind is true when the loss only appears once the hydrogen isotope "
                "labels are removed, as the species row stores it. Reads treat such a text as unparseable."
            )),
    ApiCode("species_stereo_contradiction", 422, Surface.coded_exception,
            "backend/app/chemistry/stereo.py",
            shape=Shape.relationship),
    ApiCode("species_stereo_label_invalid", 422, Surface.coded_exception,
            "backend/app/chemistry/stereo.py",
            shape=Shape.relationship),
    ApiCode("species_stereo_on_non_element_bond", 422, Surface.coded_exception,
            "backend/app/chemistry/stereo_union.py",
            shape=Shape.relationship),
    ApiCode("state_conflict", 409, Surface.sqlstate_category,
            "backend/app/api/errors.py",
            shape=Shape.relationship),
    ApiCode("statmech_calculation_key_undeclared", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/local_key_codes.py"),
    ApiCode("statmech_energy_level_ambiguous", 422, Surface.coded_exception,
            "backend/app/services/calculation_levels.py",
            shape=Shape.relationship,
            note=(
                "Two or more linked 'sp' calculations (a multi-conformer "
                "ensemble's per-conformer single points) disagree on "
                "level of theory, so this statmech record's energy level "
                "has no single answer -- distinct from "
                "statmech_energy_level_contradiction (a declared level "
                "disagreeing with what IS agreed) because here nothing "
                "the depositor declared is at fault; the linked sps "
                "themselves disagree."
            )),
    ApiCode("statmech_energy_level_contradiction", 422, Surface.coded_exception,
            "backend/app/services/calculation_levels.py",
            shape=Shape.relationship,
            note=(
                "A declared statmech energy_level_of_theory disagrees "
                "with the linked 'sp' calculation's own level -- distinct "
                "from statmech_energy_level_requires_sp (no 'sp' linked "
                "at all) because the repair differs: here the depositor "
                "must reconcile two levels they already named, there they "
                "must supply a missing calculation."
            )),
    ApiCode("statmech_energy_level_requires_sp", 422, Surface.coded_exception,
            "backend/app/services/calculation_levels.py",
            shape=Shape.relationship),
    ApiCode("statmech_energy_sp_and_composite_linked", 422, Surface.coded_exception,
            "backend/app/services/calculation_levels.py",
            shape=Shape.relationship,
            note=(
                "A statmech record links both an 'sp' and a 'composite' as its energy. A record has one energy."
            )),
    ApiCode("statmech_role_duplicate", 422, Surface.coded_exception,
            "backend/app/services/calculation_levels.py",
            shape=Shape.relationship),
    ApiCode("statmech_source_calculation_owner_mismatch", 422, Surface.coded_exception,
            "backend/app/services/calculation_ownership.py",
            shape=Shape.relationship),
    ApiCode("statmech_source_role_type_mismatch", 422, Surface.coded_exception,
            "backend/app/services/statmech_resolution.py",
            shape=Shape.relationship),
    ApiCode("statmech_sp_geometry_mismatch", 422, Surface.coded_exception,
            "backend/app/services/calculation_levels.py",
            shape=Shape.relationship),
    ApiCode("statmech_subject_not_exactly_one", 409, Surface.database_constraint,
            "backend/app/scientific_checks/declarations.py"),
    ApiCode("statmech_torsion_scan_calculation_owner_mismatch", 422, Surface.coded_exception,
            "backend/app/services/calculation_ownership.py",
            shape=Shape.relationship),
    ApiCode("statmech_model_declaration_invalid", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/statmech_declarations.py"),
    ApiCode("statmech_model_declaration_mismatch", 422, Surface.coded_exception,
            "backend/app/services/statmech_declaration_resolution.py",
            shape=Shape.relationship,
            note=(
                "context.reason names owner, scope, basin, determination, member_owner, source_owner, "
                "source_geometry or source_type."
            )),
    ApiCode("statmech_model_declaration_version_unsupported", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/statmech_declarations.py"),
    ApiCode("structure_finding_adjudication_needs_target", 422, Surface.coded_exception,
            "backend/app/services/structure_evidence_finding.py"),
    ApiCode("structure_finding_already_settled", 422, Surface.coded_exception,
            "backend/app/services/structure_evidence_finding.py",
            shape=Shape.relationship,
            note='context names the finding and the adjudication that already corrected it.'),
    ApiCode("structure_finding_correction_needs_adjudication", 422, Surface.coded_exception,
            "backend/app/services/structure_evidence_finding.py"),
    ApiCode("structure_finding_correction_subject_mismatch", 422, Surface.coded_exception,
            "backend/app/services/structure_evidence_finding.py",
            shape=Shape.relationship),
    ApiCode("structure_finding_dismissal_needs_target", 422, Surface.coded_exception,
            "backend/app/services/structure_evidence_finding.py",
            note='A does_not_invalidate ruling withdraws an earlier finding, so it is an adjudication naming that finding.'),
    ApiCode("structure_finding_literature_unidentified", 422, Surface.coded_exception,
            "backend/app/services/structure_evidence_finding.py",
            note='A cited paper must carry a DOI or an ISBN.'),
    ApiCode("structure_finding_rationale_required", 422, Surface.coded_exception,
            "backend/app/services/structure_evidence_finding.py"),
    ApiCode("structure_finding_reference_invalid", 422, Surface.coded_exception,
            "backend/app/services/structure_evidence_finding.py"),
    ApiCode("structure_finding_reference_not_found", 404, Surface.coded_exception,
            "backend/app/services/structure_evidence_finding.py"),
    ApiCode("structure_finding_role_mismatch", 422, Surface.coded_exception,
            "backend/app/services/structure_evidence_finding.py",
            shape=Shape.relationship,
            note='A role is named exactly for a role_invalidation finding.'),
    ApiCode("structure_finding_scope_subject_mismatch", 422, Surface.coded_exception,
            "backend/app/services/structure_evidence_finding.py",
            shape=Shape.relationship,
            note='context names the scope, the prefix it expects and the prefix supplied.'),
    ApiCode("structure_finding_subject_not_found", 404, Surface.coded_exception,
            "backend/app/services/structure_evidence_finding.py"),
    ApiCode("structure_selection_evidence_too_large", 422, Surface.coded_exception,
            "backend/app/services/structure_selection/bounds.py",
            shape=Shape.relationship,
            note="context names the bound, the visible count, the limit and the bounds version; nothing was assessed."),
    ApiCode("structure_selection_manifest_too_large", 422, Surface.coded_exception,
            "backend/app/services/structure_selection/bounds.py",
            shape=Shape.relationship,
            note="context names the bound, the size, the limit and the bounds version; no decision is returned without its whole manifest."),
    ApiCode("structure_selection_population_too_large", 422, Surface.coded_exception,
            "backend/app/services/structure_selection/bounds.py",
            shape=Shape.relationship,
            note="context names the bound, the visible count, the limit and the bounds version; nothing was assessed."),
    ApiCode("structure_selection_traversal_too_deep", 422, Surface.coded_exception,
            "backend/app/services/structure_selection/bounds.py",
            shape=Shape.relationship,
            note="A required dependency traversal continues past the depth limit; completeness cannot be claimed."),
    ApiCode("structure_selection_unsupported", 422, Surface.coded_exception,
            "backend/app/services/structure_selection/bounds.py",
            shape=Shape.relationship,
            note="context.reason names what this release does not evaluate."),
    ApiCode("relative_conformer_energy_compare_identical_protocols", 422, Surface.coded_exception,
            "backend/app/services/relative_conformer_energy/compare.py",
            shape=Shape.relationship,
            note=(
                "The candidate and the reference name the same canonical level (two spellings, such as a merged lot_ and the "
                "one it was merged into, are one) and narrow it by the same recipe facts. Decided after the entry, the "
                "levels and the conformer refs are resolved, so an unknown or hidden one is its usual 404 first; no energy "
                "was read and nothing was compared."
            )),
    ApiCode("relative_conformer_energy_population_too_large", 422, Surface.coded_exception,
            "backend/app/services/relative_conformer_energy/bounds.py",
            shape=Shape.relationship,
            note="context names the bound, the visible count, the limit and the bounds version; nothing was assessed."),
    ApiCode("relative_conformer_energy_scope_owner_mismatch", 422, Surface.coded_exception,
            "backend/app/services/relative_conformer_energy/public.py",
            shape=Shape.relationship,
            note=(
                "context.field names the ref (reference_conformer_ref or member_refs) that the caller may see but that "
                "belongs to another species entry than the path's. A ref the read profile hides, or that names nothing, "
                "is the 404 handle_not_found instead; the owner is never named."
            )),
    ApiCode("relative_conformer_energy_unsupported", 422, Surface.coded_exception,
            "backend/app/services/relative_conformer_energy/bounds.py",
            shape=Shape.relationship,
            note="context.reason names what this release does not evaluate (deferred_energy_kind, deferred_certificate)."),
    ApiCode("statmech_selection_bound_exceeded", 422, Surface.coded_exception,
            "backend/app/services/statmech_selection/vocabulary.py",
            shape=Shape.relationship,
            note="context names the bound, the observed size, the limit and the bounds version; nothing was assessed."),
    ApiCode("statmech_selection_scope_owner_mismatch", 422, Surface.coded_exception,
            "backend/app/services/statmech_selection/public.py",
            shape=Shape.relationship,
            note=(
                "context.field names the scope ref (conformer_group_ref, determination_ref, ensemble_declaration_ref or "
                "reference_model_ref) that the caller may see but that belongs to another entry than the target. A ref the "
                "read profile hides, or that names nothing, is the 404 handle_not_found instead; the owner is never named."
            )),
    ApiCode("statmech_selection_unsupported", 422, Surface.coded_exception,
            "backend/app/services/statmech_selection/bounds.py",
            shape=Shape.relationship,
            note="context.reason names what this release does not evaluate."),
    ApiCode("structure_declaration_invalid", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/structure_declarations.py"),
    ApiCode("structure_declaration_version_unsupported", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/structure_declarations.py"),
    ApiCode("structure_determination_invalid", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/structure_declarations.py",
            shape=Shape.relationship,
            note=(
                "A determination contradicts itself: a quantity without its energy convention (or the reverse), "
                "no energy source for a stated quantity, a repeated (role, calculation) source, or no source "
                "attribution."
            )),
    ApiCode("structure_determination_mismatch", 422, Surface.coded_exception,
            "backend/app/services/structure_determination_resolution.py",
            shape=Shape.relationship,
            note=(
                "context.reason names target (the kind does not fit the upload's owner), owner (a pinned "
                "calculation belongs to another subject), observation (a basin claim pins a calculation anchored "
                "to another observation), geometry (the pinned calculation has no single geometry on the side "
                "named, or the evaluated geometry is read from a calculation the determination does not pin) or "
                "content (the same determination key was stated with different content)."
            )),
    ApiCode("stored_species_smiles_unparseable", 422, Surface.coded_exception,
            "backend/app/services/reaction_resolution.py"),
    ApiCode("subject_type_mismatch", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            shape=Shape.relationship),
    ApiCode("submission_approval_blocked", 409, Surface.message_prefix,
            "backend/app/services/submission.py",
            shape=Shape.relationship,
            note=(
                "POST /submissions/{id}/approve when a linked record cannot "
                "move to approved (it is rejected), references a rejected "
                "identity record, or was deposited by the approving curator, "
                "or a record of the superseded submission cannot move to "
                "deprecated (it is under_review). Nothing is written, and "
                "every blocking record is listed. context carries "
                "submission_ref and blocking_records, each with record_type, "
                "record_ref, review_status and target_status (approved or "
                "deprecated); the second and third kind also carry "
                "refusal_code (identity_record_rejected or "
                "record_self_approval), and the first of them its "
                "identity_records. GET /submissions/{id}/approval-plan lists "
                "the same records."
            )),
    ApiCode("submission_rejection_blocked", 409, Surface.message_prefix,
            "backend/app/services/submission.py",
            shape=Shape.relationship,
            note=(
                "POST /submissions/{id}/reject when a record to reject is "
                "approved or deprecated: neither status can move to rejected. "
                "Nothing is written. context carries submission_ref and "
                "blocking_records, each with record_type, record_ref, "
                "review_status and target_status (rejected); move each one to "
                "under_review, then reject."
            )),
    ApiCode("submission_self_approval", 403, Surface.message_prefix,
            "backend/app/services/submission.py",
            shape=Shape.relationship,
            note=(
                "POST /submissions/{id}/approve by the account that uploaded "
                "the submission. context carries submission_ref."
            )),
    ApiCode("submission_supersede_not_owner", 403, Surface.message_prefix,
            "backend/app/services/submission.py",
            note=(
                "The caller must have created both submissions, or hold the "
                "curator or admin role: the rule every submission read "
                "applies, applied to each of the two. One code for either "
                "submission, deliberately: the caller named both refs and "
                "already knows which one they did not create."
            )),
    ApiCode("record_not_found", 404, Surface.coded_exception,
            "backend/app/api/routes/record_reviews.py",
            note=(
                "PATCH /record-reviews names a (record_type, record_id) that "
                "does not exist. context carries record_type."
            )),
    ApiCode("record_self_approval", 403, Surface.message_prefix,
            "backend/app/services/record_review.py",
            shape=Shape.relationship,
            note=(
                "PATCH /record-reviews to approved. A submission approval "
                "that reaches such a record is refused as "
                "submission_approval_blocked. Owned "
                "records (thermo, kinetics, calculation and the like) are "
                "judged on the record's own created_by and the review row's, "
                "and on linked-submission uploaders only when both are NULL "
                "(a link can merely cite another account's record); any "
                "depositor is refused. The shared identities (species, "
                "reaction, species_entry, conformer_group) are judged on "
                "every signal and refused only to their sole depositor, so "
                "deposit order does not decide. A record the bulk submission "
                "path re-stamps while already approved is returned untouched "
                "and not judged again. "
                "context carries record_type and record_ref."
            )),
    ApiCode("record_type_not_reviewable", 422, Surface.coded_exception,
            "backend/app/api/routes/record_reviews.py",
            note=(
                "PATCH /record-reviews on record_type=artifact: an artifact "
                "is contribution evidence and never has a review row."
            )),
    ApiCode("approved_record_basis_lost", 409, Surface.message_prefix,
            "backend/app/services/evidence_basis.py",
            shape=Shape.relationship,
            note=(
                "A write that would leave an approved statmech, thermo, "
                "kinetics, transport or network solve record without "
                "calculations and output files for every required role. It "
                "is reached when rows the record rests on were changed outside "
                "the API (an output file row removed in the database) and a "
                "later write derives the basis again, such as attaching an "
                "artifact to one of its calculations. Nothing is written; "
                "move the record out of approved first. "
                "context carries records, each with record_type, record_ref "
                "and the evidence_basis the record would be left with."
            )),
    ApiCode("identity_record_rejected", 409, Surface.message_prefix,
            "backend/app/services/record_review.py",
            shape=Shape.relationship,
            note=(
                "PATCH /record-reviews moving a record to under_review "
                "or approved, from any status, while an identity record it "
                "references (a species entry, conformer group, reaction "
                "entry, ...) is "
                "rejected. Nothing is written; reopen those identity records "
                "first, each on its own, since neither a reopening nor an "
                "approval reaches them. A submission approval that reaches "
                "such a record is refused as submission_approval_blocked. "
                "context carries record_type, "
                "record_ref and identity_records, each with record_type and "
                "record_ref, sorted."
            )),
    ApiCode("reference_record_not_approvable", 409, Surface.message_prefix,
            "backend/app/services/record_review.py",
            shape=Shape.relationship,
            note=(
                "PATCH /record-reviews moving a statmech, thermo, kinetics, "
                "transport or network solve record to approved when it is "
                "not backed by calculations with output files for every "
                "required role. The basis is derived again inside the "
                "request. under_review, rejected and deprecated stay open. "
                "context carries record_type, record_ref and evidence_basis "
                "(none, partial_calculations or calculations). POST "
                "/submissions/{id}/approve does not return it: it leaves "
                "such a record as it is and lists it in skipped_records."
            )),
    ApiCode("evidence_gaps_open", 409, Surface.message_prefix,
            "backend/app/services/record_review.py",
            shape=Shape.relationship,
            note=(
                "PATCH /record-reviews moving a statmech, thermo, kinetics, "
                "transport or network solve record to approved while it "
                "leaves a field unstated that approval needs: a thermo "
                "record with no thermodynamic target "
                "(thermo_target_not_stated), or with enthalpy values and no "
                "enthalpy reference (thermo_enthalpy_reference_not_stated), or a "
                "kinetics record with no saddle point that leaves out what its "
                "method needs (kinetics_barrierless_*). The "
                "gaps are derived again inside the request, after the "
                "evidence basis is judged. State the field, then approve; "
                "under_review, rejected and deprecated stay open. A "
                "record that is approved already keeps its approval. "
                "context carries record_type, record_ref and evidence_gaps "
                "(the codes). POST /submissions/{id}/approve does not "
                "return it: it leaves such a record as it is and lists it "
                "in skipped_records with reason evidence_gaps_open."
            )),
    ApiCode("required_sources_not_approved", 409, Surface.message_prefix,
            "backend/app/services/record_review.py",
            shape=Shape.relationship,
            note=(
                "PATCH /record-reviews moving a statmech, thermo, kinetics, "
                "transport or network solve record to approved is refused "
                "unless every source it rests on is approved at that moment: "
                "a calculation it cites "
                "in a role its evidence reads, a statmech it cites, its "
                "transition-state entry, for a network solve the "
                "high-pressure-limit kinetics its channel treatments cite, or, "
                "for a kinetics record fitted from a network solve, that solve. "
                "Identities (species entry, conformer group, reaction entry, "
                "network, a solve's cited transport records) never gate. A "
                "record that is approved already is not asked again, whatever "
                "became of its sources. The "
                "context carries record_type, record_ref and "
                "required_sources, each source as record_type, record_ref, "
                "role and review_status. Approve the sources, then the "
                "record; a source that can never be approved (a "
                "reference-only statmech, a reported network solve) leaves "
                "the record unapproved. POST /submissions/{id}/approve does not return it: "
                "it approves sources before the records resting on them and "
                "lists a record whose sources stay open in skipped_records "
                "with reason required_sources_not_approved. A write that "
                "bypasses the service is refused at commit with the same code, "
                "and its context then carries only record_type and record_ref."
            )),
    ApiCode("submission_has_no_approvable_record", 409, Surface.message_prefix,
            "backend/app/services/submission.py",
            shape=Shape.relationship,
            note=(
                "POST /submissions/{id}/approve when nothing the submission "
                "links can be approved: every link is a statmech, thermo, "
                "kinetics, transport or network solve record that is not backed "
                "by calculations with output files for every required role "
                "or leaves a field unstated that approval needs. A "
                "linked record that is already approved counts as one that "
                "can be, so such a submission closes instead, with "
                "approved_record_count 0. Nothing is written on the refusal. "
                "context carries submission_ref and blocking_records, each "
                "with record_type, record_ref, evidence_basis and "
                "evidence_gaps."
            )),
    ApiCode("submission_review_incomplete", 409, Surface.message_prefix,
            "backend/app/services/submission_approval_sample.py",
            shape=Shape.relationship,
            note=(
                "POST /submissions/{id}/approve while a record the approval "
                "requires checked is unchecked: every linked record when the "
                "submission links fewer than 20, otherwise every flagged "
                "record and a fixed sample of the unflagged ones. Raised after "
                "submission_approval_blocked and "
                "submission_has_no_approvable_record. Nothing is written. "
                "context carries submission_ref, rule, required_count, "
                "unchecked_count and unchecked_records, each with record_type, "
                "record_ref (when the record has one) and reason."
            )),
    ApiCode("record_self_check", 403, Surface.message_prefix,
            "backend/app/services/record_review.py",
            shape=Shape.relationship,
            note=(
                "POST /record-reviews/{type}/{id}/check by a curator the "
                "self-approval rule marks as a depositor of the record. "
                "context carries record_type and record_ref."
            )),
    ApiCode("superseded_record_not_approvable", 409, Surface.message_prefix,
            "backend/app/services/record_review.py",
            shape=Shape.relationship,
            note=(
                "Re-approving a record that a currently approved record "
                "replaces: through a supersession edge, or because a "
                "submission that supersedes its submission links an approved "
                "record of the same type and subject. Supersession is the "
                "correction path, so the replaced record stays deprecated; "
                "approve its replacement instead. Only the approved "
                "target is refused: under_review, rejected and deprecated stay "
                "open. context carries record_type and the public refs "
                "(record_ref, superseded_by_ref where the type has one). Seen "
                "on PATCH /record-reviews only: POST /submissions/{id}/approve "
                "never returns it, because it leaves a replaced member "
                "deprecated and lists it in the curator_approved audit "
                "event's details_json (skipped_superseded_records)."
            )),
    ApiCode("supersedes_same_record", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            shape=Shape.relationship),
    ApiCode("tckdb_client_version_invalid", 426, Surface.detail_object,
            "backend/app/api/client_version.py"),
    ApiCode("tckdb_client_version_missing", 426, Surface.detail_object,
            "backend/app/api/client_version.py"),
    ApiCode("tckdb_client_version_unsupported", 426, Surface.detail_object,
            "backend/app/api/client_version.py",
            shape=Shape.relationship),
    ApiCode("term_symbol_invalid", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/electronic_state.py",
            note="context names the field, the accepted shapes and the length cap; the refused value is never echoed."),
    ApiCode("thermo_declaration_invalid", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/thermo_declarations.py",
            note="A declaration that skipped request validation (model_construct) and fails it in a service: unrecognised target kind, or an invalid protocol."),
    ApiCode("thermo_declared_by_record_incoherent", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/thermo_declarations.py",
            shape=Shape.relationship,
            note="A target declared by chemkin_format on a record that is not gas phase or has no NASA-7 block."),
    ApiCode("thermo_declared_by_target_incoherent", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/thermo_declarations.py",
            shape=Shape.relationship,
            note="A target declared by chemkin_format whose kind is not equilibrium_ensemble."),
    ApiCode("thermo_energy_level_ambiguous", 422, Surface.coded_exception,
            "backend/app/services/calculation_levels.py",
            shape=Shape.relationship,
            note=(
                "Thermo's mirror of statmech_energy_level_ambiguous -- "
                "same rule (app/services/calculation_levels.py), own "
                "code per product per the house convention."
            )),
    ApiCode("thermo_energy_level_contradiction", 422, Surface.coded_exception,
            "backend/app/services/calculation_levels.py",
            shape=Shape.relationship,
            note=(
                "Thermo's mirror of statmech_energy_level_contradiction -- "
                "same rule (app/services/calculation_levels.py), own code "
                "per product per the house convention "
                "(statmech_source_role_type_mismatch / "
                "thermo_source_role_type_mismatch) so a client branching "
                "on code never has to know which product it asked about."
            )),
    ApiCode("thermo_energy_level_requires_sp", 422, Surface.coded_exception,
            "backend/app/services/calculation_levels.py",
            shape=Shape.relationship),
    ApiCode("thermo_energy_sp_and_composite_linked", 422, Surface.coded_exception,
            "backend/app/services/calculation_levels.py",
            shape=Shape.relationship,
            note=(
                "Thermo's mirror of statmech_energy_sp_and_composite_linked -- "
                "same rule (app/services/calculation_levels.py), own code per "
                "product per the house convention."
            )),
    ApiCode("thermo_protocol_calculation_owner_mismatch", 422, Surface.coded_exception,
            "backend/app/services/thermo_declaration_resolution.py",
            shape=Shape.relationship,
            note="A protocol's supporting calculation belongs to another species entry; distinct from the thermo source-link code."),
    ApiCode("thermo_protocol_version_unsupported", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/thermo_declarations.py"),
    ApiCode("thermo_recipe_name_listed", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/thermo_declarations.py",
            note="recipe.other_name spells a listed recipe (G3, G4, G4(MP2), G4(complete)); context names the enum member to use."),
    ApiCode("thermo_role_duplicate", 422, Surface.coded_exception,
            "backend/app/services/calculation_levels.py",
            shape=Shape.relationship),
    ApiCode("thermo_source_calculation_owner_mismatch", 422, Surface.coded_exception,
            "backend/app/services/calculation_ownership.py",
            shape=Shape.relationship),
    ApiCode("thermo_source_role_type_mismatch", 422, Surface.coded_exception,
            "backend/app/workflows/thermo.py",
            shape=Shape.relationship),
    ApiCode("thermo_sp_geometry_mismatch", 422, Surface.coded_exception,
            "backend/app/services/calculation_levels.py",
            shape=Shape.relationship),
    ApiCode("thermo_statmech_owner_mismatch", 422, Surface.coded_exception,
            "backend/app/services/calculation_ownership.py",
            shape=Shape.relationship,
            note=(
                "The ownership family's first code over a cited row that "
                "is not a calculation. Distinct from "
                "thermo_source_calculation_owner_mismatch because the "
                "field is: existing_statmech_id names a partition "
                "function, source_calculations name jobs, and a depositor "
                "repairs them in different places."
            )),
    ApiCode("thermo_selection_population_too_large", 422, Surface.coded_exception,
            "backend/app/schemas/reads/scientific_thermo_selection.py",
            shape=Shape.relationship,
            note=(
                "More than 500 thermo records are visible to the caller under the effective read profile "
                "and review floor, so a selection is refused rather than made from part of them. Counts "
                "visible records only: it cannot reveal ones the profile hides."
            )),
    ApiCode("thermo_selection_condition_conflict", 422, Surface.coded_exception,
            "backend/app/schemas/reads/scientific_thermo_selection.py",
            shape=Shape.relationship,
            note=(
                "A thermo-selection request whose temperature or phase contradicts "
                "formation_enthalpy_298k (298.15 K, gas). Refused rather than normalised."
            )),
    ApiCode("thermo_target_group_not_allowed", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/thermo_declarations.py",
            shape=Shape.relationship,
            note="An equilibrium_ensemble target that names a group is refused, not ignored."),
    ApiCode("thermo_target_group_owner_mismatch", 422, Surface.coded_exception,
            "backend/app/services/thermo_declaration_resolution.py",
            shape=Shape.relationship,
            note="The group exists but belongs to another species entry; not unknown_conformer_group_ref."),
    ApiCode("thermo_target_group_required", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/thermo_declarations.py",
            shape=Shape.relationship),
    ApiCode("too_many_element_symbols", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/species.py",
            shape=Shape.relationship,
            note=(
                "/species/browse's elements= composition filter. Same cap family as limit_too_large / "
                "offset_too_large: a cap refusal that does not state the limit is un-actionable. context carries "
                "max_elements (the configured cap, a module constant here rather than a setting) and elements_count "
                "(the caller's own comma-separated symbol count). Each additional symbol adds one more unindexed per-"
                "row cartridge regex on a public, unauthenticated endpoint; see MAX_ELEMENT_SYMBOLS in "
                "app/schemas/reads/_field_bounds.py."
            )),
    ApiCode("thermo_upload_incompatible", 422, Surface.message_prefix,
            "backend/app/services/contribution_bundle_export.py",
            reach=Reach.guard,
            note=(
                "Raised by local contribution-bundle export and the read-only "
                "compatibility inventory, neither of which is exposed as an "
                "HTTP route. No current request can receive it. The local "
                "exception includes the stable thermo reference and validation "
                "reasons; archive recovery remains available. Reclassify before "
                "exposing upload-equivalent export through an API."
            )),
    ApiCode("thermoml_doi_conflict", 422, Surface.coded_exception,
            "backend/app/api/routes/uploads.py",
            shape=Shape.relationship,
            note=(
                "POST /uploads/thermoml. context carries declared_doi (the request's own doi field, if given) and "
                "file_doi (the uploaded document's own Citation/sDOI) -- the two things that disagreed. Raised via "
                "ThermoMLDoiConflictError from app.services.thermoml_cp_import before anything is written."
            )),
    ApiCode("thermoml_file_too_large", 422, Surface.coded_exception,
            "backend/app/api/routes/uploads.py",
            shape=Shape.relationship,
            note=(
                "POST /uploads/thermoml. Cap family. context carries max_bytes (the configured cap, reused from "
                "app.services.artifact_storage.MAX_ARTIFACT_BYTES -- no second size policy for one more upload route) "
                "and, once decoded, given_bytes -- a property of the one file the caller uploaded, not a measurement "
                "of how much data exists server-side."
            )),
    ApiCode("thermoml_invalid_base64", 422, Surface.coded_exception,
            "backend/app/api/routes/uploads.py",
            note=(
                "POST /uploads/thermoml. content_base64 did not decode; raised before any size check that assumes "
                "decoded bytes."
            )),
    ApiCode("thermoml_no_supported_content", 422, Surface.coded_exception,
            "backend/app/api/routes/uploads.py",
            note=(
                "POST /uploads/thermoml. A schema-valid "
                "ThermoML document mapped zero Cp(T) payloads (e.g. "
                "liquid-only or mixture-only content) -- refused before "
                "any custody, literature or object-store write, rather "
                "than silently opening an empty submission. context.reasons "
                "carries the mapping report's unsupported/rejected reasons."
            ),
            shape=Shape.relationship),
    ApiCode("thermoml_schema_invalid", 422, Surface.coded_exception,
            "backend/app/api/routes/uploads.py",
            note=(
                "POST /uploads/thermoml. The uploaded document failed XSD validation "
                "(app.importers.thermoml.validate.validate_bytes) and was never parsed. detail carries the "
                "validator's own messages."
            )),
    ApiCode("transition_state_calculation_conformer_key", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/bundle_source_rules.py",
            shape=Shape.relationship,
            note=(
                "A calculation of a transition state states a conformer_key. A transition state has no conformers, so "
                "the key would anchor nothing and is refused. Raised by the request schemas of /uploads/computed-"
                "reaction and /uploads/networks/pdep."
            )),
    ApiCode("transition_state_calculation_species_geometry", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/bundle_source_rules.py",
            shape=Shape.relationship,
            note=(
                "A calculation of a transition state has a geometry_key naming a "
                "species conformer's geometry. A saddle-point job cannot have run "
                "on a species minimum. Raised by the request schemas of "
                "/uploads/computed-reaction and /uploads/networks/pdep."
            )),
    ApiCode("transition_state_charge_mismatch", 422, Surface.coded_exception,
            "backend/app/services/reaction_resolution.py",
            shape=Shape.relationship),
    ApiCode("transition_state_composition_mismatch", 422, Surface.coded_exception,
            "backend/app/services/reaction_resolution.py",
            shape=Shape.relationship),
    ApiCode("transition_state_irc_mapping_element_mismatch", 422, Surface.coded_exception,
            "backend/app/services/reaction_resolution.py",
            shape=Shape.relationship),
    ApiCode("transition_state_key_undeclared", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/local_key_codes.py"),
    ApiCode("transition_state_multiplicity_parity_mismatch", 422, Surface.coded_exception,
            "backend/app/services/reaction_resolution.py",
            shape=Shape.relationship,
            note=(
                "Raised on every transition-state deposit when the saddle point's multiplicity has the parity of its "
                "electron count: the reactants' atomic numbers minus the transition state's charge. "
                "context.electron_count and multiplicity say which; no SMILES or label is echoed. A pseudo reactant "
                "exempts the reaction."
            )),
    ApiCode("transition_state_no_imaginary_mode", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/stationary_point.py"),
    ApiCode("transition_state_reaction_coordinate_ambiguous", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/stationary_point.py",
            shape=Shape.relationship),
    ApiCode("transition_state_reaction_coordinate_not_designated", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/stationary_point.py"),
    ApiCode("transport_source_calculation_owner_mismatch", 422, Surface.coded_exception,
            "schemas/python/tckdb-schemas/tckdb_schemas/bundle_source_rules.py",
            shape=Shape.relationship,
            note=(
                "A transport source_calculations link names a calculation of another species entry. Reachable only on "
                "/uploads/computed-reaction, whose key namespace spans every species: the standalone route scopes its "
                "inline calculations to the target, and the computed-species bundle has one subject. The request "
                "schema and persist_bundle_transport raise the same code and context."
            )),
    ApiCode("ts_energy_ordering_source_type_mismatch", 422, Surface.coded_exception,
            "backend/app/services/transition_state_validation.py",
            shape=Shape.relationship,
            note=(
                "An energy_ordering energy is taken from a calculation of a "
                "type that does not carry that kind of energy (an E0 from a "
                "single point, any energy from an IRC point). Sibling of "
                "network_energy_source_type_mismatch, and read from the same "
                "table (app/services/energy_source_types.py). Context carries "
                "the field, the energy kind and the accepted and actual "
                "calculation types."
            )),
    ApiCode("ts_energy_ordering_stated_energy_mismatch", 422, Surface.coded_exception,
            "backend/app/services/transition_state_validation.py",
            shape=Shape.relationship,
            note=(
                "An energy_ordering energy states a value that is not the "
                "energy TCKDB stores for the calculation it cites, beyond the "
                "printed-precision tolerance max(1e-6, 5e-7 * n) hartree (n = "
                "2 for an electronic energy, 3 for an E0 = stored electronic "
                "+ stored ZPE). Context carries the participant, the energy "
                "kind, both values and the tolerance. A comparison that "
                "cannot be made is not refused: the energy is stored as not "
                "compared and the upload warns."
            )),
    ApiCode("ts_validation_source_calculation_owner_mismatch", 422, Surface.coded_exception,
            "backend/app/services/calculation_ownership.py",
            shape=Shape.relationship,
            reach=Reach.guard,
            note=(
                "A transition-state validation record cites a calculation of "
                "something other than what it is about. Every deposit path "
                "narrows the key first, in its request schema, to the saddle "
                "point's own calculations or the participant species' own, so "
                "a request receives calculation_key_undeclared (with the keys "
                "that would have worked) and never reaches this guard. It is "
                "the persistence seam's own refusal for a caller that "
                "bypasses the schemas, tested directly in "
                "tests/services/test_ts_validation_energy_ownership.py; "
                "reclassify if a path ever resolves these keys in a wider "
                "namespace than the schema checks."
            )),
    ApiCode("unique_conflict", 409, Surface.sqlstate_category,
            "backend/app/api/errors.py",
            shape=Shape.relationship),
    ApiCode("unknown_calculation_artifact_ref", 404, Surface.coded_exception,
            "backend/app/services/upload_reference.py",
            note=(
                "An artifact locator is a (calculation_ref, sha256) pair, and "
                "it has its own code rather than sharing "
                "unknown_calculation_ref because the pair fails for two "
                "reasons a depositor repairs differently: no such "
                "calculation, or that calculation holds no file with that "
                "digest. context carries both halves."
            )),
    ApiCode("unknown_calculation_ref", 404, Surface.coded_exception,
            "backend/app/services/upload_reference.py",
            note=(
                "Three roots, two spellings. /uploads/kinetics names the job by public ref; /uploads/thermo and "
                "/uploads/statmech name it by row id in source_calculations[i].existing_calculation_id. One code "
                "because the missing row and its repair are identical and only the spelling differs. context['field'] "
                "separates them; context['ref'] is present for the public-ref spelling only, because a row id is "
                "logged and never echoed."
            )),
    ApiCode("unknown_conformer_group_ref", 404, Surface.coded_exception,
            "backend/app/services/upload_reference.py",
            note=(
                "A conformer_selection locator's conformer_group_ref names no conformer group. Not folded into "
                "unknown_conformer_selection: a ref naming nothing is repaired by fixing the string the caller wrote, "
                "a real group holding no such selection by depositing the selection. A real group belonging to a "
                "different species entry is neither a 404 nor a new code: the row exists and the locator contradicts "
                "itself, so it is 422 kinetics_interpretation_conformer_selection_owner_mismatch from the shared "
                "ownership guard, separated from that code's other raise site by context['field']."
            )),
    ApiCode("unknown_conformer_selection", 404, Surface.coded_exception,
            "backend/app/services/conformer_selection_locator.py",
            note=(
                "The one unknown_* on /uploads/kinetics not built by "
                "upload_reference.unknown_reference, and the reason is that "
                "helper's own rule: it takes exactly one of ref= (echoed) or "
                "row_id= (logged only), because the spelling chooses the "
                "disclosure rule. A conformer_selection content locator is a "
                "third spelling -- a description, not a name -- so there is "
                "no caller-written string to quote back and context carries "
                "the locator's own fields (selection_kind, plus "
                "assignment_scheme_ref and conformer_group_ref when set) "
                "instead. The field/kind "
                "pair is kept identical to unknown_reference's so a client "
                "reads one body layout. Paired with "
                "ambiguous_conformer_selection_locator at 422, which is the "
                "same locator matching too many rows rather than none, and "
                "with unknown_conformer_group_ref at 404, which is the "
                "locator's conformer_group_ref naming no group at all -- a "
                "different repair, so a different code."
            )),
    ApiCode("unknown_curation_policy", 404, Surface.message_prefix,
            "backend/app/api/routes/releases_admin.py"),
    ApiCode("unknown_element_symbol", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/species.py",
            note=(
                "/species/browse's elements= composition filter. RDKit's "
                "periodic table is the source of truth for what counts as "
                "a recognised symbol -- a typo'd 'Xx' (or an isotope token "
                "like 'D'/'T', which RDKit does not treat as an element) "
                "422s here rather than silently matching zero species, "
                "which would read indistinguishably from 'the archive "
                "holds none of that element'."
            )),
    ApiCode("unknown_include_token", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/common.py"),
    ApiCode("unknown_kinetics_determination_ref", 404, Surface.coded_exception,
            "backend/app/services/upload_reference.py"),
    ApiCode("unknown_kinetics_ref", 404, Surface.coded_exception,
            "backend/app/services/upload_reference.py",
            note="A channel treatment's high_pressure_kinetics_ref names no kinetics record."),
    ApiCode("unknown_manifest_schema", 409, Surface.message_prefix,
            "backend/app/services/release/manifest.py",
            note=(
                "A release manifest row stores the format tag it was published "
                "under, and this build has no renderer registered for that "
                "tag, so it refuses to render or verify the document rather "
                "than guess a shape. 409 because the manifest operation is "
                "forbidden by the stored state (the same class as "
                "manifest_already_frozen), not because the request was "
                "malformed. Releases published under the retired first "
                "manifest tag stop verifying until the stored tags are "
                "migrated."
            )),
    ApiCode("unknown_statmech_candidate_ref", 404, Surface.coded_exception,
            "backend/app/services/statmech_selection/loader.py",
            note=(
                "One response for a candidate ref that names nothing, names another subject's record, a record the "
                "read profile hides, or a record stored without a declared model that has been given one."
            )),
    ApiCode("unknown_structure_member_ref", 404, Surface.coded_exception,
            "backend/app/services/structure_selection/loader.py",
            note=(
                "One response for a member ref that names nothing, names another entry's record, or names one the "
                "read profile hides."
            )),
    ApiCode("unknown_network_channel", 404, Surface.coded_exception,
            "backend/app/services/upload_reference.py",
            note="Named by (network ref, channel key); context carries both halves."),
    ApiCode("unknown_network_solve_ref", 404, Surface.coded_exception,
            "backend/app/services/upload_reference.py",
            note=(
                "A validation entry's reference_solve_ref names no network solve the caller may see: the same "
                "response for a ref that names nothing and one that names a solve the read profile hides."
            )),
    ApiCode("unknown_network_kinetics_ref", 404, Surface.coded_exception,
            "backend/app/services/upload_reference.py"),
    ApiCode("unknown_record", 404, Surface.message_prefix,
            "backend/app/services/release/curation.py",
            note=(
                "The fourth unknown_* on this router; unknown_release, unknown_selection and unknown_curation_policy "
                "all answer 404 for the same condition. Distinct from record_ref_not_selectable, which is 422 -- "
                "there the prefix is not a selectable kind at all, which is a malformed ref rather than a missing "
                "row."
            )),
    ApiCode("unknown_record_type", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/literature_records.py"),
    ApiCode("unknown_release", 404, Surface.message_prefix,
            "backend/app/services/scientific_read/releases.py"),
    ApiCode("unknown_release_artifact", 404, Surface.message_prefix,
            "backend/app/api/routes/scientific/releases.py"),
    ApiCode("unknown_selection", 404, Surface.message_prefix,
            "backend/app/api/routes/releases_admin.py"),
    ApiCode("unknown_statmech_ref", 404, Surface.coded_exception,
            "backend/app/services/upload_reference.py",
            note=(
                "Every ref-names-nothing refusal on /uploads/kinetics answers 404 with this family of codes, and "
                "/uploads/thermo's existing_statmech_id uses this same code: same missing row, same repair, whatever "
                "the spelling of the name. context names which ref was wrong."
            )),
    ApiCode("unknown_structure_determination_ref", 404, Surface.coded_exception,
            "backend/app/services/statmech_declaration_resolution.py"),
    ApiCode("unknown_transition_state_entry_ref", 404, Surface.coded_exception,
            "backend/app/services/upload_reference.py",
            note=(
                "One code, three raise sites in workflows/kinetics.py, and "
                "only the first is reachable through a route: the schema "
                "confines an interpretation's transition_state_entry_ref to "
                "role='transition_state', and the TS-anchored reaction lookup "
                "collects every such ref plus the tunneling one and resolves "
                "them before either of the other two sites runs. The other "
                "two stay as tripwires against a reordering. context['field'] "
                "says which ref asked."
            )),
    ApiCode("unknown_transport_ref", 404, Surface.coded_exception,
            "backend/app/services/upload_reference.py",
            note="A solve's transport_sources[].transport_ref names no transport record."),
    ApiCode("unknown_query_parameter", 422, Surface.message_prefix,
            "backend/app/api/query_parameters.py",
            note=(
                "Every GET under /api/v1 except the health probes refuses a query key its operation "
                "does not declare instead of ignoring it, so a misspelled filter cannot quietly "
                "broaden the result. A key a more specific guard refuses (collapse, check_inputs, a "
                "renamed key) keeps that guard's code. The POST analogue is the pydantic "
                "extra_forbidden on the request body; POST query strings keep "
                "post_search_fields_must_be_in_body."
            )),
    ApiCode("unknown_version", 422, Surface.message_prefix,
            "backend/app/services/deposit/build.py",
            reach=Reach.guard,
            note=(
                "The backend or schemas package version resolved to unknown. "
                "Raised by the publication-deposit builder (backend/scripts/ops/build_publication_deposit.py) or the deposit service it wraps, an operator CLI with no HTTP route. No request can receive it. Catalogued so a client can import the spelling and so the closure guard checks it still exists; reclassify before exposing deposit building through an API."
            )),
    ApiCode("unsafe_lowest_energy_comparison", 422, Surface.coded_exception,
            "backend/app/services/scientific_read/species_calculations_search.py"),
    ApiCode("unsupported_filter", 422, Surface.coded_exception,
            "backend/app/api/error_contract.py"),
    ApiCode("unsupported_ranking_for_calculation_type", 422, Surface.message_prefix,
            "backend/app/services/scientific_read/species_calculations_search.py"),
    ApiCode("unsupported_reaction_molecularity", 422, Surface.coded_exception,
            "backend/app/chemistry/units.py"),
    ApiCode("unsupported_release_record_type", 422, Surface.message_prefix,
            "backend/app/services/release/records.py"),
    ApiCode("user_not_found", 404, Surface.coded_exception,
            "backend/app/services/contributor_groups.py"),
    ApiCode("username_taken", 409, Surface.message_prefix,
            "backend/app/api/routes/auth.py",
            note=(
                "The sibling of email_taken; see that entry for why the pair exists and how they are told apart. 409 "
                "rather than 422: the payload is well formed and the name is simply spoken for, which is a state "
                "conflict. There is no corrected body for the same username, only a different one."
            )),
    ApiCode("validation_error", 422, Surface.generic_fallback,
            "backend/app/api/errors.py"),
    ApiCode("withdraw_reason_required", 422, Surface.message_prefix,
            "backend/app/services/release/curation.py"),
)


def catalogued_codes() -> frozenset[str]:
    """Every code in the catalogue, as bare strings.

    Cheap enough to call per response: the tuple is a module constant and
    this rebuilds a small frozenset from it.
    """
    return frozenset(entry.code for entry in CATALOGUE)


def client_facing() -> tuple[ApiCode, ...]:
    """The entries a client should be able to import and branch on.

    See :attr:`ApiCode.is_client_facing` for the rule and why it is
    derived rather than declared.
    """
    return tuple(entry for entry in CATALOGUE if entry.is_client_facing)


def never_retryable() -> tuple[ApiCode, ...]:
    """The entries a client's retry layer must refuse to replay.

    Disjoint from :func:`client_facing` today, and the test suite pins
    that — but not by construction. The two answer different questions,
    and a 429 could in principle be both (importable *and* pointless to
    replay) without either rule contradicting the other; the assertion in
    ``backend/tests/api/test_client_rejection_codes_generated.py`` is
    there to make the first such entry a deliberate decision rather than
    an accident, and its message says so.

    See :attr:`ApiCode.is_replay_futile` for the rule, and :class:`Replay`
    for why this one classification is declared rather than derived.
    """
    return tuple(entry for entry in CATALOGUE if entry.is_replay_futile)


__all__ = [
    "CATALOGUE",
    "RELATIONSHIP_WORDS",
    "REPLAYABLE_STATUSES",
    "STATUS_FALLBACK_PATTERN",
    "ApiCode",
    "Reach",
    "Replay",
    "Shape",
    "Surface",
    "catalogued_codes",
    "client_facing",
    "never_retryable",
]
