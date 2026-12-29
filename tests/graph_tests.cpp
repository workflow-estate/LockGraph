// SPDX-License-Identifier: GPL-3.0-only
#include "lockgraph/Graph.h"
#include <cstdlib>
#include <iostream>
using lockgraph::Graph;
void check(bool ok) { if (!ok) { std::cerr << "graph test failed\n"; std::exit(1); } }
int main() {
    Graph g;
    g.add("A", "B", {"t1", "f1", "file.cpp:1", {"A"}});
    g.add("B", "C", {"t2", "f2", "file.cpp:2", {"B"}});
    check(g.cycles().empty());
    g.add("C", "A", {"t3", "f3", "file.cpp:3", {"C"}});
    auto cycles = g.cycles();
    check(cycles.size() == 1);
    check(cycles[0] == lockgraph::Cycle({"A", "B", "C", "A"}));
    check(g.evidence("A", "B").root == "t1");
    g.add("A", "B", {"t1", "f1", "file.cpp:1", {"A", "gate"}});
    g.add("A", "B", {"t1", "f1", "file.cpp:1", {"A", "gate"}});
    check(g.edges().at("A").at("B").size() == 2);
    g.add("D", "D", {"t4", "f4", "file.cpp:4", {"D"}});
    check(g.cycles().size() == 2);
    Graph diamond;
    diamond.add("A", "B", {});
    diamond.add("A", "C", {});
    diamond.add("B", "D", {});
    diamond.add("C", "D", {});
    check(diamond.cycles().empty());
    Graph deep;
    for (int i = 0; i < 50000; ++i)
        deep.add(std::to_string(i), std::to_string(i + 1), {});
    deep.add("50000", "49999", {});
    check(deep.cycles() == std::vector<lockgraph::Cycle>{{"49999", "50000", "49999"}});
    std::cout << "graph tests passed\n";
}
