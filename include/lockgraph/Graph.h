// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <algorithm>
#include <functional>
#include <map>
#include <string>
#include <vector>

namespace lockgraph {
struct Evidence {
    std::string root, function, location;
};
using Cycle = std::vector<std::string>;

class Graph {
    std::map<std::string, std::map<std::string, Evidence>> edges_;
public:
    void add(const std::string& from, const std::string& to, Evidence evidence) {
        edges_[from].try_emplace(to, std::move(evidence));
        edges_.try_emplace(to);
    }
    const auto& edges() const { return edges_; }
    const Evidence& evidence(const std::string& from, const std::string& to) const {
        return edges_.at(from).at(to);
    }
    // DFS back edges produce actual directed cycle witnesses (not all possible cycles).
    std::vector<Cycle> cycles() const {
        std::map<std::string, unsigned> color;
        std::map<std::string, std::size_t> index;
        Cycle path;
        std::vector<Cycle> result;
        std::function<void(const std::string&)> visit = [&](const std::string& u) {
            color[u] = 1;
            index[u] = path.size();
            path.push_back(u);
            for (const auto& [v, evidence] : edges_.at(u)) {
                if (color[v] == 0) {
                    visit(v);
                } else if (color[v] == 1) {
                    Cycle cycle(path.begin() + index.at(v), path.end());
                    cycle.push_back(v);
                    result.push_back(std::move(cycle));
                }
            }
            path.pop_back();
            color[u] = 2;
        };
        for (const auto& [u, neighbors] : edges_)
            if (color[u] == 0) visit(u);
        return result;
    }
};
}
