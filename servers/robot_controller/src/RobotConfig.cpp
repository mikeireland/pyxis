#include "RobotConfig.h"
#include <iostream>
#include "toml.hpp"

RobotConfig g_config;

RobotConfig LoadRobotConfig(const std::string& filename) {
    RobotConfig c;
    toml::table config = toml::parse_file(filename);

    // Numeric settings: TOML key and where it goes.
    const struct {
        const char* key;
        double* value;
    } numbers[] = {
        {"roll_gain", &c.roll_gain},
        {"pitch_gain", &c.pitch_gain},
        {"roll_target", &c.roll_target},
        {"pitch_target", &c.pitch_target},
        {"z_acc_offset0", &c.z_acc_offset[0]},
        {"x_acc_offset0", &c.x_acc_offset[0]},
        {"y_acc_offset0", &c.y_acc_offset[0]},
        {"z_acc_offset1", &c.z_acc_offset[1]},
        {"x_acc_offset1", &c.x_acc_offset[1]},
        {"y_acc_offset1", &c.y_acc_offset[1]},
        {"z_acc_offset2", &c.z_acc_offset[2]},
        {"x_acc_offset2", &c.x_acc_offset[2]},
        {"y_acc_offset2", &c.y_acc_offset[2]},
    };
    for (const auto& n : numbers) {
        if (config[n.key].is_number()) {
            *n.value = config[n.key].value_or(*n.value);
        } else {
            std::cout << n.key << " not found in config file, using default value "
                      << *n.value << std::endl;
        }
    }

    // Local fix 2026-12-16: optional elevation direction, +1 or -1. Anything else is ignored.
    if (config["el_dir"]) {
        double dir = config["el_dir"].value_or(0.0);
        if (dir == 1.0 || dir == -1.0) {
            c.el_dir = (int) dir;
        } else {
            std::cout << "el_dir in the config file must be 1 or -1; ignored" << std::endl;
        }
    }

    c.port = config["port"].value_or(c.port);
    c.ip = config["IP"].value_or(c.ip);
    c.mode = config["mode"].value_or(c.mode);
    return c;
}
