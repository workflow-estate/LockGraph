// SPDX-License-Identifier: GPL-3.0-only
#include "lockgraph/Graph.h"
#include "llvm/Analysis/ValueTracking.h"
#include "llvm/IR/CFG.h"
#include "llvm/IR/DebugInfoMetadata.h"
#include "llvm/IR/Instructions.h"
#include "llvm/IR/Module.h"
#include "llvm/IR/PassManager.h"
#include "llvm/Passes/PassBuilder.h"
#if __has_include("llvm/Plugins/PassPlugin.h")
#include "llvm/Plugins/PassPlugin.h"
#else
#include "llvm/Passes/PassPlugin.h"
#endif
#include "llvm/Support/raw_ostream.h"
#include "llvm/Support/JSON.h"
#include <cstdint>
#include <deque>
#include <limits>
#include <optional>
#include <set>
#include <string>

using namespace llvm;
namespace {
using Lock = std::string;
using Held = std::set<Lock>;
using States = std::set<Held>;
struct Address {
    const GlobalVariable* global;
    int64_t offset;
    Lock name() const {
        return "@" + global->getName().str() + (offset ? "+" + std::to_string(offset) : "");
    }
};
using Bindings = std::map<const Argument*, Address>;

enum class Operation { None, Lock, Unlock, Unsupported };
Operation operation(StringRef n) {
    if (n == "pthread_mutex_lock" || n == "_ZNSt5mutex4lockEv" ||
        n == "_ZNSt3__15mutex4lockEv") return Operation::Lock;
    if (n == "pthread_mutex_unlock" || n == "_ZNSt5mutex6unlockEv" ||
        n == "_ZNSt3__15mutex6unlockEv") return Operation::Unlock;
    if (n.contains("trylock") || n.contains("try_lock") ||
        n.contains("timedlock") || n.contains("pthread_rwlock") ||
        n.contains("pthread_cond_wait") || n.contains("pthread_cond_timedwait") ||
        n.contains("pthread_spin_")) return Operation::Unsupported;
    return Operation::None;
}

const Function* callee(const CallBase& call) {
    return dyn_cast<Function>(call.getCalledOperand()->stripPointerCasts());
}

std::string location(const Instruction& i) {
    if (auto loc = i.getDebugLoc())
        return loc->getFilename().str() + ":" + std::to_string(loc.getLine()) +
               ":" + std::to_string(loc.getCol());
    return i.getFunction()->getName().str() + " (no debug location)";
}

class Analyzer {
    Module& module_;
    lockgraph::Graph graph_;
    std::set<std::string> limitations_;
    std::set<const Function*> reached_;
    std::size_t budget_ = 0;
    static constexpr std::size_t MaxSteps = 20000;
    static constexpr unsigned MaxDepth = 16;

    std::optional<Address> resolve(const Value* v, const Bindings& bindings) {
        if (!v->getType()->isPointerTy()) return std::nullopt;
        int64_t offset = 0;
        const Value* base = GetPointerBaseWithConstantOffset(
            v, offset, module_.getDataLayout(), false);
        if (auto* g = dyn_cast<GlobalVariable>(base)) return Address{g, offset};
        if (auto* a = dyn_cast<Argument>(base)) {
            auto it = bindings.find(a);
            if (it != bindings.end()) {
                int64_t old = it->second.offset;
                if ((offset > 0 && old > std::numeric_limits<int64_t>::max() - offset) ||
                    (offset < 0 && old < std::numeric_limits<int64_t>::min() - offset))
                    return std::nullopt;
                return Address{it->second.global, old + offset};
            }
        }
        return std::nullopt;
    }

