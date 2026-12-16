#include <mutex>
#include "RobotStates.h"
#include "RobotConfig.h"

constexpr double PI = 3.14159265358979323846;
constexpr double DEG_TO_RAD = PI / 180.0;
constexpr double ARCSEC_TO_RAD = DEG_TO_RAD / 3600.0; // Arcseconds to radians conversion factor
constexpr double ROBOT_RADIUS = 0.295; // Radius of the robot in meters, from centre to the wheels.
constexpr double ACT_RADIUS = 0.1705; // Radius of the actuators in meters, from centre of robot to the actuators.
constexpr double SIN30 = 0.5; // sin(30 degrees)
constexpr double COS30 = 0.8660254037844386; // cos(30 degrees) = sqrt(3)/2


// Settings from the TOML config file (levelling gains/targets, accelerometer offsets)
// are in g_config: see RobotConfig.h.

// For the watchdog thread
extern int alive_counter;
extern int last_alive_counter;

// A structure to hold the velocities of the robo
struct Velocities
{
    double velocity; // An overall scale parameter.
    double x,y,z,roll,yaw,pitch,el;
};

struct Doubles 
{
    double x = 0; 
    double y = 0;
    double z = 0;
};

// Status that can be returned through the server
struct Status {
	double roll, pitch; // Current roll and pitch angles from accelerometers.
    int delta_motors[7] = {0, 0, 0, 0, 0, 0, 0}; // Motor delta-steps
    GssState loop_status = GssState::ROBOT_IDLE; // RC GSS
    int loop_counter = 0;
    StState st_status = StState::ST_IDLE; // RC ST
    // Local fix 2026-12-08 (evening): goniometer limit inputs as read by the Teensy.
    // -1: the firmware does not report them (version < 3); -2: no reading yet;
    // 0-3: bit 0 = pin 15 high, bit 1 = pin 17 high. Read only: nothing acts on it.
    int gonio_limits = -1;
    // 2026-12-17: copies of g_link and g_fault (below), made under the lock when the status is asked for
    const char* link = "";
    std::string fault;
};

// The header for robotThread.cpp, which contains the main robot loop
extern GssState GLOBAL_SERVER_STATUS; // RC GSS
extern bool GLOBAL_STATUS_CHANGED;
extern int loop_counter;
extern Velocities g_vel, g_zero_vel;

extern Status g_status;
extern std::mutex GLOB_STATUS_LOCK;
// 2026-12-17: the board that drives the motors, and why the robot last stopped by itself (both in RC.status).
extern const char* g_link;      // "not started", "ok", "searching for the board"
extern std::string g_fault;     // "" if nothing is wrong; guarded by GLOB_STATUS_LOCK
constexpr double LINK_MAX_SILENCE_S = 0.5;  // no readings for this long while driving: look for the board again
constexpr double BAD_READINGS_S = 0.3;      // readings that make no sense for this long: stop tracking
void MoveSingleActuator(int actuator_index, double velocity);
void MoveSingleMotor(int motor_index, double velocity);

// Gains and integral terms for yaw and elevation control
// TODO: These should be in a struct, and passed to the robot loop, 
// rather than being global variables. Could be a global struct too.
extern double g_ygain;
extern double g_egain;
extern double g_yint;
extern double g_eint;
extern double g_esum;
extern double g_ysum;
extern double g_az;
extern double g_alt;
extern double g_az_off;
extern double g_alt_off;
extern double g_yaw_target;
extern double g_el_target;
// Local fix 2026-12-08: end time of the current blind slew (steady_clock seconds; the slew is
// stopped if it has not reached its target by then), and whether it should end in ST_IDLE
// (set_el_90) instead of ST_SLEW_CLOSE.
extern double g_slew_deadline_s;
extern bool g_slew_end_idle;
double steady_seconds();
// Local fix 2026-12-09: which way the goniometer changes the altitude the star tracker sees.
// +1: a rising goniometer step count raises the altitude (what the code always assumed);
// -1: a rising step count lowers it. Which one is true depends on which side of vertical the
// telescope leans, so it is measured on the sky (two plate solves around a small goniometer
// move) and set with RC.set_el_dir. Used by the blind slew and by the closed loop.
extern int g_el_dir;
extern bool g_el_dir_set; // true once the direction is known: "el_dir" in the config file, or RC.set_el_dir
extern const char* g_el_dir_from; // "default", "config" or "command" (Local fix 2026-12-16)

// Local fix 2026-12-16: closed-loop (ST_SLEW_CLOSE) PI servo, see track().
extern double g_offset_time_s;           // steady_seconds() when the last star tracker offsets arrived (0: never)
constexpr double ST_FRESH_S = 3.0;       // the integral terms only grow for this long after each new offset
constexpr double ST_COAST_MAX_S = 120.0; // without any new offset for this long, stop turning
constexpr double ST_INT_MAX_ERR = 600.0; // arcsec: larger offsets count as this in the integral terms, so that neither the
                                         // first approach nor one wrong solve teaches them a rate far from the sky's
constexpr double ST_YAW_INT_MAX = 120.0; // arcsec/s: largest yaw rate from the integral term (the sky: 78 at altitude 80 deg)
constexpr double ST_EL_INT_MAX = 30.0;   // arcsec/s: largest elevation rate from the integral term (the sky: at most 12)
// 2026-12-17: largest closed-loop rates. An offset of 1800" (the most when it starts) asks for 90"/s; a wrong solve
// tens of degrees off asked for 5000"/s.
constexpr double ST_YAW_MAX = 600.0;
constexpr double ST_EL_MAX = 300.0;

// Local fix 2026-12-16: RC.nudge, a small extra turn on top of the closed loop (ST_SLEW_CLOSE), for the
// search for the star on the fibre injection camera. See nudge() and track(). All in arcsec, seconds.
struct Nudge {
    bool active = false;
    double az = 0.0, alt = 0.0;             // turn asked for
    double az_rate = 0.0, alt_rate = 0.0;   // speed, always positive
    double az_left = 0.0, alt_left = 0.0;   // what is left of it
    double yaw_steps0 = 0.0, el_steps0 = 0.0; // step counts at the start
    double az_loop = 0.0, alt_loop = 0.0;   // turned by the closed loop since the start
    double deadline_s = 0.0;                // steady_seconds() at which to give up
    int count = 0, timeouts = 0;
};
extern Nudge g_nudge;                       // guarded by GLOB_STATUS_LOCK
constexpr double ARCSEC_PER_YAW_STEP = 0.068755; // of the sum of the three wheel step counts (295 nm, radius 0.295 m)
constexpr double ARCSEC_PER_EL_STEP = 0.090;
constexpr double NUDGE_MAX_AZ = 2000.0;
constexpr double NUDGE_MAX_ALT = 600.0;
constexpr double NUDGE_MAX_AZ_RATE = 600.0;
constexpr double NUDGE_MAX_ALT_RATE = 200.0;

// Log filename
extern std::string g_filename;

// Functions needed to be publicly accessible for the robot controller server
int robot_loop();
