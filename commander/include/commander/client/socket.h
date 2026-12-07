#ifndef COMMANDER_CLIENT_SOCKET_H
#define COMMANDER_CLIENT_SOCKET_H

#include <nlohmann/json.hpp>
#include <zmq.hpp>
#include <fmt/core.h>

#include <future>

namespace commander::client
{
    using nlohmann::json;

    struct Socket
    {
        // Local fix 2026-12-08: every send/receive is now bounded by timeout_ms (default 5 s; a negative
        // value waits forever, the old behaviour). Before, a call to a server that was off (e.g.
        // CM.enableLEDs while Dextra is off) blocked the calling thread - often a camera thread -
        // forever. On a timeout or a ZeroMQ error the REQ socket is closed and a fresh one is connected
        // (a REQ socket that sent a request but got no reply cannot be used again), and
        // std::runtime_error is thrown: callers must catch it.
        static constexpr int DEFAULT_TIMEOUT_MS = 5000;

        Socket(std::string socket, int timeout_ms = DEFAULT_TIMEOUT_MS);

        ~Socket() = default;

        // Local fix 2026-12-08: change the timeout for the following calls (e.g. a long homing move)
        void set_timeout(int timeout_ms);
        int get_timeout() const { return timeout_ms_; }

        template <typename Res, typename... Ts>
        Res send(std::string_view command_name, Ts... ts) {
            json args = json::array({json(ts)...});

            send(command_name, args);

            auto result = recv();

            return result.get<Res>();

        }

        template <typename Res, typename... Ts>
        std::future<Res> send_async(std::string_view command_name, Ts... ts) {
            return std::async(std::launch::async, [this, command_name, ts...]() {
                return send<Res>(command_name, ts...);
            });

        }

        void send(std::string_view command_name, json args);

        json recv();

        // Local fix 2026-12-08: endpoint and timeout kept so the socket can be re-created
        std::string endpoint_;
        int timeout_ms_;
        zmq::context_t ctx;
        zmq::socket_t sock;

    private:
        void open_socket();  // Local fix 2026-12-08: create, configure and connect sock
        [[noreturn]] void reset_and_throw(const std::string &what); // Local fix 2026-12-08
    };

} // namespace commander::client

#endif // COMMANDER_CLIENT_SOCKET_H