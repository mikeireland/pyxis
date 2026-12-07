// RobotStates.h
// The two Robot Control (RC) state machines, named as in Olivia Anderson's
// ENGN4712 final report (2026):
//   RC GSS (Global Server State): what the robot loop is doing.
//   RC ST  (Star Tracker): where the robot is in star acquisition and tracking.
//
// The numeric values go over the wire as the "loop_status" and "st_status" ints
// in RC.status, and RC.set_st takes an ST number. They must not change, and must
// match gui/classes/robot_states.py.
#ifndef ROBOT_STATES_H_INCLUDE_GUARD
#define ROBOT_STATES_H_INCLUDE_GUARD

enum class GssState : int {
    ROBOT_IDLE = 1,
    ROBOT_TRANSLATE = 2,
    ROBOT_RESONANCE = 3,
    ROBOT_TRACK = 4,
    ROBOT_DISCONNECT = 5,
};

enum class StState : int {
    ST_IDLE = 0,
    ST_READY_TO_SLEW = 1,
    ST_SLEW_BLIND = 2,
    ST_SLEW_CLOSE = 3,
    ST_CENTROIDING = 4,
    ST_ERROR = 5,
};

constexpr const char* to_string(GssState s) {
    switch (s) {
        case GssState::ROBOT_IDLE:       return "ROBOT_IDLE";
        case GssState::ROBOT_TRANSLATE:  return "ROBOT_TRANSLATE";
        case GssState::ROBOT_RESONANCE:  return "ROBOT_RESONANCE";
        case GssState::ROBOT_TRACK:      return "ROBOT_TRACK";
        case GssState::ROBOT_DISCONNECT: return "ROBOT_DISCONNECT";
    }
    return "UNKNOWN";
}

constexpr const char* to_string(StState s) {
    switch (s) {
        case StState::ST_IDLE:          return "ST_IDLE";
        case StState::ST_READY_TO_SLEW: return "ST_READY_TO_SLEW";
        case StState::ST_SLEW_BLIND:    return "ST_SLEW_BLIND";
        case StState::ST_SLEW_CLOSE:    return "ST_SLEW_CLOSE";
        case StState::ST_CENTROIDING:   return "ST_CENTROIDING";
        case StState::ST_ERROR:         return "ST_ERROR";
    }
    return "UNKNOWN";
}

// True if n is the number of an RC ST state (used to check RC.set_st input).
constexpr bool is_valid_st_state(int n) {
    return n >= static_cast<int>(StState::ST_IDLE) && n <= static_cast<int>(StState::ST_ERROR);
}

#endif
