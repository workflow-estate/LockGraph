// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include <algorithm>
#include <utility>
#include <map>
#include <string>
#include <set>
#include <tuple>
#include <vector>

namespace lockgraph {
struct Evidence {
    std::string root, function, location;
    std::set<std::string> held;
    bool operator==(const Evidence& other) const {
        return std::tie(root, function, location, held) ==
               std::tie(other.root, other.function, other.location, other.held);
    }
};
using Cycle = std::vector<std::string>;

class Graph {
    using Neighbors = std::map<std::string, std::vector<Evidence>>;
    std::map<std::string, Neighbors> edges_;
public:
    void add(const std::string& from, const std::string& to, Evidence evidence) {
        auto& alternatives = edges_[from][to];
        if (std::find(alternatives.begin(), alternatives.end(), evidence) == alternatives.end())
            alternatives.push_back(std::move(evidence));
        edges_.try_emplace(to);
    }
    const auto& edges() const { return edges_; }
    const Evidence& evidence(const std::string& from, const std::string& to) const {
        return edges_.at(from).at(to).front();
    }
    // DFS back edges produce actual directed cycle witnesses (not all possible cycles).
    std::vector<Cycle> cycles() const {
        // Keep DFS frames on the heap so long dependency chains cannot
        // exhaust the call stack. Each frame resumes at the next outgoing edge.
        struct Frame {
            Neighbors::const_iterator next, end;
        };
        std::vector<Frame> stack;
        std::set<std::string> visited;
        std::map<std::string, std::size_t> active;
        Cycle path;
        std::vector<Cycle> result;
        auto enter = [&](const std::string& lock) {
            const auto& neighbors = edges_.at(lock);
            visited.insert(lock);
            active.emplace(lock, path.size());
            path.push_back(lock);
            stack.push_back({neighbors.begin(), neighbors.end()});
        };
        for (const auto& [root, neighbors] : edges_) {
            if (visited.count(root)) continue;
            enter(root);
            while (!stack.empty()) {
                auto& frame = stack.back();
                if (frame.next == frame.end) {
                    active.erase(path.back());
                    path.pop_back();
                    stack.pop_back();
                    continue;
                }
                const auto& target = (frame.next++)->first;
                if (auto it = active.find(target); it != active.end()) {
                    result.emplace_back(path.begin() + it->second, path.end());
                    result.back().push_back(target);
                } else if (!visited.count(target)) {
                    enter(target);
                }
            }
        }
        return result;
    }
};
}
