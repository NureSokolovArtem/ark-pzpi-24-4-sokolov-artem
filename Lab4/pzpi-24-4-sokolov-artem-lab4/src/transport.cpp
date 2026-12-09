#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winhttp.h>

#include <array>
#include <memory>
#include <utility>

#include "transport.hpp"

namespace {
struct CloseHttp {
    void operator()(void* handle) const { WinHttpCloseHandle(handle); }
};

using Handle = std::unique_ptr<void, CloseHttp>;
}

Transport::Transport(unsigned short port, std::string key)
    : port_(port), key_(key.begin(), key.end()) {}

Reply Transport::request(const std::wstring& method, const std::string& path,
                         const std::optional<Json>& body) const {
    Handle session(WinHttpOpen(L"Lab4-IoT/1.0", WINHTTP_ACCESS_TYPE_NO_PROXY, nullptr,
                               nullptr, 0));
    if (!session) {
        return {0, nullptr};
    }
    WinHttpSetTimeouts(session.get(), 900, 900, 900, 900);
    Handle service(WinHttpConnect(session.get(), L"127.0.0.1", port_, 0));
    if (!service) {
        return {0, nullptr};
    }
    std::wstring resource(path.begin(), path.end());
    Handle request(WinHttpOpenRequest(service.get(), method.c_str(), resource.c_str(), nullptr,
                                      WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES, 0));
    if (!request) {
        return {0, nullptr};
    }

    DWORD redirect = WINHTTP_OPTION_REDIRECT_POLICY_NEVER;
    if (!WinHttpSetOption(request.get(), WINHTTP_OPTION_REDIRECT_POLICY, &redirect,
                          sizeof(redirect))) {
        return {0, nullptr};
    }
    std::wstring headers = L"X-Node-Key: " + key_ + L"\r\nAccept: application/json\r\n";
    std::string payload;
    if (body) {
        headers += L"Content-Type: application/json\r\n";
        payload = body->dump();
    }
    auto size = static_cast<DWORD>(payload.size());
    if (!WinHttpSendRequest(request.get(), headers.c_str(), static_cast<DWORD>(headers.size()),
                            payload.empty() ? nullptr : payload.data(), size, size, 0) ||
        !WinHttpReceiveResponse(request.get(), nullptr)) {
        return {0, nullptr};
    }
    DWORD status = 0, bytes = sizeof(status);
    if (!WinHttpQueryHeaders(request.get(), WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                             WINHTTP_HEADER_NAME_BY_INDEX, &status, &bytes, WINHTTP_NO_HEADER_INDEX)) {
        return {0, nullptr};
    }

    std::string raw;
    std::array<char, 4096> chunk{};
    DWORD read = 0;
    do {
        if (!WinHttpReadData(request.get(), chunk.data(), static_cast<DWORD>(chunk.size()), &read)) {
            return {0, nullptr};
        }
        raw.append(chunk.data(), read);
        if (raw.size() > 1024 * 1024) {
            return {0, nullptr};
        }
    } while (read);
    auto parsed = Json::parse(raw, nullptr, false);
    return {static_cast<int>(status), parsed.is_discarded() ? Json(nullptr) : std::move(parsed)};
}
