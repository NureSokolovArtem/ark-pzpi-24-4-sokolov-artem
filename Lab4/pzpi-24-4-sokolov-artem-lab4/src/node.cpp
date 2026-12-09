#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <ctime>
#include <fstream>
#include <iomanip>
#include <numeric>
#include <random>
#include <sstream>
#include <stdexcept>
#include <utility>
#include <vector>

#include "node.hpp"

namespace {
using Wall = std::chrono::system_clock;

long long epoch_ms() {
    return std::chrono::duration_cast<std::chrono::milliseconds>(
        Wall::now().time_since_epoch()).count();
}

std::string utc_time() {
    auto now = Wall::now();
    auto seconds = Wall::to_time_t(now);
    std::tm date{};
    gmtime_s(&date, &seconds);
    std::ostringstream out;
    out << std::put_time(&date, "%Y-%m-%dT%H:%M:%S") << 'Z';
    return out.str();
}

std::string event_uuid() {
    std::random_device random;
    std::uniform_int_distribution<unsigned> octet(0, 255);
    std::array<unsigned, 16> bytes{};
    for (auto& byte : bytes) {
        byte = octet(random);
    }
    bytes[6] = (bytes[6] & 15) | 64;
    bytes[8] = (bytes[8] & 63) | 128;
    std::ostringstream out;
    out << std::hex << std::setfill('0');
    for (std::size_t i = 0; i < bytes.size(); ++i) {
        if (i == 4 || i == 6 || i == 8 || i == 10) {
            out << '-';
        }
        out << std::setw(2) << bytes[i];
    }
    return out.str();
}

bool accepted(int status) {
    return status == 200 || status == 201;
}

bool transient(int status) {
    return status == 0 || status == 408 || status == 429 || status >= 500;
}

Json reply_status(int value) {
    return {{"status", value}};
}
}

Node::Node(long long node_id, const std::filesystem::path& file, Transport transport)
    : id_(node_id), file_(file), transport_(std::move(transport)) {
    if (std::filesystem::exists(file_)) {
        std::ifstream input(file_, std::ios::binary);
        input >> state_;
        if (state_.at("node_id") != id_) {
            throw std::runtime_error("Saved state belongs to a different node.");
        }
    } else {
        state_ = {
            {"node_id", id_}, {"interval_seconds", default_interval},
            {"queue", Json::array()}, {"runs", Json::object()}, {"samples", Json::array()},
            {"log", Json::array()}, {"loss_count", 0}, {"last_ack", nullptr},
        };
        save(state_);
    }
}

std::string Node::node_path() const {
    return "/api/v1/nodes/" + std::to_string(id_);
}

std::string Node::event_path(long long run) const {
    return "/api/v1/runs/" + std::to_string(run) + "/nodes/" +
           std::to_string(id_) + "/events";
}