    States analyze(const Function& f, const Held& initial, const Bindings& bindings,
                   const std::string& root, std::set<const Function*> stack) {
        reached_.insert(&f);
        if (stack.size() >= MaxDepth || !stack.insert(&f).second) {
            limitations_.insert("recursion/depth cutoff at " + f.getName().str());
            return {initial};
        }
        using Item = std::pair<const BasicBlock*, Held>;
        std::deque<Item> work;
        std::map<const BasicBlock*, States> seen;
        States exits;
        auto enqueue = [&](const BasicBlock* bb, const Held& held) {
            if (seen[bb].insert(held).second) work.emplace_back(bb, held);
        };
        enqueue(&f.getEntryBlock(), initial);
        while (!work.empty()) {
            if (budget_++ >= MaxSteps) {
                limitations_.insert("state budget exhausted at " + root);
                exits.insert(initial);
                break;
            }
            auto [bb, input] = std::move(work.front());
            work.pop_front();
            States states{input};
            for (const auto& inst : *bb) {
                auto* call = dyn_cast<CallBase>(&inst);
                if (!call) continue;
                auto* target = callee(*call);
                States next;
                for (const auto& held : states) {
                    if (!target) {
                        limitations_.insert("indirect call at " + location(inst));
                        next.insert(held);
                        continue;
                    }
                    auto op = operation(target->getName());
                    if (op == Operation::Lock || op == Operation::Unlock) {
                        auto address = call->arg_size() ? resolve(call->getArgOperand(0), bindings)
                                                       : std::nullopt;
                        Held after = held;
                        if (!address) {
                            limitations_.insert("unresolved mutex at " + location(inst));
                        } else {
                            auto lock = address->name();
                            if (op == Operation::Lock) {
                                for (const auto& previous : held)
                                    graph_.add(previous, lock, {root, f.getName().str(), location(inst), held});
                                after.insert(lock);
                            } else {
                                after.erase(lock);
                            }
                        }
                        next.insert(std::move(after));
                    } else if (op == Operation::Unsupported) {
                        limitations_.insert("unsupported synchronization " + target->getName().str() +
                                            " at " + location(inst));
                        next.insert(held);
                    } else if (!target->isDeclaration() && !target->isIntrinsic()) {
                        Bindings child;
                        for (const auto& arg : target->args()) {
                            if (arg.getArgNo() >= call->arg_size()) break;
                            if (auto address = resolve(call->getArgOperand(arg.getArgNo()), bindings))
                                child.emplace(&arg, *address);
                        }
                        auto returned = analyze(*target, held, child, root, stack);
                        next.insert(returned.begin(), returned.end());
                    } else {
                        // External code is opaque; assume no change to held locks.
                        if (!target->isIntrinsic())
                            limitations_.insert("external call not modeled: " + target->getName().str());
                        next.insert(held);
                    }
                    if (auto* invoke = dyn_cast<InvokeInst>(call))
                        enqueue(invoke->getUnwindDest(), held);
                }
                states = std::move(next);
                if (states.empty()) break;
            }
            const auto* term = bb->getTerminator();
            for (const auto& held : states) {
                if (isa<ReturnInst>(term)) exits.insert(held);
                else if (auto* invoke = dyn_cast<InvokeInst>(term))
                    enqueue(invoke->getNormalDest(), held);
                else for (auto* succ : successors(bb)) enqueue(succ, held);
            }
        }
        return exits;
    }
    void runRoot(const Function& f, const std::string& label, const Bindings& bindings = {}) {
        budget_ = 0;
        analyze(f, {}, bindings, label, {});
    }

public:
    explicit Analyzer(Module& module) : module_(module) {}
    void run(bool exportModel) {
        // Recognize direct pthread start routines, even when created in a helper.
        for (auto& f : module_)
            if (!f.isDeclaration())
                for (auto& bb : f)
                    for (auto& i : bb)
                        if (auto* call = dyn_cast<CallBase>(&i))
                            if (auto* target = callee(*call))
                                if (target->getName() == "pthread_create" && call->arg_size() >= 4)
                                    if (auto* start = dyn_cast<Function>(
                                            call->getArgOperand(2)->stripPointerCasts()))
                                        if (!start->isDeclaration()) {
                                            Bindings bindings;
                                            if (!start->arg_empty())
                                                if (auto address = resolve(call->getArgOperand(3), {}))
                                                    bindings.emplace(start->getArg(0), *address);
                                            runRoot(*start, "pthread:" + start->getName().str(), bindings);
                                        }
        if (auto* main = module_.getFunction("main"); main && !main->isDeclaration()) {
            runRoot(*main, "main");
        }
        // Library code and std::thread entry functions may have no visible creation call.
        // Scan otherwise-unreached functions, but label their execution context as unknown.
        for (auto& f : module_)
            if (!f.isDeclaration() && !reached_.count(&f))
                runRoot(f, "unknown:" + f.getName().str());

        auto cycles = graph_.cycles();
        if (exportModel) {
            json::Array candidates;
            for (const auto& cycle : cycles) {
                json::Array locks, edges;
                for (const auto& lock : cycle) locks.push_back(lock);
                for (std::size_t i = 1; i < cycle.size(); ++i) {
                    json::Array alternatives;
                    for (const auto& e : graph_.edges().at(cycle[i-1]).at(cycle[i])) {
                        json::Array held;
                        for (const auto& lock : e.held) held.push_back(lock);
                        alternatives.push_back(json::Object{
                            {"root", e.root}, {"function", e.function},
                            {"location", e.location}, {"held", std::move(held)}});
                    }
                    edges.push_back(std::move(alternatives));
                }
                candidates.push_back(json::Object{
                    {"cycle", std::move(locks)}, {"alternatives", std::move(edges)}});
            }
            json::Array limitations;
            for (const auto& limitation : limitations_) limitations.push_back(limitation);
            outs() << json::Value(json::Object{
                {"schema_version", 1}, {"candidates", std::move(candidates)},
                {"limitations", std::move(limitations)}}) << "\n";
        }
        for (const auto& cycle : cycles) {
            errs() << "LockGraph: potential deadlock: ";
            for (std::size_t i = 0; i < cycle.size(); ++i)
                errs() << (i ? " -> " : "") << cycle[i];
            errs() << "\n";
            for (std::size_t i = 1; i < cycle.size(); ++i) {
                const auto& e = graph_.evidence(cycle[i - 1], cycle[i]);
                errs() << "  " << cycle[i - 1] << " -> " << cycle[i] << " ["
                       << e.root << ", " << e.function << "] " << e.location << "\n";
            }
        }
        std::size_t edgeCount = 0;
        for (const auto& entry : graph_.edges()) edgeCount += entry.second.size();
        errs() << "LockGraph: " << graph_.edges().size() << " locks, " << edgeCount
               << " dependencies, " << cycles.size() << " cycle witness(es), "
               << limitations_.size() << " analysis limitation(s)\n";
        for (const auto& limitation : limitations_) errs() << "  limitation: " << limitation << "\n";
        errs() << "LockGraph: heuristic analysis; no proof of deadlock freedom.\n";
    }
};

struct LockGraphPass : PassInfoMixin<LockGraphPass> {
    bool exportModel = false;
    explicit LockGraphPass(bool exportModel = false) : exportModel(exportModel) {}
    PreservedAnalyses run(Module& m, ModuleAnalysisManager&) {
        Analyzer(m).run(exportModel);
        return PreservedAnalyses::all();
    }
};
} // namespace

extern "C" LLVM_ATTRIBUTE_WEAK PassPluginLibraryInfo llvmGetPassPluginInfo() {
    return {LLVM_PLUGIN_API_VERSION, "LockGraph", LLVM_VERSION_STRING,
        [](PassBuilder& pb) {
            pb.registerPipelineParsingCallback(
                [](StringRef name, ModulePassManager& mpm,
                   ArrayRef<PassBuilder::PipelineElement>) {
                    if (name != "detect-deadlock" && name != "export-lockgraph") return false;
                    mpm.addPass(LockGraphPass(name == "export-lockgraph"));
                    return true;
                });
        }};
}
