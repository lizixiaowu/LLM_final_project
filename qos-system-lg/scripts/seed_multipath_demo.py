#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

from dotenv import load_dotenv

_PROJECT_ROOT = Path(__file__).resolve().parents[1]  # qos-system-lg/
sys.path.insert(0, str(_PROJECT_ROOT))

from qos_system_lg.mcp_client import load_tools_from_mcp_json  # noqa: E402


def _demo_statements(*, scenario: str, traffic_mbps: float) -> List[Tuple[str, Dict[str, Any]]]:
    """
    Seed a realistic multi-path (3 branches) demo scenario:
    - Devices: LB-EDGE-01, Router-A/B/C, APP-AGG-01, LB-APP-01, LB-APP-02
    - Links: bidirectional CONNECTED_TO (capacity/load/base_latency)
    - Branch weights (lb_weight) and distributed link loads (traffic_mbps)
    - Paths: PATH-A/B/C (to LB-APP-01) + PATH-A2/B2/C2 (to LB-APP-02)
    - Flows: FLOW-001, FLOW-002 with USES_PATH allocations
    """

    stmts: List[Tuple[str, Dict[str, Any]]] = []

    # 1) Cleanup
    stmts.append(
        (
            """
            MATCH (f:Flow {scenario: $scenario})
            DETACH DELETE f;
            """.strip(),
            {"scenario": scenario},
        )
    )
    stmts.append(
        (
            """
            MATCH (p:Path {scenario: $scenario})
            DETACH DELETE p;
            """.strip(),
            {"scenario": scenario},
        )
    )
    stmts.append(
        (
            """
            MATCH (d:Device {scenario: $scenario})
            DETACH DELETE d;
            """.strip(),
            {"scenario": scenario},
        )
    )

    # 2) Constraints (safe to re-run)
    stmts.append(
        (
            """
            CREATE CONSTRAINT device_id_unique IF NOT EXISTS
            FOR (d:Device)
            REQUIRE d.id IS UNIQUE;
            """.strip(),
            {},
        )
    )
    stmts.append(
        (
            """
            CREATE CONSTRAINT flow_id_unique IF NOT EXISTS
            FOR (f:Flow)
            REQUIRE f.id IS UNIQUE;
            """.strip(),
            {},
        )
    )
    stmts.append(
        (
            """
            CREATE CONSTRAINT path_id_unique IF NOT EXISTS
            FOR (p:Path)
            REQUIRE p.id IS UNIQUE;
            """.strip(),
            {},
        )
    )

    # 3) Devices
    device_rows: List[Dict[str, Any]] = [
        {"id": "LB-EDGE-01", "type": "LoadBalancer", "role": "edge"},
        {"id": "Router-A", "type": "Router", "role": None},
        {"id": "Router-B", "type": "Router", "role": None},
        {"id": "Router-C", "type": "Router", "role": None},
        {"id": "APP-AGG-01", "type": "Switch", "role": "agg"},
        {"id": "LB-APP-01", "type": "LoadBalancer", "role": "service"},
        {"id": "LB-APP-02", "type": "LoadBalancer", "role": "service"},
    ]

    stmts.append(
        (
            """
            UNWIND $rows AS row
            MERGE (d:Device {id: row.id})
            SET d.type = row.type,
                d.role = row.role,
                d.scenario = $scenario;
            """.strip(),
            {
                "scenario": scenario,
                "rows": device_rows,
            },
        )
    )

    # 4) Links (CONNECTED_TO) - bidirectional
    # Topology:
    #   LB-EDGE-01 -> Router-{A,B,C} -> APP-AGG-01 -> LB-APP-01/LB-APP-02
    # Bottleneck is on Router-A -> APP-AGG-01 (capacity=10Mbps).
    links: List[Dict[str, Any]] = [
        {"a": "LB-EDGE-01", "b": "Router-B", "capacity": 100.0, "load": 0.0, "base_latency": 1.0},
        {"a": "LB-EDGE-01", "b": "Router-A", "capacity": 100.0, "load": 0.0, "base_latency": 1.0},
        {"a": "LB-EDGE-01", "b": "Router-C", "capacity": 100.0, "load": 0.0, "base_latency": 1.0},
        {"a": "Router-A", "b": "APP-AGG-01", "capacity": 10.0, "load": 0.0, "base_latency": 1.0},
        {"a": "Router-B", "b": "APP-AGG-01", "capacity": 100.0, "load": 0.0, "base_latency": 1.0},
        {"a": "Router-C", "b": "APP-AGG-01", "capacity": 50.0, "load": 0.0, "base_latency": 2.0},
        {"a": "APP-AGG-01", "b": "LB-APP-01", "capacity": 100.0, "load": 0.0, "base_latency": 1.0},
        {"a": "APP-AGG-01", "b": "LB-APP-02", "capacity": 100.0, "load": 0.0, "base_latency": 1.0},
    ]
    stmts.append(
        (
            """
            UNWIND $links AS link
            MATCH (n1:Device {id: link.a, scenario: $scenario})
            MATCH (n2:Device {id: link.b, scenario: $scenario})
            MERGE (n1)-[r1:CONNECTED_TO]->(n2)
            SET r1.capacity = link.capacity,
                r1.load = link.load,
                r1.base_latency = link.base_latency,
                r1.scenario = $scenario
            MERGE (n2)-[r2:CONNECTED_TO]->(n1)
            SET r2.capacity = link.capacity,
                r2.load = link.load,
                r2.base_latency = link.base_latency,
                r2.scenario = $scenario;
            """.strip(),
            {
                "scenario": scenario,
                "links": links,
            },
        )
    )

    # 5) Branch weights + distribute link loads (traffic_mbps)
    # NOTE: neo4j-cypher MCP requires exactly ONE statement per query; do not use ";" to separate statements.
    # Also note: Cypher string literals should use single quotes.
    stmts.append(
        (
            """
            MATCH (lb:Device {id: 'LB-EDGE-01', scenario: $scenario})
            MATCH (lb)-[ua:CONNECTED_TO {scenario: $scenario}]->(:Device {id: 'Router-A', scenario: $scenario})
            MATCH (lb)-[ub:CONNECTED_TO {scenario: $scenario}]->(:Device {id: 'Router-B', scenario: $scenario})
            MATCH (lb)-[uc:CONNECTED_TO {scenario: $scenario}]->(:Device {id: 'Router-C', scenario: $scenario})
            SET ua.lb_weight = 80.0,
                ub.lb_weight = 10.0,
                uc.lb_weight = 10.0
            """.strip(),
            {"scenario": scenario},
        )
    )
    stmts.append(
        (
            """
            WITH toFloat($traffic_mbps) AS traffic_mbps
            MATCH (lb:Device {id: 'LB-EDGE-01', scenario: $scenario})
            MATCH (lb)-[u:CONNECTED_TO {scenario: $scenario}]->(r:Device {scenario: $scenario})
            WHERE r.id IN ['Router-A','Router-B','Router-C']
            WITH lb, traffic_mbps, collect(u) AS uplinks
            WITH lb, traffic_mbps, uplinks, reduce(s=0.0, x IN uplinks | s + toFloat(coalesce(x.lb_weight, 0.0))) AS w_sum
            UNWIND uplinks AS u
            WITH lb, u, endNode(u) AS r, traffic_mbps, w_sum, toFloat(coalesce(u.lb_weight, 0.0)) AS w
            WITH lb, u, r, CASE WHEN w_sum = 0 THEN 0.0 ELSE (traffic_mbps * w / w_sum) END AS share
            SET u.load = share
            WITH lb, r, share
            MATCH (r)-[back:CONNECTED_TO {scenario: $scenario}]->(lb)
            SET back.load = share
            WITH r, share
            MATCH (r)-[e:CONNECTED_TO {scenario: $scenario}]->(agg:Device {id: 'APP-AGG-01', scenario: $scenario})
            SET e.load = share
            WITH r, share, agg
            MATCH (agg)-[e2:CONNECTED_TO {scenario: $scenario}]->(r)
            SET e2.load = share
            RETURN r.id AS branch, share AS assigned_mbps
            ORDER BY assigned_mbps DESC
            """.strip(),
            {"scenario": scenario, "traffic_mbps": float(traffic_mbps)},
        )
    )
    # Split total traffic behind APP-AGG-01 to two services.
    # Ratios follow FLOW-001:FLOW-002 = 8:4 (i.e., 2/3 vs 1/3).
    stmts.append(
        (
            """
            WITH toFloat($traffic_mbps) AS traffic_mbps
            MATCH (agg:Device {id: 'APP-AGG-01', scenario: $scenario})
            UNWIND $apps AS appRow
            MATCH (app:Device {id: appRow.id, scenario: $scenario})
            MATCH (agg)-[e:CONNECTED_TO {scenario: $scenario}]->(app)
            SET e.load = traffic_mbps * toFloat(appRow.ratio)
            WITH agg, app, appRow, traffic_mbps
            MATCH (app)-[e2:CONNECTED_TO {scenario: $scenario}]->(agg)
            SET e2.load = traffic_mbps * toFloat(appRow.ratio)
            RETURN app.id AS app_id, traffic_mbps * toFloat(appRow.ratio) AS assigned_mbps
            ORDER BY assigned_mbps DESC
            """.strip(),
            {
                "scenario": scenario,
                "traffic_mbps": float(traffic_mbps),
                "apps": [{"id": "LB-APP-01", "ratio": (2.0 / 3.0)}, {"id": "LB-APP-02", "ratio": (1.0 / 3.0)}],
            },
        )
    )

    # 6) Paths (PATH-A/B/C)
    path_rows = [
        {
            "id": "PATH-A",
            "src": "LB-EDGE-01",
            "dst": "LB-APP-01",
            "nodes": ["LB-EDGE-01", "Router-A", "APP-AGG-01", "LB-APP-01"],
            "hops": 3,
        },
        {
            "id": "PATH-B",
            "src": "LB-EDGE-01",
            "dst": "LB-APP-01",
            "nodes": ["LB-EDGE-01", "Router-B", "APP-AGG-01", "LB-APP-01"],
            "hops": 3,
        },
        {
            "id": "PATH-C",
            "src": "LB-EDGE-01",
            "dst": "LB-APP-01",
            "nodes": ["LB-EDGE-01", "Router-C", "APP-AGG-01", "LB-APP-01"],
            "hops": 3,
        },
        {
            "id": "PATH-A2",
            "src": "LB-EDGE-01",
            "dst": "LB-APP-02",
            "nodes": ["LB-EDGE-01", "Router-A", "APP-AGG-01", "LB-APP-02"],
            "hops": 3,
        },
        {
            "id": "PATH-B2",
            "src": "LB-EDGE-01",
            "dst": "LB-APP-02",
            "nodes": ["LB-EDGE-01", "Router-B", "APP-AGG-01", "LB-APP-02"],
            "hops": 3,
        },
        {
            "id": "PATH-C2",
            "src": "LB-EDGE-01",
            "dst": "LB-APP-02",
            "nodes": ["LB-EDGE-01", "Router-C", "APP-AGG-01", "LB-APP-02"],
            "hops": 3,
        },
    ]
    stmts.append(
        (
            """
            UNWIND $paths AS p
            MERGE (path:Path {scenario: $scenario, id: p.id})
            SET path.src = p.src,
                path.dst = p.dst,
                path.nodes = p.nodes,
                path.hops = p.hops;
            """.strip(),
            {
                "scenario": scenario,
                "paths": path_rows,
            },
        )
    )

    # 7) Flows + allocations (two violating flows)
    # Total traffic = 12 Mbps with weights 80/10/10 => branch shares: A=9.6, B=1.2, C=1.2
    # Flow-001 requested_rate=8 -> A=6.4 B=0.8 C=0.8
    # Flow-002 requested_rate=4 -> A=3.2 B=0.4 C=0.4 (dst=LB-APP-02)
    flow_002_dst = "LB-APP-02"
    flow_002_alloc = [
        {"path_id": "PATH-A2", "rate_mbps": 3.2},
        {"path_id": "PATH-B2", "rate_mbps": 0.4},
        {"path_id": "PATH-C2", "rate_mbps": 0.4},
    ]
    stmts.append(
        (
            """
            UNWIND $flows AS row
            MERGE (f:Flow {scenario: $scenario, id: row.flow_id})
            SET f.flow_id = row.flow_id,
                f.src = row.src,
                f.dst = row.dst,
                f.requested_rate = row.requested_rate,
                f.rate = row.requested_rate,
                f.sla_min_bw = row.sla_min_bw,
                f.sla_max_latency = row.sla_max_latency,
                f.latency = row.latency,
                f.status = row.status;
            """.strip(),
            {
                "scenario": scenario,
                "flows": [
                    {
                        "flow_id": "FLOW-001",
                        "src": "LB-EDGE-01",
                        "dst": "LB-APP-01",
                        "requested_rate": 8.0,
                        "sla_min_bw": 0.0,
                        "sla_max_latency": 20.0,
                        "latency": 30.0,
                        "status": "VIOLATED",
                        "alloc": [
                            {"path_id": "PATH-A", "rate_mbps": 6.4},
                            {"path_id": "PATH-B", "rate_mbps": 0.8},
                            {"path_id": "PATH-C", "rate_mbps": 0.8},
                        ],
                    },
                    {
                        "flow_id": "FLOW-002",
                        "src": "LB-EDGE-01",
                        "dst": flow_002_dst,
                        "requested_rate": 4.0,
                        "sla_min_bw": 0.0,
                        "sla_max_latency": 20.0,
                        "latency": 30.0,
                        "status": "VIOLATED",
                        "alloc": flow_002_alloc,
                    },
                ],
            },
        )
    )

    stmts.append(
        (
            """
            UNWIND $flows AS row
            MATCH (f:Flow {scenario: $scenario, id: row.flow_id})
            OPTIONAL MATCH (f)-[old:USES_PATH]->(:Path {scenario: $scenario})
            WITH f, row, collect(old) AS olds
            FOREACH (r IN olds | DELETE r)
            WITH f, row
            UNWIND row.alloc AS a
            MATCH (p:Path {scenario: $scenario, id: a.path_id})
            MERGE (f)-[u:USES_PATH]->(p)
            SET u.rate_mbps = toFloat(a.rate_mbps);
            """.strip(),
            {
                "scenario": scenario,
                "flows": [
                    {
                        "flow_id": "FLOW-001",
                        "alloc": [
                            {"path_id": "PATH-A", "rate_mbps": 6.4},
                            {"path_id": "PATH-B", "rate_mbps": 0.8},
                            {"path_id": "PATH-C", "rate_mbps": 0.8},
                        ],
                    },
                    {
                        "flow_id": "FLOW-002",
                        "alloc": flow_002_alloc,
                    },
                ],
            },
        )
    )

    return stmts


