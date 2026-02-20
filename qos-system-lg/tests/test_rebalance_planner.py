import sys
import unittest
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[1]  # qos-system-lg/
sys.path.insert(0, str(_PROJECT_ROOT))

from qos_system_lg.multipath import Allocation, Edge, Path
from qos_system_lg.multipath_repo import FlowSnapshot
from qos_system_lg.rebalance_planner import build_plan_payload, plan_atomic_rebalance


class TestRebalancePlanner(unittest.TestCase):
    def test_plan_atomic_rebalance_success(self) -> None:
        # 3-branch paths: LB -> Router-X -> APP
        path_a = Path(
            path_id="PATH-A",
            nodes=["LB-EDGE-01", "Router-A", "LB-APP-01"],
            hops=2,
            edges=[
                Edge(src="LB-EDGE-01", dst="Router-A", capacity=100.0, load=9.6, base_latency=1.0),
                Edge(src="Router-A", dst="LB-APP-01", capacity=10.0, load=9.6, base_latency=1.0),
            ],
        )
        path_b = Path(
            path_id="PATH-B",
            nodes=["LB-EDGE-01", "Router-B", "LB-APP-01"],
            hops=2,
            edges=[
                Edge(src="LB-EDGE-01", dst="Router-B", capacity=100.0, load=1.2, base_latency=1.0),
                Edge(src="Router-B", dst="LB-APP-01", capacity=100.0, load=1.2, base_latency=1.0),
            ],
        )
        path_c = Path(
            path_id="PATH-C",
            nodes=["LB-EDGE-01", "Router-C", "LB-APP-01"],
            hops=2,
            edges=[
                Edge(src="LB-EDGE-01", dst="Router-C", capacity=100.0, load=1.2, base_latency=1.0),
                Edge(src="Router-C", dst="LB-APP-01", capacity=50.0, load=1.2, base_latency=2.0),
            ],
        )

        flow = FlowSnapshot(
            flow_id="FLOW-001",
            scenario="QOS_DEMO",
            src="LB-EDGE-01",
            dst="LB-APP-01",
            requested_rate=8.0,
            sla_min_bw=0.0,
            sla_max_latency=20.0,
            latency=30.0,
            status="VIOLATED",
            allocations=[
                Allocation(path_id="PATH-A", rate_mbps=6.4),
                Allocation(path_id="PATH-B", rate_mbps=0.8),
                Allocation(path_id="PATH-C", rate_mbps=0.8),
            ],
        )

        result = plan_atomic_rebalance(flow=flow, paths=[path_a, path_b, path_c], delta_step_mbps=1.0, max_iters=8)
        self.assertTrue(result.ok, msg=result.reason)

        after = {a.path_id: a.rate_mbps for a in result.allocations_after}
        # Expect at least 1 Mbps shifted away from the hot PATH-A.
        self.assertLess(after.get("PATH-A", 0.0), 6.4)
        # Conservation should still hold (within floating error).
        self.assertAlmostEqual(sum(after.values()), 8.0, places=6)

    def test_build_plan_payload_contains_atomic_write(self) -> None:
        path_a = Path(
            path_id="PATH-A",
            nodes=["LB-EDGE-01", "Router-A", "LB-APP-01"],
            hops=2,
            edges=[
                Edge(src="LB-EDGE-01", dst="Router-A", capacity=100.0, load=9.6, base_latency=1.0),
                Edge(src="Router-A", dst="LB-APP-01", capacity=10.0, load=9.6, base_latency=1.0),
            ],
        )
        path_b = Path(
            path_id="PATH-B",
            nodes=["LB-EDGE-01", "Router-B", "LB-APP-01"],
            hops=2,
            edges=[
                Edge(src="LB-EDGE-01", dst="Router-B", capacity=100.0, load=1.2, base_latency=1.0),
                Edge(src="Router-B", dst="LB-APP-01", capacity=100.0, load=1.2, base_latency=1.0),
            ],
        )
        flow = FlowSnapshot(
            flow_id="FLOW-001",
            scenario="QOS_DEMO",
            src="LB-EDGE-01",
            dst="LB-APP-01",
            requested_rate=8.0,
            sla_min_bw=0.0,
            sla_max_latency=20.0,
            latency=30.0,
            status="VIOLATED",
            allocations=[Allocation(path_id="PATH-A", rate_mbps=8.0)],
        )

        plan = build_plan_payload(flow=flow, paths=[path_a, path_b], delta_step_mbps=1.0)
        self.assertIn("neo4j_atomic_write", plan)
        atomic = plan["neo4j_atomic_write"]
        self.assertIn("query", atomic)
        self.assertIn("params", atomic)
        self.assertIsInstance(atomic["params"].get("updates"), list)
        self.assertIsInstance(atomic["params"].get("allocations_after"), list)
        # Neo4j 5+ importing WITH restrictions: do NOT attach WHERE to the importing WITH.
        self.assertNotIn("WITH ok, f WHERE", atomic["query"])
        # Neo4j requires a WITH boundary between FOREACH and CALL.
        self.assertIn("WITH ok, f, matched, expected\nCALL {", atomic["query"])
        self.assertIn("UNWIND CASE WHEN ok THEN $allocations_after ELSE [] END AS a", atomic["query"])


if __name__ == "__main__":
    unittest.main()
