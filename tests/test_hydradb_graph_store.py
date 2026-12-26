#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for the optional HydraDB graph store adapter."""

from __future__ import annotations

import hashlib
import os
import unittest
from typing import Any, Dict, List, Optional
from unittest.mock import patch
from urllib.parse import quote

from mnemosyne.providers.base import ProviderUnavailable
from mnemosyne.providers.graph_stores import (
    HydraDBGraphStore,
    get_graph_store,
    hydradb_edge_id,
    hydradb_vertex_id,
    list_graph_store_providers,
)
from mnemosyne.providers.transport import HttpError


HYDRA_ENV_KEYS = (
    "MNEMOSYNE_GRAPH_STORE_HYDRADB_URL",
    "HYDRADB_URL",
    "MNEMOSYNE_GRAPH_STORE_HYDRADB_TOKEN",
    "HYDRADB_TOKEN",
    "MNEMOSYNE_GRAPH_STORE_HYDRADB_GRAPH_ID",
    "HYDRADB_GRAPH_ID",
    "MNEMOSYNE_GRAPH_STORE_HYDRADB_CELL_ID",
    "HYDRADB_CELL_ID",
    "MNEMOSYNE_GRAPH_STORE_HYDRADB_NAMESPACE",
    "HYDRADB_NAMESPACE",
)


def _ok(columns: Optional[List[str]] = None,
        rows: Optional[List[Any]] = None) -> Dict[str, Any]:
    return {
        "query_id": "q-1",
        "columns": columns or [],
        "rows": rows or [],
        "read_epoch": 1,
        "next_cursor": None,
        "bookmark": None,
    }


def _expected_vertex_id(name: str) -> int:
    digest = hashlib.sha256(name.encode("utf-8")).digest()[:8]
    return int.from_bytes(digest, "big") & 0x7FFF_FFFF_FFFF_FFFF


def _expected_edge_id(source: str, relation: str, target: str) -> int:
    raw = f"{source}\0{relation}\0{target}".encode("utf-8")
    digest = hashlib.sha256(raw).digest()[:8]
    return int.from_bytes(digest, "big") & 0x7FFF_FFFF_FFFF_FFFF


class HydraEnvMixin:
    def setUp(self) -> None:
        self._saved_env = {k: os.environ.get(k) for k in HYDRA_ENV_KEYS}
        for k in HYDRA_ENV_KEYS:
            os.environ.pop(k, None)

    def tearDown(self) -> None:
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


class TestHydraDBRegistry(HydraEnvMixin, unittest.TestCase):
    def test_listed_and_constructed_via_registry(self) -> None:
        self.assertIn("hydradb", list_graph_store_providers())
        store = get_graph_store({
            "provider": "hydradb",
            "config": {"url": "http://localhost:8443"},
        })
        self.assertIsInstance(store, HydraDBGraphStore)
        self.assertEqual(store.name, "hydradb")


class TestHydraDBConfig(HydraEnvMixin, unittest.TestCase):
    def test_missing_url_raises_provider_unavailable(self) -> None:
        with self.assertRaises(ProviderUnavailable) as ctx:
            HydraDBGraphStore({})
        self.assertEqual(ctx.exception.provider, "hydradb")
        self.assertIn("url is required", ctx.exception.reason)

    def test_env_var_fallbacks(self) -> None:
        os.environ["HYDRADB_URL"] = "hydradb.example:8443/"
        os.environ["HYDRADB_TOKEN"] = "env-token"
        os.environ["HYDRADB_GRAPH_ID"] = "team/graph"
        os.environ["HYDRADB_CELL_ID"] = "cell-9"
        os.environ["HYDRADB_NAMESPACE"] = "ns-a"
        store = HydraDBGraphStore({})
        self.assertEqual(store.url, "http://hydradb.example:8443")
        self.assertEqual(store.token, "env-token")
        self.assertEqual(store.graph_id, "team/graph")
        self.assertEqual(store.cell_id, "cell-9")
        self.assertEqual(store.namespace, "ns-a")
        self.assertIn(quote("team/graph", safe=""), store.query_url)

    def test_config_overrides_and_api_key_alias(self) -> None:
        os.environ["HYDRADB_URL"] = "http://ignored:1"
        store = HydraDBGraphStore({
            "url": "https://hydra.example/",
            "api_key": "from-api-key",
            "database": "analytics",
            "cell_id": "cell-2",
            "namespace": "prod",
            "timeout": 12,
            "limit": 25,
        })
        self.assertEqual(store.url, "https://hydra.example")
        self.assertEqual(store.token, "from-api-key")
        self.assertEqual(store.graph_id, "analytics")
        self.assertEqual(store.cell_id, "cell-2")
        self.assertEqual(store.namespace, "prod")
        self.assertEqual(store.timeout, 12.0)
        self.assertEqual(store.limit, 25)
        self.assertEqual(
            store.query_url,
            "https://hydra.example/v1/graphs/analytics/query",
        )

    def test_defaults_when_optional_fields_omitted(self) -> None:
        store = HydraDBGraphStore({"url": "http://localhost:8443"})
        self.assertEqual(store.token, "")
        self.assertEqual(store.graph_id, "default")
        self.assertEqual(store.cell_id, "cell-0")
        self.assertEqual(store.namespace, "")
        self.assertEqual(store.timeout, 60.0)
        self.assertEqual(store.limit, 200)


