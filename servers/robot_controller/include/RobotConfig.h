// RobotConfig.h
// Robot Control (RC) server settings, loaded once from the TOML config file
// (e.g. config/NavisRobotControl.toml) by LoadRobotConfig().
#ifndef ROBOT_CONFIG_H_INCLUDE_GUARD
#define ROBOT_CONFIG_H_INCLUDE_GUARD

#include <string>

struct RobotConfig {
    // Platform Levelling: proportional gains, and the level targets in arcsec.
    // The targets are calibrated offsets (the accelerometers are not mounted level).
    // RC.update_offsets adds to roll_target and pitch_target at run time.
    double roll_gain = -0.08;
    double pitch_gain = -0.08;
    double roll_target = 0.0;
    double pitch_target = 0.0;

    // Zero offsets for accelerometers 0-2 (TOML keys x_acc_offset0 ... z_acc_offset2).
    double x_acc_offset[3] = {0.0, 0.0, 0.0};
    double y_acc_offset[3] = {0.0, 0.0, 0.0};
    double z_acc_offset[3] = {0.0, 0.0, 0.0};

    // Local fix 2026-12-16: elevation direction (TOML key el_dir): +1 if a rising goniometer step
    // count raises the altitude, -1 if it lowers it, 0 = not given (RC.set_el_dir must be sent).
    int el_dir = 0;

    // Commander server address, and "Interactive" mode for a local console.
    std::string port = "4200";
    std::string ip = "192.168.1.4";
    std::string mode;
};

// The settings in use, set in main() from the config file.
extern RobotConfig g_config;

// Read the config file. Keys that are missing keep the defaults above, with a message.
RobotConfig LoadRobotConfig(const std::string& filename);

#endif
