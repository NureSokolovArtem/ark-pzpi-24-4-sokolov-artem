#pragma once

#include <optional>
#include <string>

#include <json.hpp>

using Json = nlohmann::json;

struct Reply {
    int status;
    Json body;
};

class Transport {
public:
    Transport(unsigned short port, std::string key);
    Reply request(const std::wstring& method, const std::string& path,
                  const std::optional<Json>& body = std::nullopt) const;

private:
    unsigned short port_;
    std::wstring key_;
};