async def _run_seed(
    *,
    config_path: str,
    server_name: str | None,
    write_tool_name: str,
    scenario: str,
    traffic_mbps: float,
) -> None:
    tool_map = await load_tools_from_mcp_json(config_path=config_path, server_name=server_name)
    if write_tool_name not in tool_map:
        raise ValueError(f"Write tool not found: {write_tool_name}, available: {list(tool_map.keys())}")

    write_tool = tool_map[write_tool_name]

    statements = _demo_statements(scenario=scenario, traffic_mbps=traffic_mbps)
    print(f"[seed_multipath] scenario={scenario} statements={len(statements)}")

    for idx, (query, params) in enumerate(statements, start=1):
        print(f"[seed_multipath] ({idx}/{len(statements)}) running...")
        await write_tool.ainvoke({"query": query, "params": params})

    print("[seed_multipath] done")


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed a multi-path QoS demo scenario to Neo4j via MCP")
    parser.add_argument("--scenario", default="QOS_DEMO", help="Scenario identifier (default: QOS_DEMO)")
    parser.add_argument("--traffic", type=float, default=12.0, help="Total traffic Mbps for branch load distribution (default: 12.0)")
    parser.add_argument(
        "--mcp-config",
        default=None,
        help="Path to MCP config file (default: MCP_CONFIG_PATH env; otherwise qos-system-lg/mcp.json)",
    )
    parser.add_argument("--server-name", default=None, help="MCP server name (default: MCP_SERVER_NAME env)")
    parser.add_argument(
        "--write-tool",
        default=None,
        help="Write tool name (default: MCP_WRITE_TOOL_NAME env or write_neo4j_cypher)",
    )
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[2]
    load_dotenv(dotenv_path=repo_root / "qos-system-lg" / ".env")
    load_dotenv()

    default_cfg = (repo_root / "qos-system-lg" / "mcp.json").resolve()
    cfg_raw = args.mcp_config or os.getenv("MCP_CONFIG_PATH")
    if cfg_raw:
        cfg_path = Path(cfg_raw).expanduser()
        if not cfg_path.is_absolute():
            cfg_path = (repo_root / "qos-system-lg" / cfg_raw).expanduser()
        config_path = cfg_path.resolve()
    else:
        config_path = default_cfg
    if not config_path.exists():
        config_path = default_cfg

    write_tool = args.write_tool or (os.getenv("MCP_WRITE_TOOL_NAME") or "write_neo4j_cypher")
    server_name = args.server_name or os.getenv("MCP_SERVER_NAME")

    asyncio.run(
        _run_seed(
            config_path=str(config_path),
            server_name=server_name,
            write_tool_name=write_tool,
            scenario=str(args.scenario),
            traffic_mbps=float(args.traffic),
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