class TestHydraDBIds(unittest.TestCase):
    def test_vertex_and_edge_ids_are_deterministic_63_bit_ints(self) -> None:
        alice = hydradb_vertex_id("Alice")
        self.assertEqual(alice, hydradb_vertex_id("Alice"))
        self.assertEqual(alice, _expected_vertex_id("Alice"))
        self.assertNotEqual(alice, hydradb_vertex_id("Bob"))
        self.assertIsInstance(alice, int)
        self.assertGreaterEqual(alice, 0)
        self.assertLess(alice, 1 << 63)

        edge = hydradb_edge_id("Alice", "WORKS_AT", "Acme")
        self.assertEqual(edge, hydradb_edge_id("Alice", "WORKS_AT", "Acme"))
        self.assertEqual(edge, _expected_edge_id("Alice", "WORKS_AT", "Acme"))
        self.assertNotEqual(edge, hydradb_edge_id("Alice", "WORKS_AT", "Beta"))
        self.assertGreaterEqual(edge, 0)
        self.assertLess(edge, 1 << 63)


class TestHydraDBHttp(HydraEnvMixin, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        self.store = HydraDBGraphStore({
            "url": "http://localhost:8443",
            "token": "secret-token",
            "graph_id": "kg",
            "cell_id": "cell-0",
            "namespace": "team-ns",
        })

    def test_request_url_headers_and_json_body(self) -> None:
        captured: Dict[str, Any] = {}

        def fake_request(url, **kwargs):
            captured["url"] = url
            captured["kwargs"] = kwargs
            return _ok()

        with patch("mnemosyne.providers.graph_stores.request_json",
                   side_effect=fake_request):
            self.store._query("RETURN 1", {"x": 1})

        self.assertEqual(
            captured["url"],
            "http://localhost:8443/v1/graphs/kg/query",
        )
        headers = captured["kwargs"]["headers"]
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(headers["Authorization"], "Bearer secret-token")
        self.assertEqual(headers["X-Graph-Namespace"], "team-ns")
        self.assertEqual(captured["kwargs"]["payload"], {
            "cell_id": "cell-0",
            "query": "RETURN 1",
            "parameters": {"x": 1},
        })
        self.assertEqual(captured["kwargs"]["timeout"], 60.0)

    def test_optional_headers_omitted_when_unset(self) -> None:
        store = HydraDBGraphStore({"url": "http://localhost:8443"})
        captured: Dict[str, Any] = {}

        def fake_request(url, **kwargs):
            captured["kwargs"] = kwargs
            return _ok()

        with patch("mnemosyne.providers.graph_stores.request_json",
                   side_effect=fake_request):
            store._query("RETURN 1")

        headers = captured["kwargs"]["headers"]
        self.assertNotIn("Authorization", headers)
        self.assertNotIn("X-Graph-Namespace", headers)

    def test_error_payload_raises_http_error(self) -> None:
        with patch("mnemosyne.providers.graph_stores.request_json",
                   return_value={"error": {"message": "syntax error"}}):
            with self.assertRaises(HttpError) as ctx:
                self.store._query("NOT CYPHER")
        self.assertIn("syntax error", str(ctx.exception))


class TestHydraDBAddEdges(HydraEnvMixin, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        self.store = HydraDBGraphStore({"url": "http://localhost:8443"})

    def test_two_step_unwind_vertex_then_edge_batches(self) -> None:
        calls: List[Dict[str, Any]] = []

        def fake_request(url, **kwargs):
            calls.append(kwargs["payload"])
            return _ok()

        edges = [
            {"source": "Alice", "relation": "WORKS_AT", "target": "Acme"},
            {"from": "Alice", "predicate": "KNOWS", "to": "Bob"},
            {"source": "Alice", "relation": "WORKS_AT", "target": "Acme"},
            {"source": "SkipMe"},
            {"target": "NoSource"},
            {},
        ]
        with patch("mnemosyne.providers.graph_stores.request_json",
                   side_effect=fake_request):
            self.store.add_edges(edges, memory_id="mem-1")

        self.assertEqual(len(calls), 2)
        vertex_q = calls[0]["query"]
        edge_q = calls[1]["query"]
        self.assertIn("UNWIND $rows AS row", vertex_q)
        self.assertIn("MERGE (n {id: row.vertex})", vertex_q)
        self.assertIn("SET n:Entity, n.name = row.name", vertex_q)
        self.assertNotIn("name:", vertex_q.split("MERGE", 1)[1].split("SET", 1)[0])
        self.assertIn("UNWIND $rows AS row", edge_q)
        self.assertIn("MATCH (s:Entity {id: row.source_vertex})", edge_q)
        self.assertIn("MERGE (s)-[r:RELATED {id: row.edge_id}]->(d)", edge_q)
        self.assertIn("SET r.relation = row.relation, r.memory_id = row.memory_id",
                      edge_q)

        vertices = calls[0]["parameters"]["rows"]
        vertex_ids = [row["vertex"] for row in vertices]
        self.assertEqual(len(vertex_ids), len(set(vertex_ids)))
        names = {row["name"] for row in vertices}
        self.assertEqual(names, {"Alice", "Acme", "Bob"})
        for row in vertices:
            self.assertEqual(row["vertex"], hydradb_vertex_id(row["name"]))

        edge_rows = calls[1]["parameters"]["rows"]
        self.assertEqual(len(edge_rows), 3)
        first = edge_rows[0]
        self.assertEqual(first["source_vertex"], hydradb_vertex_id("Alice"))
        self.assertEqual(first["target_vertex"], hydradb_vertex_id("Acme"))
        self.assertEqual(first["edge_id"],
                         hydradb_edge_id("Alice", "WORKS_AT", "Acme"))
        self.assertEqual(first["relation"], "WORKS_AT")
        self.assertEqual(first["memory_id"], "mem-1")

    def test_empty_or_malformed_edges_send_nothing(self) -> None:
        with patch("mnemosyne.providers.graph_stores.request_json") as mocked:
            self.store.add_edges([])
            self.store.add_edges([{"source": "A"}, {"relation": "R"}])
            mocked.assert_not_called()


class TestHydraDBNeighbors(HydraEnvMixin, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        self.store = HydraDBGraphStore({
            "url": "http://localhost:8443",
            "limit": 10,
        })
        self.alice = hydradb_vertex_id("Alice")
        self.acme = hydradb_vertex_id("Acme")
        self.bob = hydradb_vertex_id("Bob")
        self.berlin = hydradb_vertex_id("Berlin")

    def _graph_response(self, query: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
        vid = parameters.get("id")
        outgoing = "]->(b:Entity)" in query
        incoming = "(b:Entity)-[r:RELATED]->(a:Entity" in query
        rows: List[List[Any]] = []
        if outgoing and vid == self.alice:
            rows = [["Alice", "WORKS_AT", "Acme", self.acme]]
        elif incoming and vid == self.alice:
            rows = [["Bob", "KNOWS", "Alice", self.bob]]
        elif outgoing and vid == self.acme:
            rows = [["Acme", "LOCATED_IN", "Berlin", self.berlin]]
        elif incoming and vid == self.bob:
            rows = [["Alice", "WORKS_AT", "Acme", self.acme]]  # duplicate triple path
        return _ok(["source", "relation", "target", "next_id"], rows)

    def test_multihop_outgoing_incoming_dedup_and_shape(self) -> None:
        queries: List[str] = []

        def fake_request(url, **kwargs):
            payload = kwargs["payload"]
            queries.append(payload["query"])
            self.assertIn("LIMIT $limit", payload["query"])
            self.assertNotRegex(payload["query"], r"-\[r:RELATED\]-(?!>)")
            self.assertNotIn("relationships(", payload["query"])
            self.assertNotIn("startNode(", payload["query"])
            return self._graph_response(payload["query"], payload["parameters"])

        with patch("mnemosyne.providers.graph_stores.request_json",
                   side_effect=fake_request):
            result = self.store.neighbors("Alice", max_depth=2)

        self.assertEqual(result["query"], "Alice")
        self.assertEqual(result["nodes"], ["Acme", "Alice", "Berlin", "Bob"])
        triples = {(e["from"], e["relation"], e["to"]) for e in result["edges"]}
        self.assertEqual(triples, {
            ("Alice", "WORKS_AT", "Acme"),
            ("Bob", "KNOWS", "Alice"),
            ("Acme", "LOCATED_IN", "Berlin"),
        })
        for edge in result["edges"]:
            self.assertEqual(set(edge), {"from", "relation", "to"})
        self.assertTrue(any("]->(b:Entity)" in q for q in queries))
        self.assertTrue(any("(b:Entity)-[r:RELATED]->(a:Entity" in q for q in queries))

    def test_max_depth_clamped_and_limit_enforced(self) -> None:
        store = HydraDBGraphStore({
            "url": "http://localhost:8443",
            "limit": 1,
        })
        depths_seen = []

        def fake_request(url, **kwargs):
            payload = kwargs["payload"]
            depths_seen.append(payload["parameters"]["id"])
            return self._graph_response(payload["query"], payload["parameters"])

        with patch("mnemosyne.providers.graph_stores.request_json",
                   side_effect=fake_request):
            result = store.neighbors("Alice", max_depth=99)

        self.assertEqual(len(result["edges"]), 1)
        # limit=1 stops after the first collected edge, so hop-2 ids are unused
        self.assertNotIn(self.berlin, depths_seen)

        hop_ids: List[int] = []

        def fake_depth(url, **kwargs):
            hop_ids.append(kwargs["payload"]["parameters"]["id"])
            return _ok(["source", "relation", "target", "next_id"], [])

        with patch("mnemosyne.providers.graph_stores.request_json",
                   side_effect=fake_depth):
            self.store.neighbors("Alice", max_depth=0)
        self.assertEqual(hop_ids, [self.alice, self.alice])


class TestHydraDBDelete(HydraEnvMixin, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        self.store = HydraDBGraphStore({"url": "http://localhost:8443"})

    def test_counts_and_deletes_outgoing_and_incoming(self) -> None:
        calls: List[str] = []
        alice = hydradb_vertex_id("Alice")

        def fake_request(url, **kwargs):
            query = kwargs["payload"]["query"]
            params = kwargs["payload"]["parameters"]
            calls.append(query)
            self.assertEqual(params["id"], alice)
            if "RETURN count(r) AS removed" in query and "]->()" in query:
                return _ok(["removed"], [[2]])
            if "RETURN count(r) AS removed" in query and "()-[r:RELATED]->" in query:
                return _ok(["removed"], [[3]])
            return _ok()

        with patch("mnemosyne.providers.graph_stores.request_json",
                   side_effect=fake_request):
            removed = self.store.delete_entity("Alice")

        self.assertEqual(removed, 5)
        self.assertEqual(len(calls), 4)
        self.assertTrue(any("MATCH (a:Entity {id: $id})-[r:RELATED]->() RETURN count(r) AS removed" in q
                            for q in calls))
        self.assertTrue(any("MATCH ()-[r:RELATED]->(a:Entity {id: $id}) RETURN count(r) AS removed" in q
                            for q in calls))
        self.assertTrue(any("MATCH (a:Entity {id: $id})-[r:RELATED]->() DELETE r" in q
                            for q in calls))
        self.assertTrue(any("MATCH ()-[r:RELATED]->(a:Entity {id: $id}) DELETE r" in q
                            for q in calls))


@unittest.skipUnless(os.environ.get("HYDRADB_URL"), "HYDRADB_URL is not set")
class TestHydraDBLiveSmoke(unittest.TestCase):
    def test_round_trip_add_neighbors_delete(self) -> None:
        store = HydraDBGraphStore({
            "url": os.environ["HYDRADB_URL"],
            "token": os.environ.get("HYDRADB_TOKEN", ""),
            "graph_id": os.environ.get("HYDRADB_GRAPH_ID", "default"),
            "cell_id": os.environ.get("HYDRADB_CELL_ID", "cell-0"),
            "namespace": os.environ.get("HYDRADB_NAMESPACE", ""),
        })
        marker = "mnemosyne-hydradb-smoke"
        store.add_edges([
            {"source": marker, "relation": "SMOKE", "target": marker + "-b"},
        ], memory_id="smoke")
        result = store.neighbors(marker, max_depth=1)
        self.assertEqual(result["query"], marker)
        self.assertIn(marker, result["nodes"])
        removed = store.delete_entity(marker)
        self.assertGreaterEqual(removed, 0)
        store.delete_entity(marker + "-b")


if __name__ == "__main__":
    unittest.main()
