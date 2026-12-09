#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <string>

#include "node.hpp"

int main(int argc, char** argv) {
    try {
        if (argc != 4 || !std::getenv("LAB4_DEVICE_KEY")) {
            throw std::runtime_error("Usage: node STATE_FILE NODE_ID API_PORT");
        }
        const auto id = std::stoll(argv[2]);
        const auto port = std::stoi(argv[3]);
        if (id <= 0 || port < 1 || port > 65535) {
            throw std::runtime_error("Invalid node ID or port.");
        }
        Node node(id, argv[1], Transport(static_cast<unsigned short>(port),
                                         std::getenv("LAB4_DEVICE_KEY")));
        std::string line;
        while (std::getline(std::cin, line)) {
            Json answer;
            try {
                answer = node.command(Json::parse(line));
            } catch (const std::exception& exc) {
                answer = {{"ok", false}, {"error", exc.what()}};
            }
            std::cout << answer.dump() << std::endl;
        }
    } catch (const std::exception& exc) {
        std::cerr << exc.what() << '\n';
        return 1;
    }
}
