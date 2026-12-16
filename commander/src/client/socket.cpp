#include <commander/client/socket.h>

namespace commander::client
{

    // Local fix 2026-12-08: bounded waits, see socket.h
    Socket::Socket(std::string socket, int timeout_ms) : endpoint_(socket),
                                         timeout_ms_(timeout_ms),
                                         ctx(1),
                                         sock(ctx, zmq::socket_type::req)
    {
        open_socket();
    }

    // Local fix 2026-12-08: LINGER 0 so that closing a socket with an unanswered request never blocks
    void Socket::open_socket()
    {
        const int t = timeout_ms_ < 0 ? -1 : timeout_ms_;
        sock.set(zmq::sockopt::linger, 0);
        sock.set(zmq::sockopt::rcvtimeo, t);
        sock.set(zmq::sockopt::sndtimeo, t);
        sock.connect(endpoint_);
    }

    // Local fix 2026-12-08
    void Socket::set_timeout(int timeout_ms)
    {
        timeout_ms_ = timeout_ms;
        const int t = timeout_ms_ < 0 ? -1 : timeout_ms_;
        sock.set(zmq::sockopt::rcvtimeo, t);
        sock.set(zmq::sockopt::sndtimeo, t);
    }

    // Local fix 2026-12-08: a REQ socket whose request got no reply refuses to send again (EFSM), so
    // throw it away and connect a fresh one; then report the failure to the caller.
    void Socket::reset_and_throw(const std::string &what)
    {
        try {
            sock.close();
            sock = zmq::socket_t(ctx, zmq::socket_type::req);
            open_socket();
        } catch (const zmq::error_t &e) {
            fmt::print("[socket] could not re-create the socket to {}: {}\n", endpoint_, e.what());
        }
        throw std::runtime_error(fmt::format("[socket] {} ({})", what, endpoint_));
    }

    void Socket::send(std::string_view command_name, json args)
    {
        // Fix 2026-12-16: since commit 8044700 (May 2025) the server puts the brackets around the
        // arguments itself. This client still sent its own as well, so every command with arguments
        // arrived as one single argument and failed ("Missing argument ..."): the tip/tilt servo, the
        // fringe scan (CA.moveSDC) and the centroid mode of the star tracker. Send them without.
        std::string message(command_name);
        if (args.is_array()) {
            std::string list = args.dump();
            if (!args.empty()) message += " " + list.substr(1, list.size() - 2);
        } else if (!args.is_null()) {
            message += " " + args.dump();
        }
        // Local fix 2026-12-08: bounded by SNDTIMEO; errors re-create the socket and throw
        zmq::send_result_t res;
        try {
            res = sock.send(zmq::message_t(message.c_str(), message.size()), zmq::send_flags::none);
        } catch (const zmq::error_t &e) {
            reset_and_throw(fmt::format("error sending {}: {}", command_name, e.what()));
        }
        if (!res)
        {
            reset_and_throw(fmt::format("could not send {} within {} ms", command_name, timeout_ms_));
        }
    }

    json Socket::recv()
    {
        zmq::message_t msg;
        // Local fix 2026-12-08: bounded by RCVTIMEO (this used to wait forever); a timeout or error
        // re-creates the socket and throws
        zmq::recv_result_t recv_res;
        try {
            recv_res = sock.recv(msg, zmq::recv_flags::none);
        } catch (const zmq::error_t &e) {
            reset_and_throw(fmt::format("error receiving reply: {}", e.what()));
        }
        if (!recv_res)
        {
            reset_and_throw(fmt::format("no reply within {} ms", timeout_ms_));
        }

        auto result = std::string(static_cast<char *>(msg.data()), msg.size());

#ifdef DEBUG   // Fix 2026-12-16: the tip/tilt servo gets about 200 replies a second
        fmt::print("Received: {}\n", result);
#endif

        return json::parse(result);
    }

} // namespace commander::client
