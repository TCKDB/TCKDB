"""Reaction-family derivation: which kinetics families a reaction fits, worked out from its structures.

The family definitions are ``groups.py`` files read as data (:mod:`.rmg_groups`): the RMG-database ones under
``backend/data/rmg_kinetics_families`` and the ones TCKDB defines under ``backend/data/tckdb_reaction_families``.
:mod:`.derivation` matches them against a reaction's structures.
"""
