#pragma once

#include <chrono>
#include <filesystem>
#include <string>

#include "transport.hpp"

class Node {
public:
    Node(long long node_id, const std::filesystem::path& file, Transport transport);
    Json command(const Json& request);

private:
    static constexpr int default_interval = 4;
    static constexpr std::size_t queue_limit = 8;
    static constexpr std::size_t sample_limit = 5;
    using Clock = std::chrono::steady_clock;

    long long id_;
    std::filesystem::path file_;
    Transport transport_;
    Json state_;
    bool link_enabled_ = true;
    bool reachable_ = false;
    int heartbeat_status_ = 0;
    Clock::time_point next_contact_{};

    std::string node_path() const;
    std::string event_path(long long run) const;
    void save(const Json& next);
    static void add_log(Json& state, const std::string& type, const Json& data = Json::object());
    static bool enqueue(Json& state, long long run, const std::string& kind);
    void tick();
    void accept_messages(const Json& messages);
    void flush_events();
    Json confirm(long long run);
    Json sample(double value);
    Json change_interval(int interval);
    Json replay() const;
    Json view() const;
};
