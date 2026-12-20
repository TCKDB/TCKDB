"""Contract tests for the typed methods added for OpenAPI parity.

Every test drives ``httpx.MockTransport`` — no live server, ever. What is
asserted is the client's half of the contract: the path it builds, the
HTTP verb, where parameters land (query string vs JSON body), and that
the parsed response is handed back untouched.
"""

from __future__ import annotations

import base64
import inspect
import json
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
import pytest

from conftest import make_client
from tckdb_client.client import JOB_ENDPOINTS, TERMINAL_JOB_STATUSES


def _envelope(records=None) -> dict:
    return {
        "request": {"filter": {}, "sort": ""},
        "review_summary": {"total": 0},
        "records": records if records is not None else [],
        "pagination": {
            "offset": 0,
            "limit": 50,
            "returned": len(records or []),
            "total": len(records or []),
        },
    }


def _detail(record: dict) -> dict:
    return {"request": {}, "review_summary": {"total": 0}, "record": record}


def _ok(body) -> httpx.Response:
    return httpx.Response(200, json=body)


def _path_of(url: str) -> str:
    return unquote(urlsplit(url).path)


def _query_of(url: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(url).query)


def _capture(body):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if isinstance(body, (bytes, str)):
            return httpx.Response(200, content=body)
        return _ok(body)

    return handler, seen


# ---------------------------------------------------------------------------
# Structure search
# ---------------------------------------------------------------------------


