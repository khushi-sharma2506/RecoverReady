import pytest

from src.engine.graph import (
    blocked_by_cycles,
    build_dependency_graph,
    critical_path,
    dependents,
    find_cycles,
    parse_edge,
    recovery_waves,
)
from src.models import DependencyEdge


def edge(i, wl, needs, kind="App"):
    return DependencyEdge(dependency_id=f"D{i}", workload_id=wl, depends_on_workload_id=needs, dependency_type=kind)


EDGES = [edge(1, "B", "A"), edge(2, "C", "B"), edge(3, "C", "D")]  # A -> B -> C, D -> C


def test_edges_point_from_prerequisite_to_dependent():
    g = build_dependency_graph(EDGES)
    assert g.has_edge("A", "B") and not g.has_edge("B", "A")


def test_waves_follow_dependencies():
    waves = recovery_waves(build_dependency_graph(EDGES))
    assert waves == {1: ["A", "D"], 2: ["B"], 3: ["C"]}


def test_cycle_is_found_and_blocks_downstream():
    g = build_dependency_graph(EDGES + [edge(4, "A", "B")])
    cycles = find_cycles(g)
    assert cycles == [["A", "B"]]
    assert blocked_by_cycles(g, cycles) == {"A", "B", "C"}
    waves = recovery_waves(g)
    assert any({"A", "B"} <= set(members) for members in waves.values())


def test_breaking_an_edge_removes_the_cycle():
    g = build_dependency_graph(EDGES + [edge(4, "A", "B")], removed=[parse_edge("D4", EDGES + [edge(4, "A", "B")])])
    assert find_cycles(g) == []


def test_parse_edge_forms():
    assert parse_edge("D1", EDGES) == ("A", "B")
    assert parse_edge("X->Y", EDGES) == ("Y", "X")
    with pytest.raises(ValueError):
        parse_edge("nonsense", EDGES)


def test_critical_path_takes_the_heaviest_chain():
    g = build_dependency_graph(EDGES)
    path, minutes = critical_path(g, {"A": 10, "B": 10, "C": 5, "D": 30})
    assert path == ["D", "C"] and minutes == 35
    path, minutes = critical_path(g, {"A": 20, "B": 20, "C": 5, "D": 30})
    assert path == ["A", "B", "C"] and minutes == 45


def test_node_filter_and_dependents():
    g = build_dependency_graph(EDGES, nodes=["A", "B"])
    assert set(g.nodes) == {"A", "B"} and g.number_of_edges() == 1
    assert dependents(build_dependency_graph(EDGES), "A") == {"B", "C"}


def test_supplied_dependencies_have_no_cycle_and_order_mobile_banking_last(dataset):
    g = build_dependency_graph(dataset.dependencies)
    assert find_cycles(g) == []
    waves = recovery_waves(g)
    wave = {n: w for w, ms in waves.items() for n in ms}
    for e in dataset.dependencies:
        assert wave[e.depends_on_workload_id] < wave[e.workload_id]