void Node::save(const Json& next) {
    auto temporary = file_;
    temporary += ".tmp";
    {
        std::ofstream output(temporary, std::ios::binary | std::ios::trunc);
        output.exceptions(std::ios::badbit | std::ios::failbit);
        output << next.dump(2) << '\n';
        output.close();
    }
    if (!MoveFileExW(temporary.c_str(), file_.c_str(),
                     MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
        throw std::runtime_error("Could not save node state.");
    }
    state_ = next;
}

void Node::add_log(Json& state, const std::string& type, const Json& data) {
    auto& log = state.at("log");
    log.push_back({{"time", utc_time()}, {"type", type}, {"data", data}});
    if (log.size() > 14) {
        log.erase(log.begin());
    }
}

bool Node::enqueue(Json& state, long long run, const std::string& kind) {
    auto& queue = state.at("queue");
    if (queue.size() >= queue_limit) {
        state["loss_count"] = state.at("loss_count").get<unsigned>() + 1;
        add_log(state, "overflow", {{"run_id", run}, {"kind", kind}});
        return false;
    }
    const Json payload = {
        {"event_id", event_uuid()}, {"kind", kind}, {"occurred_at", utc_time()},
    };
    queue.push_back({{"run_id", run}, {"payload", payload}, {"attempts", 0},
                     {"next_ms", 0}, {"blocked", false}});
    add_log(state, "queued", {{"run_id", run}, {"kind", kind}, {"event_id", payload.at("event_id")}});
    return true;
}

void Node::accept_messages(const Json& messages) {
    if (!messages.is_array()) {
        return;
    }
    auto next = state_;
    bool changed = false;
    for (const auto& message : messages) {
        const auto run = message.at("run_id").get<long long>();
        const auto id = std::to_string(run);
        if (next.at("runs").contains(id)) {
            continue;
        }
        next["runs"][id] = {
            {"message", message.at("message")}, {"confirmed_locally", false},
        };
        enqueue(next, run, "received");
        changed = true;
    }
    if (changed) {
        save(next);
    }
}

void Node::flush_events() {
    if (!link_enabled_) {
        return;
    }
    auto next = state_;
    auto& queue = next.at("queue");
    bool changed = false;
    for (auto event = queue.begin(); event != queue.end();) {
        if (event->at("blocked").get<bool>()) {
            ++event;
            continue;
        }
        if (event->at("next_ms").get<long long>() > epoch_ms()) {
            break;
        }
        const auto run = event->at("run_id").get<long long>();
        const auto& payload = event->at("payload");
        const auto response = transport_.request(L"POST", event_path(run), payload);
        changed = true;
        const bool acknowledged = accepted(response.status) && response.body.is_object()
                                  && response.body.contains("event_id")
                                  && response.body["event_id"] == payload["event_id"];
        if (acknowledged) {
            Json ack = {{"run_id", run}, {"payload", payload}, {"http", response.status},
                        {"server_id", response.body.at("id")}, {"late", response.body.at("late")}};
            next["last_ack"] = ack;
            add_log(next, "acknowledged", ack);
            event = queue.erase(event);
            continue;
        }
        if (!transient(response.status) && !accepted(response.status)) {
            (*event)["blocked"] = true;
            add_log(next, "rejected", {{"http", response.status}, {"run_id", run}});
            ++event;
            continue;
        }

        const int attempt = event->at("attempts").get<int>();
        const int delay = 1 << std::min(attempt, 3);
        (*event)["attempts"] = std::min(attempt + 1, 30);
        (*event)["next_ms"] = epoch_ms() + 1000LL * delay;
        add_log(next, "retry", {{"http", response.status}, {"delay", delay}, {"run_id", run}});
        break;
    }
    if (changed) {
        save(next);
    }
}

void Node::tick() {
    if (!link_enabled_) {
        return;
    }
    const auto now = Clock::now();
    if (now >= next_contact_) {
        const auto heartbeat = transport_.request(L"POST", node_path() + "/heartbeats");
        heartbeat_status_ = heartbeat.status;
        reachable_ = accepted(heartbeat.status);
        next_contact_ = now + std::chrono::seconds(state_.at("interval_seconds").get<int>());
        if (reachable_) {
            auto messages = transport_.request(L"GET", node_path() + "/messages");
            if (messages.status == 200) {
                accept_messages(messages.body);
            }
        }
    }
    flush_events();
}

Json Node::confirm(long long run) {
    const auto key = std::to_string(run);
    if (!state_.at("runs").contains(key)) {
        throw std::runtime_error("The node has not received this message.");
    }
    if (state_.at("runs").at(key).at("confirmed_locally").get<bool>()) {
        return {{"action", "already_confirmed"}};
    }

    auto next = state_;
    next["runs"][key]["confirmed_locally"] = true;
    const bool queued = enqueue(next, run, "confirmed");
    save(next);
    if (queued) {
        flush_events();
    }
    return {{"action", queued ? "confirmed" : "overflow"}};
}

Json Node::sample(double value) {
    if (!std::isfinite(value) || value < -40.0 || value > 125.0) {
        throw std::runtime_error("Temperature must be between -40 and 125.");
    }
    auto next = state_;
    auto& samples = next.at("samples");
    samples.push_back(value);
    if (samples.size() > sample_limit) {
        samples.erase(samples.begin());
    }
    save(next);
    return {{"samples", samples.size()}};
}

Json Node::change_interval(int interval) {
    if (interval < 1 || interval > 60) {
        throw std::runtime_error("Interval must be between 1 and 60 seconds.");
    }
    auto next = state_;
    const int previous = next.at("interval_seconds").get<int>();
    next["interval_seconds"] = interval;
    add_log(next, "configuration", {{"previous", previous}, {"interval", interval}});
    save(next);
    next_contact_ = {};
    return {{"interval_seconds", interval}};
}

Json Node::replay() const {
    const auto& previous = state_.at("last_ack");
    if (previous.is_null()) {
        throw std::runtime_error("There is no acknowledged event to replay.");
    }
    if (!link_enabled_) {
        return reply_status(0);
    }
    const auto response = transport_.request(L"POST",
        event_path(previous.at("run_id").get<long long>()), previous.at("payload"));
    Json output = reply_status(response.status);
    if (accepted(response.status) && response.body.is_object()) {
        output["server_id"] = response.body.at("id");
        output["same_server_id"] = response.body.at("id") == previous.at("server_id");
        output["event_id"] = response.body.at("event_id");
    }
    return output;
}

Json Node::view() const {
    auto snapshot = state_;
    const auto values = state_.at("samples").get<std::vector<double>>();
    snapshot["average"] = nullptr;
    if (!values.empty()) {
        const double sum = std::accumulate(values.begin(), values.end(), 0.0);
        snapshot["average"] = std::round(100 * sum / values.size()) / 100;
    }
    snapshot["link_enabled"] = link_enabled_;
    snapshot["reachable"] = reachable_;
    snapshot["heartbeat_status"] = heartbeat_status_;
    snapshot["queue_limit"] = queue_limit;
    return snapshot;
}

Json Node::command(const Json& request) {
    const auto operation = request.at("op").get<std::string>();
    Json result = Json::object();
    if (operation == "tick") {
        tick();
    } else if (operation == "confirm") {
        result = confirm(request.at("run_id").get<long long>());
    } else if (operation == "sample") {
        result = sample(request.at("temperature").get<double>());
    } else if (operation == "interval" || operation == "reset_interval") {
        result = change_interval(operation == "reset_interval" ? default_interval :
                                 request.at("seconds").get<int>());
    } else if (operation == "link") {
        if (const bool enabled = request.at("enabled").get<bool>(); enabled != link_enabled_) {
            auto next = state_;
            if (enabled) {
                for (auto& event : next.at("queue")) {
                    event["next_ms"] = 0;
                }
            }
            add_log(next, "link", {{"enabled", enabled}});
            save(next);
            link_enabled_ = enabled;
            reachable_ = false;
            next_contact_ = {};
        }
    } else if (operation == "replay") {
        result = replay();
    } else if (operation != "state") {
        throw std::runtime_error("Unknown node command.");
    }
    return {{"ok", true}, {"state", view()}, {"result", result}};
}