class TestStructureSearch:
    def test_posts_query_in_the_body_by_default(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.search_species_structures(
            query_smarts="[CX4H3]", mode="substructure", limit=10
        )

        assert seen[0].method == "POST"
        assert _path_of(str(seen[0].url)).endswith(
            "/scientific/species/structure-search"
        )
        body = json.loads(seen[0].content)
        assert body == {
            "query_smarts": "[CX4H3]",
            "mode": "substructure",
            "limit": 10,
        }

    def test_get_form_serializes_to_the_query_string(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.search_species_structures(
            query_smiles="CCO",
            mode="similarity",
            similarity_threshold=0.7,
            method_http="GET",
        )

        assert seen[0].method == "GET"
        query = _query_of(str(seen[0].url))
        assert query["query_smiles"] == ["CCO"]
        assert query["mode"] == ["similarity"]
        assert query["similarity_threshold"] == ["0.7"]

    def test_isomeric_exact_search_is_sent_on_the_wire(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.search_species_structures(query_smiles="C/C=C/C", mode="exact", isomeric=True, method_http="GET")

        assert _query_of(str(seen[0].url))["isomeric"] == ["true"]

    def test_iterator_walks_pages_and_yields_records(self):
        pages = [
            {
                **_envelope([{"species_ref": "sp_a"}]),
                "pagination": {
                    "offset": 0, "limit": 1, "returned": 1,
                    "total": 2,
                },
                "next_cursor": "c1",
            },
            {
                **_envelope([{"species_ref": "sp_b"}]),
                "pagination": {
                    "offset": 0, "limit": 1, "returned": 1,
                    "total": 2,
                },
                "next_cursor": None,
            },
        ]
        calls: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return _ok(pages[len(calls) - 1])

        client, _ = make_client(handler)
        records = list(client.iter_species_structures(query_smiles="CCO", limit=1))

        assert [r["species_ref"] for r in records] == ["sp_a", "sp_b"]
        assert len(calls) == 2


# ---------------------------------------------------------------------------
# Conformers
# ---------------------------------------------------------------------------


class TestConformers:
    def test_search_posts_filters(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.search_conformers(species_entry_ref="spe_x", has_freq=True)

        assert seen[0].method == "POST"
        assert _path_of(str(seen[0].url)).endswith("/scientific/conformers/search")
        assert json.loads(seen[0].content) == {
            "species_entry_ref": "spe_x",
            "has_freq": True,
        }

    def test_search_forwards_evidence_match(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.search_conformers(
            species_entry_ref="spe_x",
            has_freq=True,
            evidence_match="all_observations",
        )

        assert json.loads(seen[0].content) == {
            "species_entry_ref": "spe_x",
            "has_freq": True,
            "evidence_match": "all_observations",
        }

    def test_search_omits_evidence_match_when_not_supplied(self):
        """Omitted, not defaulted client-side.

        The server owns the default (``any_observation``); a client that
        spelled it out would freeze today's default into every request.
        """
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.search_conformers(species_entry_ref="spe_x", has_freq=True)

        assert "evidence_match" not in json.loads(seen[0].content)

    def test_search_get_form(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.search_conformers(species_ref="sp_x", method_http="GET")

        assert seen[0].method == "GET"
        assert _query_of(str(seen[0].url))["species_ref"] == ["sp_x"]

    def test_iter_conformers_yields_records(self):
        handler, _ = _capture(_envelope([{"conformer_group": {"ref": "cgrp_1"}}]))
        client, _ = make_client(handler)

        records = list(client.iter_conformers(species_ref="sp_x"))

        assert records == [{"conformer_group": {"ref": "cgrp_1"}}]

    def test_group_detail_builds_ref_path_and_include(self):
        handler, seen = _capture(_detail({"conformer_group": {}}))
        client, _ = make_client(handler)

        result = client.get_conformer_group(
            "cgrp_abc", include=["observations", "selections"]
        )

        assert _path_of(str(seen[0].url)).endswith(
            "/scientific/conformer-groups/cgrp_abc"
        )
        assert _query_of(str(seen[0].url))["include"] == [
            "observations",
            "selections",
        ]
        assert result["record"] == {"conformer_group": {}}

    def test_group_detail_accepts_an_integer_id(self):
        handler, seen = _capture(_detail({"conformer_group": {}}))
        client, _ = make_client(handler)

        client.get_conformer_group(42)

        assert _path_of(str(seen[0].url)).endswith("/scientific/conformer-groups/42")

    def test_observation_detail_path(self):
        handler, seen = _capture(_detail({"conformer_observation": {}}))
        client, _ = make_client(handler)

        client.get_conformer_observation("cobs_9")

        assert _path_of(str(seen[0].url)).endswith(
            "/scientific/conformer-observations/cobs_9"
        )


# ---------------------------------------------------------------------------
# Transition states
# ---------------------------------------------------------------------------


class TestTransitionStates:
    def test_search_posts_filters(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.search_transition_states(reaction_entry_ref="rxe_1", has_irc=True)

        assert _path_of(str(seen[0].url)).endswith(
            "/scientific/transition-states/search"
        )
        assert json.loads(seen[0].content) == {
            "reaction_entry_ref": "rxe_1",
            "has_irc": True,
        }

    def test_search_get_form_drops_none_filters(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.search_transition_states(multiplicity=2, method_http="GET")

        query = _query_of(str(seen[0].url))
        assert query["multiplicity"] == ["2"]
        assert "reaction_ref" not in query

    def test_iterator_yields_entry_records(self):
        handler, _ = _capture(
            _envelope([{"transition_state_entry": {"ref": "tse_1"}}])
        )
        client, _ = make_client(handler)

        records = list(client.iter_transition_states(reaction_ref="rxn_1"))

        assert records[0]["transition_state_entry"]["ref"] == "tse_1"

    def test_detail_paths(self):
        handler, seen = _capture(_detail({"transition_state": {}}))
        client, _ = make_client(handler)

        client.get_transition_state("ts_1")
        client.get_transition_state_entry("tse_1", include=["calculations"])

        assert _path_of(str(seen[0].url)).endswith("/scientific/transition-states/ts_1")
        assert _path_of(str(seen[1].url)).endswith(
            "/scientific/transition-state-entries/tse_1"
        )
        assert _query_of(str(seen[1].url))["include"] == ["calculations"]


class TestReactionsBrowse:
    def test_get_with_no_params_reaches_the_browse_path(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.browse_reactions()

        assert seen[0].method == "GET"
        assert _path_of(str(seen[0].url)).endswith("/scientific/reactions/browse")
        assert _query_of(str(seen[0].url)) == {}

    def test_filters_land_in_the_query_string(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.browse_reactions(
            family="h_abstraction",
            reactant_smiles="[NH2]",
            has_kinetics=True,
            has_transition_state=False,
            limit=10,
        )

        query = _query_of(str(seen[0].url))
        assert query["family"] == ["h_abstraction"]
        assert query["reactant_smiles"] == ["[NH2]"]
        assert query["has_kinetics"] == ["true"]
        assert query["has_transition_state"] == ["false"]
        assert query["limit"] == ["10"]

    def test_returns_the_parsed_envelope(self):
        handler, _ = _capture(_envelope([{"reaction_entry_ref": "rxe_1"}]))
        client, _ = make_client(handler)

        result = client.browse_reactions()

        assert result["records"][0]["reaction_entry_ref"] == "rxe_1"

    def test_multiple_smiles_per_side_repeat_as_query_params(self):
        """A ``list[str]`` on either side serializes as a repeated param.

        ``["C", "[OH]"]`` must become ``reactant_smiles=C&reactant_smiles=%5BOH%5D``
        on the wire, not a single joined/JSON-encoded value -- this is what
        ``browse_reactions`` (multi) at
        ``app/schemas/reads/scientific_reactions.py`` expects to parse.
        """
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.browse_reactions(
            reactant_smiles=["C", "[OH]"],
            product_smiles=["N"],
        )

        query = _query_of(str(seen[0].url))
        assert query["reactant_smiles"] == ["C", "[OH]"]
        assert query["product_smiles"] == ["N"]

    def test_direction_omitted_by_default(self):
        """Left ``None``, ``direction`` is not sent -- the server default applies."""
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.browse_reactions(reactant_smiles="[NH2]")

        query = _query_of(str(seen[0].url))
        assert "direction" not in query

    def test_orientation_lands_in_the_query_string(self):
        """``orientation`` mirrors ``search_reactions``'s spelling/values."""
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.browse_reactions(reactant_smiles="[NH2]", orientation="any")

        query = _query_of(str(seen[0].url))
        assert query["orientation"] == ["any"]


class TestLevelOfTheoryBrowse:
    def test_get_with_no_params_reaches_the_browse_path(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.browse_levels_of_theory()

        assert seen[0].method == "GET"
        assert _path_of(str(seen[0].url)).endswith(
            "/scientific/level-of-theories/browse"
        )
        assert _query_of(str(seen[0].url)) == {}

    def test_filters_land_in_the_query_string(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.browse_levels_of_theory(
            level_of_theory_ref="lot_1",
            method="b3lyp",
            basis="def2tzvp",
            has_correction_schemes=True,
            has_frequency_scale_factors=False,
            limit=10,
        )

        query = _query_of(str(seen[0].url))
        assert query["level_of_theory_ref"] == ["lot_1"]
        assert query["method"] == ["b3lyp"]
        assert query["basis"] == ["def2tzvp"]
        assert query["has_correction_schemes"] == ["true"]
        assert query["has_frequency_scale_factors"] == ["false"]
        assert query["limit"] == ["10"]

    def test_returns_the_parsed_envelope(self):
        handler, _ = _capture(
            _envelope([{"level_of_theory": {"level_of_theory_ref": "lot_1"}}])
        )
        client, _ = make_client(handler)

        result = client.browse_levels_of_theory()

        assert (
            result["records"][0]["level_of_theory"]["level_of_theory_ref"]
            == "lot_1"
        )


class TestNetworksBrowse:
    def test_get_with_no_params_reaches_the_browse_path(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.browse_networks()

        assert seen[0].method == "GET"
        assert _path_of(str(seen[0].url)).endswith("/scientific/networks/browse")
        assert _query_of(str(seen[0].url)) == {}

    def test_filters_land_in_the_query_string(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.browse_networks(
            network_ref="net_1",
            has_species=True,
            has_channels=False,
            method="b3lyp",
            limit=10,
        )

        query = _query_of(str(seen[0].url))
        assert query["network_ref"] == ["net_1"]
        assert query["has_species"] == ["true"]
        assert query["has_channels"] == ["false"]
        assert query["method"] == ["b3lyp"]
        assert query["limit"] == ["10"]

    def test_returns_the_parsed_envelope(self):
        handler, _ = _capture(_envelope([{"network": {"network_ref": "net_1"}}]))
        client, _ = make_client(handler)

        result = client.browse_networks()

        assert result["records"][0]["network"]["network_ref"] == "net_1"


class TestNetworkKineticsEvaluate:
    def _evaluate_body(self) -> dict:
        return {
            "network_kinetics_ref": "nkin_1",
            "model_kind": "chebyshev",
            "k_units": "cm3_mol_s",
            "tmin_k": 300.0,
            "tmax_k": 2000.0,
            "pmin_bar": 0.01,
            "pmax_bar": 100.0,
            "points": [
                {
                    "temperature_k": 1000.0,
                    "pressure_bar": 1.0,
                    "k": 1.69,
                    "in_range": True,
                }
            ],
        }

    def test_reaches_the_evaluate_path_for_the_given_ref(self):
        handler, seen = _capture(self._evaluate_body())
        client, _ = make_client(handler)

        client.evaluate_network_kinetics(
            "nkin_1", temperature_k=1000.0, pressure_bar=1.0
        )

        assert seen[0].method == "GET"
        assert _path_of(str(seen[0].url)).endswith(
            "/scientific/network-kinetics/nkin_1/evaluate"
        )

    def test_single_values_land_as_single_query_params(self):
        handler, seen = _capture(self._evaluate_body())
        client, _ = make_client(handler)

        client.evaluate_network_kinetics(
            "nkin_1", temperature_k=1000.0, pressure_bar=1.0
        )

        query = _query_of(str(seen[0].url))
        assert query["temperature_k"] == ["1000.0"]
        assert query["pressure_bar"] == ["1.0"]

    def test_multiple_temperatures_and_pressures_both_repeat_as_query_params(self):
        """Both ``temperature_k`` and ``pressure_bar`` accept a list and
        serialize as repeated query parameters -- the same pattern
        :meth:`TCKDBClient.browse_reactions` uses for its SMILES lists
        -- so a caller building a chart grid gets the full Cartesian
        product in one request. Dropping either list (passing a single
        value where the caller supplied several) would silently narrow
        the requested grid; this is the test that would catch that.
        """
        handler, seen = _capture(self._evaluate_body())
        client, _ = make_client(handler)

        client.evaluate_network_kinetics(
            "nkin_1",
            temperature_k=[300.0, 500.0, 1000.0],
            pressure_bar=[1.0, 10.0],
        )

        query = _query_of(str(seen[0].url))
        assert query["temperature_k"] == ["300.0", "500.0", "1000.0"]
        assert query["pressure_bar"] == ["1.0", "10.0"]

    def test_returns_the_parsed_envelope(self):
        handler, _ = _capture(self._evaluate_body())
        client, _ = make_client(handler)

        result = client.evaluate_network_kinetics(
            "nkin_1", temperature_k=1000.0, pressure_bar=1.0
        )

        assert result["network_kinetics_ref"] == "nkin_1"
        assert result["points"][0]["k"] == 1.69
        assert result["points"][0]["in_range"] is True

    def test_profile_reaches_the_wire(self):
        """Same contract every other typed scientific read method carries
        (see ``tests/test_read_profile.py``, which also parametrizes over
        this method generically): ``profile`` lands on the query string
        alongside the repeated ``temperature_k``/``pressure_bar`` params,
        and is simply absent when not supplied -- never a default value
        smuggled in on the caller's behalf.
        """
        handler, seen = _capture(self._evaluate_body())
        client, _ = make_client(handler)

        client.evaluate_network_kinetics(
            "nkin_1", temperature_k=1000.0, pressure_bar=1.0, profile="curated"
        )

        query = _query_of(str(seen[0].url))
        assert query["profile"] == ["curated"]
        assert query["temperature_k"] == ["1000.0"]
        assert query["pressure_bar"] == ["1.0"]

        handler2, seen2 = _capture(self._evaluate_body())
        client2, _ = make_client(handler2)
        client2.evaluate_network_kinetics(
            "nkin_1", temperature_k=1000.0, pressure_bar=1.0
        )
        assert "profile" not in _query_of(str(seen2[0].url))


class TestNetworkKineticsBatchEvaluate:
    def _batch_body(self) -> dict:
        return {
            "network_ref": "net_1",
            "fits": [
                {
                    "network_kinetics_ref": "nkin_1",
                    "channel_key": "channel_1",
                    "channel_kind": "isomerization",
                    "source_state_composition_hash": "a" * 64,
                    "sink_state_composition_hash": "b" * 64,
                    "network_solve_ref": "nsolve_1",
                    "model_kind": "chebyshev",
                    "k_units": "cm3_mol_s",
                    "tmin_k": 300.0,
                    "tmax_k": 2000.0,
                    "pmin_bar": 0.01,
                    "pmax_bar": 100.0,
                    "points": [
                        {
                            "temperature_k": 1000.0,
                            "pressure_bar": 1.0,
                            "k": 1.69,
                            "in_range": True,
                        }
                    ],
                },
                {
                    "network_kinetics_ref": "nkin_2",
                    "channel_key": "channel_1",
                    "channel_kind": "isomerization",
                    "source_state_composition_hash": "a" * 64,
                    "sink_state_composition_hash": "b" * 64,
                    "network_solve_ref": "nsolve_1",
                    "model_kind": "plog",
                    "k_units": "cm3_mol_s",
                    "tmin_k": 300.0,
                    "tmax_k": 2000.0,
                    "pmin_bar": None,
                    "pmax_bar": None,
                    "points": [
                        {
                            "temperature_k": 1000.0,
                            "pressure_bar": 1.0,
                            "k": 2.70,
                            "in_range": True,
                        }
                    ],
                },
            ],
        }

    def test_reaches_the_batch_evaluate_path_for_the_given_network_ref(self):
        handler, seen = _capture(self._batch_body())
        client, _ = make_client(handler)

        client.evaluate_network_kinetics_batch(
            "net_1", temperature_k=[1000.0], pressure_bar=[1.0]
        )

        assert seen[0].method == "POST"
        assert _path_of(str(seen[0].url)).endswith(
            "/scientific/networks/net_1/kinetics/evaluate"
        )

    def test_grid_lands_in_the_json_body_not_the_query_string(self):
        handler, seen = _capture(self._batch_body())
        client, _ = make_client(handler)

        client.evaluate_network_kinetics_batch(
            "net_1",
            temperature_k=[300.0, 500.0, 1000.0],
            pressure_bar=[1.0, 10.0],
        )

        body = json.loads(seen[0].content)
        assert body == {
            "temperature_k": [300.0, 500.0, 1000.0],
            "pressure_bar": [1.0, 10.0],
        }
        assert _query_of(str(seen[0].url)) == {}

    def test_returns_the_parsed_envelope_with_both_fits_uncollapsed(self):
        handler, _ = _capture(self._batch_body())
        client, _ = make_client(handler)

        result = client.evaluate_network_kinetics_batch(
            "net_1", temperature_k=[1000.0], pressure_bar=[1.0]
        )

        assert result["network_ref"] == "net_1"
        assert len(result["fits"]) == 2
        refs = {fit["network_kinetics_ref"] for fit in result["fits"]}
        assert refs == {"nkin_1", "nkin_2"}
        # Both fits share channel_1 and neither is dropped/averaged away --
        # the whole point of keying by network_kinetics_ref, not channel.
        assert {fit["channel_key"] for fit in result["fits"]} == {"channel_1"}
        assert {fit["model_kind"] for fit in result["fits"]} == {
            "chebyshev", "plog",
        }

    def test_profile_reaches_the_query_string_body_stays_grid_only(self):
        """Same contract every other typed scientific read method carries:
        ``profile`` rides the query string, never the JSON body -- the
        backend resolves it from a router-level dependency that only
        reads the query string, even on a POST.
        """
        handler, seen = _capture(self._batch_body())
        client, _ = make_client(handler)

        client.evaluate_network_kinetics_batch(
            "net_1",
            temperature_k=[1000.0],
            pressure_bar=[1.0],
            profile="curated",
        )

        assert _query_of(str(seen[0].url))["profile"] == ["curated"]
        body = json.loads(seen[0].content)
        assert "profile" not in body

        handler2, seen2 = _capture(self._batch_body())
        client2, _ = make_client(handler2)
        client2.evaluate_network_kinetics_batch(
            "net_1", temperature_k=[1000.0], pressure_bar=[1.0]
        )
        assert "profile" not in _query_of(str(seen2[0].url))


# ---------------------------------------------------------------------------
# Reference libraries
# ---------------------------------------------------------------------------


class TestEnergyCorrectionSchemes:
    def test_search_posts_filters(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.search_energy_correction_schemes(
            scheme_kind="bac", used_by_thermo=True
        )

        assert _path_of(str(seen[0].url)).endswith(
            "/scientific/energy-correction-schemes/search"
        )
        assert json.loads(seen[0].content) == {
            "scheme_kind": "bac",
            "used_by_thermo": True,
        }

    def test_iterator_and_detail(self):
        handler, seen = _capture(_envelope([{"energy_correction_scheme": {}}]))
        client, _ = make_client(handler)

        records = list(client.iter_energy_correction_schemes(name="Petersson"))
        assert len(records) == 1

        handler2, seen2 = _capture(_detail({"energy_correction_scheme": {}}))
        client2, _ = make_client(handler2)
        client2.get_energy_correction_scheme("ecs_1", include=["corrections"])
        assert _path_of(str(seen2[0].url)).endswith(
            "/scientific/energy-correction-schemes/ecs_1"
        )


class TestFrequencyScaleFactors:
    def test_search_posts_filters(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.search_frequency_scale_factors(value_min=0.9, value_max=1.0)

        assert _path_of(str(seen[0].url)).endswith(
            "/scientific/frequency-scale-factors/search"
        )
        assert json.loads(seen[0].content) == {"value_min": 0.9, "value_max": 1.0}

    def test_get_form_and_detail(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)
        client.search_frequency_scale_factors(
            scale_kind="zpe", method_http="GET"
        )
        assert _query_of(str(seen[0].url))["scale_kind"] == ["zpe"]

        handler2, seen2 = _capture(_detail({"frequency_scale_factor": {}}))
        client2, _ = make_client(handler2)
        client2.get_frequency_scale_factor("fsf_3")
        assert _path_of(str(seen2[0].url)).endswith(
            "/scientific/frequency-scale-factors/fsf_3"
        )

    def test_iterator_yields_records(self):
        handler, _ = _capture(_envelope([{"frequency_scale_factor": {}}]))
        client, _ = make_client(handler)
        assert len(list(client.iter_frequency_scale_factors(method="b3lyp"))) == 1


class TestLevelsOfTheory:
    def test_search_posts_filters(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.search_levels_of_theory(
            method="b3lyp", basis="def2tzvp", spin_treatment="unrestricted"
        )

        assert _path_of(str(seen[0].url)).endswith(
            "/scientific/level-of-theories/search"
        )
        assert json.loads(seen[0].content) == {
            "method": "b3lyp",
            "basis": "def2tzvp",
            "spin_treatment": "unrestricted",
        }

    def test_get_form_and_detail(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)
        client.search_levels_of_theory(
            has_correction_schemes=True, method_http="GET"
        )
        assert _query_of(str(seen[0].url))["has_correction_schemes"] == ["true"]

        handler2, seen2 = _capture(_detail({"level_of_theory": {}}))
        client2, _ = make_client(handler2)
        client2.get_level_of_theory(
            "lot_1", include=["correction_schemes", "frequency_scale_factors"]
        )
        assert _path_of(str(seen2[0].url)).endswith(
            "/scientific/level-of-theories/lot_1"
        )

    def test_iterator_yields_records(self):
        handler, _ = _capture(_envelope([{"level_of_theory": {}}]))
        client, _ = make_client(handler)
        assert len(list(client.iter_levels_of_theory(method="b3lyp"))) == 1

    def test_profile_forwarded_on_search_and_detail(self):
        """Mutation target (d): omit ``profile`` from the client method.

        A read profile selects which curated view answers a read; a
        typed method that silently drops it answers from the default
        profile no matter what the caller asked for. Both the search and
        detail forms must forward it.
        """
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)
        client.search_levels_of_theory(method="b3lyp", profile="curated")
        assert _query_of(str(seen[0].url))["profile"] == ["curated"]

        handler2, seen2 = _capture(_detail({"level_of_theory": {}}))
        client2, _ = make_client(handler2)
        client2.get_level_of_theory("lot_1", profile="curated")
        assert _query_of(str(seen2[0].url))["profile"] == ["curated"]


# ---------------------------------------------------------------------------
# Composite schemes
# ---------------------------------------------------------------------------


class TestCompositeScheme:
    def test_detail_path(self):
        handler, seen = _capture(_detail({"composite_scheme": {}, "terms": []}))
        client, _ = make_client(handler)
        client.get_composite_scheme("csch_1")
        assert _path_of(str(seen[0].url)).endswith("/scientific/composite-schemes/csch_1")

    def test_profile_forwarded(self):
        handler, seen = _capture(_detail({"composite_scheme": {}, "terms": []}))
        client, _ = make_client(handler)
        client.get_composite_scheme("csch_1", profile="curated")
        assert _query_of(str(seen[0].url))["profile"] == ["curated"]


# ---------------------------------------------------------------------------
# Method and basis-set catalogue
# ---------------------------------------------------------------------------


class TestSelectionOrderings:
    def test_list_reaches_the_path_and_returns_the_body_untouched(self):
        body = _envelope([{"ordering_ref": "ord_abc", "name": "tckdb_default"}])
        handler, seen = _capture(body)
        client, _ = make_client(handler)
        assert client.list_selection_orderings() == body
        assert seen[0].method == "GET" and _path_of(str(seen[0].url)).endswith("/scientific/selection-orderings")

    def test_get_reaches_the_detail_path(self):
        handler, seen = _capture(_detail({"ordering_ref": "ord_abc"}))
        client, _ = make_client(handler)
        assert client.get_selection_ordering("ord_abc")["record"] == {"ordering_ref": "ord_abc"}
        assert seen[0].url.path.endswith("/scientific/selection-orderings/ord_abc")


class TestMethodCatalogue:
    def test_browse_methods_reaches_the_path_with_filters(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)
        client.browse_methods(kind="method", method_family="dft")
        assert _path_of(str(seen[0].url)).endswith("/scientific/methods")
        assert _query_of(str(seen[0].url)) == {"kind": ["method"], "method_family": ["dft"]}

    def test_get_method_quotes_the_spelling(self):
        handler, seen = _capture(_detail({"method": {}, "levels": []}))
        client, _ = make_client(handler)
        client.get_method("CCSD(T)-F12 ")
        assert seen[0].url.path.endswith("/scientific/methods/CCSD(T)-F12 ")
        assert seen[0].url.raw_path.decode().endswith("/scientific/methods/CCSD%28T%29-F12%20")

    def test_browse_basis_sets_reaches_the_path_with_filters(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)
        client.browse_basis_sets(role="orbital", family="Karlsruhe def2")
        assert _path_of(str(seen[0].url)).endswith("/scientific/basis-sets")
        assert _query_of(str(seen[0].url)) == {"role": ["orbital"], "family": ["Karlsruhe def2"]}

    def test_get_basis_set_reaches_the_detail_path(self):
        handler, seen = _capture(_detail({"basis_set": {}, "levels": []}))
        client, _ = make_client(handler)
        client.get_basis_set("bcat_abc", profile="curated")
        assert _path_of(str(seen[0].url)).endswith("/scientific/basis-sets/bcat_abc")
        assert _query_of(str(seen[0].url))["profile"] == ["curated"]


# ---------------------------------------------------------------------------
# Literature
# ---------------------------------------------------------------------------


class TestLiterature:
    def test_detail_path_and_include(self):
        handler, seen = _capture(_detail({"literature": {}}))
        client, _ = make_client(handler)

        client.get_literature("lit_1", include=["authors"])

        assert _path_of(str(seen[0].url)).endswith("/scientific/literature/lit_1")
        assert _query_of(str(seen[0].url))["include"] == ["authors"]

    def test_records_path_and_filters(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.get_literature_records("lit_1", record_type="kinetics", limit=5)

        assert _path_of(str(seen[0].url)).endswith(
            "/scientific/literature/lit_1/records"
        )
        query = _query_of(str(seen[0].url))
        assert query["record_type"] == ["kinetics"]
        assert query["limit"] == ["5"]

    def test_iterator_keeps_the_literature_ref_fixed_across_pages(self):
        pages = [
            {
                **_envelope([{"record_ref": "kin_1"}]),
                "pagination": {
                    "offset": 0, "limit": 1, "returned": 1,
                    "total": 2,
                },
                "next_cursor": "c1",
            },
            {
                **_envelope([{"record_ref": "kin_2"}]),
                "pagination": {
                    "offset": 0, "limit": 1, "returned": 1,
                    "total": 2,
                },
                "next_cursor": None,
            },
        ]
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return _ok(pages[len(seen) - 1])

        client, _ = make_client(handler)
        records = list(client.iter_literature_records("lit_7", limit=1))

        assert [r["record_ref"] for r in records] == ["kin_1", "kin_2"]
        assert all(
            _path_of(str(r.url)).endswith("/scientific/literature/lit_7/records")
            for r in seen
        )


# ---------------------------------------------------------------------------
# Calculation point-series reads
# ---------------------------------------------------------------------------


class TestCalculationPointSeries:
    @pytest.mark.parametrize(
        "method_name,suffix",
        [
            ("get_calculation_irc", "/irc"),
            ("get_calculation_scan", "/scan"),
            ("get_calculation_path_search", "/path-search"),
        ],
    )
    def test_path_and_parameters(self, method_name, suffix):
        handler, seen = _capture({"points": [], "pagination": {}})
        client, _ = make_client(handler)

        getattr(client, method_name)(
            "calc_1", include_geometries=True, offset=10, limit=100
        )

        url = str(seen[0].url)
        assert _path_of(url).endswith(f"/scientific/calculations/calc_1{suffix}")
        query = _query_of(url)
        assert query["include_geometries"] == ["true"]
        assert query["offset"] == ["10"]
        assert query["limit"] == ["100"]

    def test_returns_the_parsed_point_envelope(self):
        body = {
            "request": {},
            "calculation": {"calculation_ref": "calc_1"},
            "owner": {"kind": "transition_state_entry"},
            "irc": {"direction": "both"},
            "points": [{"point_index": 0, "is_ts": True}],
            "pagination": {"offset": 0, "limit": 50, "returned": 1, "total": 1},
        }
        handler, _ = _capture(body)
        client, _ = make_client(handler)

        result = client.get_calculation_irc("calc_1")

        assert result["points"][0]["is_ts"] is True
        assert result["owner"]["kind"] == "transition_state_entry"


class TestCalculationHessian:
    """``get_calculation_hessian`` — GET /calculations/{id}/hessian."""

    def test_path_and_parsed_body(self):
        body = {
            "calculation_id": 7,
            "geometry_id": 11,
            "natoms": 3,
            "lower_triangle_hartree_bohr2": [0.1, 0.2, 0.3],
            "source": "uploaded",
            "parser_version": None,
            "note": None,
        }
        handler, seen = _capture(body)
        client, _ = make_client(handler)

        result = client.get_calculation_hessian(7)

        assert _path_of(str(seen[0].url)).endswith("/calculations/7/hessian")
        assert result == body

    def test_not_found_raises(self):
        from tckdb_client.errors import TCKDBHTTPError

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404, json={"code": "hessian_not_found", "detail": "not found"})

        client, _ = make_client(handler)
        with pytest.raises(TCKDBHTTPError):
            client.get_calculation_hessian(999)


# ---------------------------------------------------------------------------
# Artifacts, exports, vocabularies
# ---------------------------------------------------------------------------


class TestArtifactDownload:
    def test_returns_raw_bytes(self):
        digest = "a" * 64
        handler, seen = _capture(b"\x00binary-output-file\n")
        client, _ = make_client(handler)

        content = client.download_artifact(digest)

        assert content == b"\x00binary-output-file\n"
        assert _path_of(str(seen[0].url)).endswith(
            f"/scientific/artifacts/{digest}/download"
        )
        assert seen[0].headers["accept"] == "application/octet-stream"

    def test_with_digests_returns_the_stated_digests(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                content=b"masked body",
                headers={
                    "X-TCKDB-Artifact-SHA256": "a" * 64,
                    "X-TCKDB-Served-SHA256": "b" * 64,
                    "X-TCKDB-Masking": "gaussian_timing; version=1",
                },
            )

        client, _ = make_client(handler)
        got = client.download_artifact_with_digests("a" * 64)

        assert got.content == b"masked body"
        assert (got.original_sha256, got.served_sha256) == ("a" * 64, "b" * 64)
        assert got.masking == "gaussian_timing; version=1"

    def test_with_digests_treats_none_and_absent_headers_as_unmasked(self):
        client, _ = make_client(lambda r: httpx.Response(200, content=b"x", headers={"X-TCKDB-Masking": "none"}))
        assert client.download_artifact_with_digests("a" * 64).masking is None
        client, _ = make_client(lambda r: httpx.Response(200, content=b"x"))
        got = client.download_artifact_with_digests("a" * 64)
        assert (got.original_sha256, got.served_sha256, got.masking) == (None, None, None)

    def test_rejects_an_empty_digest(self):
        client, _ = make_client(lambda request: _ok({}))
        with pytest.raises(ValueError, match="sha256"):
            client.download_artifact("   ")

    def test_http_errors_still_map_to_exceptions(self):
        from tckdb_client.errors import TCKDBForbiddenError

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(403, json={"code": "artifact_not_approved"})

        client, _ = make_client(handler)
        with pytest.raises(TCKDBForbiddenError) as excinfo:
            client.download_artifact("b" * 64)
        assert excinfo.value.code == "artifact_not_approved"


class TestArtifactSearch:
    def test_search_artifacts_posts_filters(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.search_artifacts(artifact_kind="output", calculation_ref="calc_1")

        assert _path_of(str(seen[0].url)).endswith("/scientific/artifacts/search")
        assert json.loads(seen[0].content) == {
            "artifact_kind": "output",
            "calculation_ref": "calc_1",
        }

    @pytest.mark.parametrize("keyword", ["has_sha256", "has_bytes"])
    def test_search_artifacts_no_longer_takes_the_presence_filters(self, keyword):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        assert keyword not in inspect.signature(client.search_artifacts).parameters
        with pytest.raises(TypeError):
            client.search_artifacts(calculation_ref="calc_1", **{keyword: True})
        assert seen == []

    def test_iter_artifacts_yields_records(self):
        handler, _ = _capture(_envelope([{"artifact": {"sha256": "c" * 64}}]))
        client, _ = make_client(handler)
        assert len(list(client.iter_artifacts(artifact_kind="output"))) == 1


class TestStatmechAndTransportSearch:
    def test_search_statmech_posts_filters(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.search_statmech(species_entry_ref="spe_1", has_torsions=True)

        assert _path_of(str(seen[0].url)).endswith("/scientific/statmech/search")
        assert json.loads(seen[0].content) == {
            "species_entry_ref": "spe_1",
            "has_torsions": True,
        }

    def test_search_statmech_sends_ts_entry_and_declared_basin_filters(self):
        """Kills: the new kwargs not reaching the request body."""
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.search_statmech(transition_state_entry_ref="tse_1", declared_conformer_group_ref="cg_1")

        assert json.loads(seen[0].content) == {
            "transition_state_entry_ref": "tse_1",
            "declared_conformer_group_ref": "cg_1",
        }

    def test_statmech_record_allows_a_ts_owned_record_without_a_species(self):
        """Kills: ``species`` still typed as required (backend sends null for TS owners)."""
        import typing

        from tckdb_client.scientific_types import StatmechRecord

        hints = typing.get_type_hints(StatmechRecord, include_extras=True)
        assert type(None) in typing.get_args(hints["species"])  # ``None`` is allowed
        assert {"transition_state", "supersession", "levels"} <= set(hints)

    def test_search_statmech_get_form(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)
        client.search_statmech(species_ref="sp_1", method_http="GET")
        assert _query_of(str(seen[0].url))["species_ref"] == ["sp_1"]

    def test_iter_statmech_yields_records(self):
        handler, _ = _capture(_envelope([{"statmech": {}}]))
        client, _ = make_client(handler)
        assert len(list(client.iter_statmech(species_ref="sp_1"))) == 1

    def test_search_transport_posts_filters(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.search_transport(species_entry_ref="spe_1", has_lj_parameters=True)

        assert _path_of(str(seen[0].url)).endswith("/scientific/transport/search")
        assert json.loads(seen[0].content) == {
            "species_entry_ref": "spe_1",
            "has_lj_parameters": True,
        }

    def test_search_transport_get_form(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)
        client.search_transport(species_ref="sp_1", method_http="GET")
        assert _query_of(str(seen[0].url))["species_ref"] == ["sp_1"]

    def test_iter_transport_yields_records(self):
        handler, _ = _capture(_envelope([{"transport": {}}]))
        client, _ = make_client(handler)
        assert len(list(client.iter_transport(species_ref="sp_1"))) == 1


class TestExports:
    def test_export_ndjson_parses_one_object_per_line(self):
        payload = '{"a": 1}\n\n{"a": 2}\n'
        handler, seen = _capture(payload)
        client, _ = make_client(handler)

        rows = list(client.export_ndjson(reaction_ref=["rxe_1", "rxe_2"]))

        assert rows == [{"a": 1}, {"a": 2}]
        assert _path_of(str(seen[0].url)).endswith("/scientific/export/ndjson")
        assert _query_of(str(seen[0].url))["reaction_ref"] == ["rxe_1", "rxe_2"]

    def test_export_ml_species_path_and_flags(self):
        handler, seen = _capture('{"species_ref": "spe_1"}\n')
        client, _ = make_client(handler)

        rows = list(
            client.export_ml_species(
                all=True, element=["C", "H"], include_hessian=True
            )
        )

        assert rows == [{"species_ref": "spe_1"}]
        assert _path_of(str(seen[0].url)).endswith(
            "/scientific/export/ml/species.ndjson"
        )
        query = _query_of(str(seen[0].url))
        assert query["all"] == ["true"]
        assert query["element"] == ["C", "H"]
        assert query["include_hessian"] == ["true"]

    def test_export_ml_reactions_path(self):
        handler, seen = _capture("")
        client, _ = make_client(handler)

        assert list(client.export_ml_reactions(reaction_family="H_Abstraction")) == []
        assert _path_of(str(seen[0].url)).endswith(
            "/scientific/export/ml/reactions.ndjson"
        )

    def test_export_chemkin_posts_the_seed_and_returns_bytes(self):
        handler, seen = _capture(b"PK\x03\x04zip-bytes")
        client, _ = make_client(handler)

        content = client.export_chemkin(
            {"reaction_refs": ["rxe_1"]}, energy_units="kcal/mol"
        )

        assert content == b"PK\x03\x04zip-bytes"
        assert seen[0].method == "POST"
        assert _path_of(str(seen[0].url)).endswith("/scientific/export/chemkin")
        assert json.loads(seen[0].content) == {
            "seed": {"reaction_refs": ["rxe_1"]},
            "energy_units": "kcal/mol",
        }

    def test_export_chemkin_sends_the_named_records_and_never_a_selection_policy(self):
        handler, seen = _capture(b"PK\x03\x04zip-bytes")
        client, _ = make_client(handler)

        client.export_chemkin(
            {"reaction_refs": ["rxe_1"]},
            thermo_refs=["thm_a"],
            transport_refs=("trn_a",),
            kinetics_refs=["kin_a", "kin_b"],
        )

        body = json.loads(seen[0].content)
        assert body["thermo_refs"] == ["thm_a"]
        assert body["transport_refs"] == ["trn_a"]
        assert body["kinetics_refs"] == ["kin_a", "kin_b"]
        assert "selection_policy" not in body and "collapse" not in body

    def test_export_chemkin_and_ndjson_no_longer_take_a_selection_policy(self):
        client, _ = make_client(lambda request: _ok({}))
        with pytest.raises(TypeError, match="selection_policy"):
            client.export_chemkin({"all_reactions": True}, selection_policy="latest")  # type: ignore[call-arg]
        with pytest.raises(TypeError, match="selection_policy"):
            client.export_ndjson(all=True, selection_policy="latest")  # type: ignore[call-arg]

    def test_export_ndjson_sends_no_selection_parameter(self):
        handler, seen = _capture('{"a": 1}\n')
        client, _ = make_client(handler)

        list(client.export_ndjson(reaction_ref=["rxe_1"]))

        query = _query_of(str(seen[0].url))
        assert "selection_policy" not in query and "collapse" not in query

    def test_export_cantera_posts_the_seed_and_returns_bytes(self):
        handler, seen = _capture(b"PK\x03\x04zip-bytes")
        client, _ = make_client(handler)

        content = client.export_cantera(
            {"reaction_refs": ["rxe_1"]},
            thermo_refs=["thm_a"],
            transport_refs=("trn_a",),
            kinetics_refs=["kin_a"],
            energy_units="kj/mol",
            include_transport=False,
            naming_policy="public_ref",
            min_review_status="approved",
        )

        assert content == b"PK\x03\x04zip-bytes"
        assert seen[0].method == "POST"
        assert _path_of(str(seen[0].url)).endswith("/scientific/export/cantera")
        assert json.loads(seen[0].content) == {
            "seed": {"reaction_refs": ["rxe_1"]},
            "min_review_status": "approved",
            "thermo_refs": ["thm_a"],
            "transport_refs": ["trn_a"],
            "kinetics_refs": ["kin_a"],
            "energy_units": "kj/mol",
            "include_transport": False,
            "naming_policy": "public_ref",
        }

    def test_export_cantera_sends_only_what_was_given(self):
        handler, seen = _capture(b"PK\x03\x04zip-bytes")
        client, _ = make_client(handler)

        client.export_cantera({"all_reactions": True})

        assert json.loads(seen[0].content) == {"seed": {"all_reactions": True}}

    @pytest.mark.parametrize("method", ["export_chemkin", "export_cantera"])
    def test_a_mechanism_export_sends_the_ordering_it_was_given_and_none_otherwise(self, method):
        handler, seen = _capture(b"PK\x03\x04zip-bytes")
        client, _ = make_client(handler)

        getattr(client, method)({"reaction_refs": ["rxe_1"]}, ordering="ord_abc")
        getattr(client, method)({"reaction_refs": ["rxe_1"]})

        assert json.loads(seen[0].content) == {"seed": {"reaction_refs": ["rxe_1"]}, "ordering": "ord_abc"}
        assert "ordering" not in json.loads(seen[1].content)

    def test_export_cantera_takes_no_selection_policy(self):
        client, _ = make_client(lambda request: _ok({}))
        with pytest.raises(TypeError, match="selection_policy"):
            client.export_cantera({"all_reactions": True}, selection_policy="latest")  # type: ignore[call-arg]

    def test_export_cantera_rejects_a_non_mapping_seed(self):
        client, _ = make_client(lambda request: _ok({}))
        with pytest.raises(TypeError, match="seed"):
            client.export_cantera(["rxe_1"])  # type: ignore[arg-type]

    def test_export_chemkin_rejects_a_non_mapping_seed(self):
        client, _ = make_client(lambda request: _ok({}))
        with pytest.raises(TypeError, match="seed"):
            client.export_chemkin(["rxe_1"])  # type: ignore[arg-type]


class TestMetaAndProbes:
    @pytest.mark.parametrize(
        "method_name,suffix",
        [
            ("get_meta", "/meta"),
            ("get_meta_methods", "/scientific/meta/methods"),
            ("get_meta_basis_sets", "/scientific/meta/basis-sets"),
            ("get_meta_software", "/scientific/meta/software"),
            ("get_meta_workflow_tools", "/scientific/meta/workflow-tools"),
            ("get_meta_reaction_families", "/scientific/meta/reaction-families"),
            ("readyz", "/readyz"),
        ],
    )
    def test_paths(self, method_name, suffix):
        handler, seen = _capture({"results": []})
        client, _ = make_client(handler)

        getattr(client, method_name)()

        assert _path_of(str(seen[0].url)).endswith(suffix)
        assert seen[0].method == "GET"

    def test_meta_reads_work_without_an_api_key(self):
        handler, seen = _capture({"results": ["b3lyp"]})
        client, _ = make_client(handler, api_key=None)

        assert client.get_meta_methods() == {"results": ["b3lyp"]}
        assert "x-api-key" not in {k.lower() for k in seen[0].headers}

    def test_get_meta_software_versions_scopes_by_the_required_parent(self):
        handler, seen = _capture({"results": [{"value": "16", "count": 1}]})
        client, _ = make_client(handler)

        result = client.get_meta_software_versions("gaussian")

        assert result == {"results": [{"value": "16", "count": 1}]}
        assert _path_of(str(seen[0].url)).endswith("/scientific/meta/software-versions")
        query = _query_of(str(seen[0].url))
        assert query["software"] == ["gaussian"]

    def test_get_meta_workflow_tool_versions_scopes_by_the_required_parent(self):
        handler, seen = _capture({"results": [{"value": "1.2.3", "count": 1}]})
        client, _ = make_client(handler)

        result = client.get_meta_workflow_tool_versions("arc")

        assert result == {"results": [{"value": "1.2.3", "count": 1}]}
        assert _path_of(str(seen[0].url)).endswith(
            "/scientific/meta/workflow-tool-versions"
        )
        query = _query_of(str(seen[0].url))
        assert query["workflow_tool"] == ["arc"]


# ---------------------------------------------------------------------------
# Async job lifecycle
# ---------------------------------------------------------------------------


class TestJobs:
    def test_every_job_endpoint_is_reachable_by_short_name(self):
        for kind, path in JOB_ENDPOINTS.items():
            handler, seen = _capture({"job_id": "j1", "status": "queued", "kind": kind})
            client, _ = make_client(handler)

            client.enqueue_job(kind, {"payload": True})

            assert seen[0].method == "POST"
            assert _path_of(str(seen[0].url)).endswith(path)

    def test_explicit_path_is_accepted(self):
        handler, seen = _capture({"job_id": "j1", "status": "queued", "kind": "thermo"})
        client, _ = make_client(handler)

        client.enqueue_job("/jobs/thermo", {})

        assert _path_of(str(seen[0].url)).endswith("/jobs/thermo")

    def test_unknown_kind_is_rejected_before_any_request(self):
        called: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            called.append(request)
            return _ok({})

        client, _ = make_client(handler)
        with pytest.raises(ValueError, match="Unknown job kind"):
            client.enqueue_job("statmech", {})
        assert called == []

    def test_idempotency_key_is_forwarded(self):
        handler, seen = _capture({"job_id": "j1", "status": "queued", "kind": "thermo"})
        client, _ = make_client(handler)

        client.enqueue_job("thermo", {}, idempotency_key="thermo-run-000000001")

        assert seen[0].headers["Idempotency-Key"] == "thermo-run-000000001"

    def test_status_path_and_payload(self):
        body = {
            "job_id": "j1",
            "status": "complete",
            "kind": "thermo",
            "created_at": "2026-01-01T00:00:00Z",
            "attempts": 1,
            "result": {"thermo_id": 5},
        }
        handler, seen = _capture(body)
        client, _ = make_client(handler)

        assert client.get_job_status("j1") == body
        assert _path_of(str(seen[0].url)).endswith("/jobs/j1")

    def test_status_rejects_an_empty_job_id(self):
        client, _ = make_client(lambda request: _ok({}))
        with pytest.raises(ValueError, match="job_id"):
            client.get_job_status("")

    def test_wait_for_job_polls_until_terminal(self):
        states = ["queued", "processing", "complete"]
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return _ok(
                {
                    "job_id": "j1",
                    "kind": "thermo",
                    "created_at": "2026-01-01T00:00:00Z",
                    "attempts": 1,
                    "status": states[len(seen) - 1],
                }
            )

        slept: list[float] = []
        client, _ = make_client(handler)

        result = client.wait_for_job(
            "j1", poll_interval=1.5, sleep=slept.append, monotonic=lambda: 0.0
        )

        assert result["status"] == "complete"
        assert len(seen) == 3
        assert slept == [1.5, 1.5]

    def test_wait_for_job_returns_a_failed_job_rather_than_raising(self):
        handler, _ = _capture(
            {
                "job_id": "j1",
                "kind": "thermo",
                "created_at": "2026-01-01T00:00:00Z",
                "attempts": 3,
                "status": "failed",
                "error": "boom",
            }
        )
        client, _ = make_client(handler)

        result = client.wait_for_job("j1", sleep=lambda _s: None)

        assert result["status"] == "failed"
        assert result["error"] == "boom"

    def test_wait_for_job_times_out(self):
        handler, _ = _capture(
            {
                "job_id": "j1",
                "kind": "thermo",
                "created_at": "2026-01-01T00:00:00Z",
                "attempts": 1,
                "status": "processing",
            }
        )
        client, _ = make_client(handler)
        clock = iter([0.0, 100.0, 200.0])

        with pytest.raises(TimeoutError, match="terminal state"):
            client.wait_for_job(
                "j1",
                timeout=10.0,
                sleep=lambda _s: None,
                monotonic=lambda: next(clock),
            )

    def test_terminal_statuses_match_the_backend_enum(self):
        assert TERMINAL_JOB_STATUSES == frozenset({"complete", "failed"})


# ---------------------------------------------------------------------------
# Species-entry observations
# ---------------------------------------------------------------------------


class TestSpeciesObservations:
    def test_builds_the_species_entry_path(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.get_species_observations("spe_abc123")

        assert seen[0].method == "GET"
        assert _path_of(str(seen[0].url)).endswith(
            "/scientific/species-entries/spe_abc123/observations"
        )

    def test_property_kind_and_paging_land_in_the_query_string(self):
        handler, seen = _capture(_envelope())
        client, _ = make_client(handler)

        client.get_species_observations(
            "spe_abc123",
            property_kind="dipole_moment",
            include_rejected=True,
            offset=10,
            limit=25,
        )

        query = _query_of(str(seen[0].url))
        assert query["property_kind"] == ["dipole_moment"]
        assert query["include_rejected"] == ["true"]
        assert query["offset"] == ["10"]
        assert query["limit"] == ["25"]

    def test_returns_the_parsed_envelope_untouched(self):
        record = {
            "observation_ref": "mpo_abc123",
            "property_kind": "dipole_moment",
            "scalar_value": 1.85,
            "scalar_unit": "D",
            "scientific_origin": "experimental",
            "identity_basis": "external_identifier_match",
            "review": {"status": "not_reviewed"},
        }
        handler, _ = _capture(_envelope([record]))
        client, _ = make_client(handler)

        result = client.get_species_observations("spe_abc123")

        assert result["records"] == [record]


# ---------------------------------------------------------------------------
# ThermoML file upload
# ---------------------------------------------------------------------------


class TestThermoMLUpload:
    def _thermoml_file(self, tmp_path, content: bytes = b"<DataReport/>"):
        path = tmp_path / "pilot.xml"
        path.write_bytes(content)
        return path

    def _rights(self) -> dict:
        return {
            "license": "CC0-1.0",
            "depositor_attests_right_to_license": True,
        }

    def test_hits_the_thermoml_upload_endpoint(self, tmp_path):
        src = self._thermoml_file(tmp_path)
        handler, seen = _capture({"type": "thermoml_import"})
        client, _ = make_client(handler)

        client.upload_thermoml(
            src, rights=self._rights(), idempotency_key="thermoml-upload-key-001"
        )

        assert seen[0].method == "POST"
        assert _path_of(str(seen[0].url)).endswith("/uploads/thermoml")

    def test_encodes_content_and_defaults_filename_and_sends_idempotency_key(
        self, tmp_path
    ):
        src = self._thermoml_file(tmp_path)
        handler, seen = _capture({"type": "thermoml_import"})
        client, _ = make_client(handler)

        client.upload_thermoml(
            src, rights=self._rights(), idempotency_key="thermoml-upload-key-001"
        )

        body = json.loads(seen[0].content.decode())
        assert body["filename"] == src.name
        assert base64.b64decode(body["content_base64"]) == src.read_bytes()
        assert "doi" not in body
        assert "dry_run" not in body
        assert seen[0].headers["Idempotency-Key"] == "thermoml-upload-key-001"

    def test_doi_and_filename_overrides_are_forwarded(self, tmp_path):
        src = self._thermoml_file(tmp_path)
        handler, seen = _capture({"type": "thermoml_import"})
        client, _ = make_client(handler)

        client.upload_thermoml(
            src,
            rights=self._rights(),
            idempotency_key="thermoml-upload-key-001",
            doi="10.1016/j.jct.2013.08.022",
            filename="renamed.xml",
        )

        body = json.loads(seen[0].content.decode())
        assert body["doi"] == "10.1016/j.jct.2013.08.022"
        assert body["filename"] == "renamed.xml"

    def test_rejects_missing_file(self, tmp_path):
        client, _ = make_client(_capture({})[0])
        with pytest.raises(ValueError, match="does not exist"):
            client.upload_thermoml(
                tmp_path / "no-such-file.xml",
                rights=self._rights(),
                idempotency_key="thermoml-upload-key-001",
            )

    def test_idempotency_key_is_required(self, tmp_path):
        src = self._thermoml_file(tmp_path)
        client, _ = make_client(_capture({"type": "thermoml_import"})[0])

        with pytest.raises(TypeError):
            client.upload_thermoml(src, rights=self._rights())

    def test_returns_the_parsed_response_untouched(self, tmp_path):
        src = self._thermoml_file(tmp_path)
        body = {
            "type": "thermoml_import",
            "submission_ref": "sub_abc123",
            "payload_count": 12,
        }
        handler, _ = _capture(body)
        client, _ = make_client(handler)

        result = client.upload_thermoml(
            src, rights=self._rights(), idempotency_key="thermoml-upload-key-001"
        )

        assert result == body
