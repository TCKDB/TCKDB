"""``calculation.output_log_absence`` stays out of a stored digest while it is NULL, so no stored review goes stale."""

from __future__ import annotations

from app.db.models.common import CalculationType, OutputLogAbsence
from app.services.consistency.core import snapshot
from app.services.reproducibility_rubric import _mapped_columns
from app.services.snapshot_defaults import is_unchanged_default
from tests.services.scientific_read._factories import make_calculation, make_species, make_species_entry


def _calculation(session, **columns):
    entry = make_species_entry(session, make_species(session))
    calc = make_calculation(session, type=CalculationType.opt, species_entry_id=entry.id)
    for name, value in columns.items():
        setattr(calc, name, value)
    session.flush()
    return calc


def test_not_stating_it_is_an_unchanged_default_and_stating_it_is_not():
    """Kills: the column missing from the registry, which restales every stored review of every calculation."""
    assert is_unchanged_default("calculation", "output_log_absence", None)
    assert not is_unchanged_default("calculation", "output_log_absence", OutputLogAbsence.not_produced)


def test_the_consistency_snapshot_of_a_calculation_that_states_nothing_has_no_key_and_a_statement_has_one(db_session):
    """Kills: a digest that changes for every existing calculation, or that cannot tell the statement from none."""
    plain = _calculation(db_session)
    assert "output_log_absence" not in snapshot(plain)
    stated = _calculation(db_session, output_log_absence=OutputLogAbsence.not_produced)
    assert snapshot(stated)["output_log_absence"] == "not_produced"


def test_the_reproducibility_snapshot_of_a_calculation_that_states_nothing_has_no_key(db_session):
    """Kills: the reproducibility digest of existing calculations changing with the column."""
    assert "output_log_absence" not in _mapped_columns(_calculation(db_session))
    stated = _calculation(db_session, output_log_absence=OutputLogAbsence.not_produced)
    assert _mapped_columns(stated)["output_log_absence"] == "not_produced"
