/*
The commander-facing part of the robot controller (there is no header file):

1) The watchdog thread, which starts the robot loop (robot_loop in robotThread.cpp),
   checks it is alive and restarts it if not.

2) struct RobotControlServer, whose methods are the commands.

3) JSON serialisers for the structs that commands return.

4) COMMANDER_REGISTER(m), which defines the commands that can be sent to the robot controller.
*/
#include <iostream>
#include <thread>
#include <chrono>
#include <algorithm>
#include <cmath>
#include <string>
#include <pthread.h>
#include <commander/commander.h>
#include <time.h>
#include <vector>
#include <stdexcept>
#include "Globals.h"


namespace co = commander;
using namespace std;

sched_param sch_params;

string g_filename = "state_file.csv";
// Status of 2 angles, 7 offsets and loop status. Initialised to zero.
Status g_status = {0.0, 0.0, 
                   {0, 0, 0, 0, 0, 0, 0}, // delta_motors
                   GssState::ROBOT_IDLE, 0, StState::ST_IDLE}; // loop_status, loop_counter, st_status
std::mutex GLOB_STATUS_LOCK;

std::thread robot_controller_thread;
std::thread watchdog_thread;

// For the watchdog thread
int alive_counter = 1;
int last_alive_counter = 0;

// A convenience local global vor zero velocities;
Velocities g_zero_vel = {
    0.0, // velocity
    0.0, // x
    0.0, // y
    0.0, // z
    0.0, // roll
    0.0, // yaw
    0.0, // pitch
    0.0  // el
};
Velocities g_vel = g_zero_vel;

// Gains and integral terms for yaw and elevation control
double g_ygain = 0.0;
double g_egain = 0.0;
double g_yint = 0.0;
double g_eint = 0.0;

double g_esum = 0.0;
double g_ysum = 0.0;

double g_az = 0.0;
double g_alt = 60.0;
double g_posang = 0.0;
double g_az_off = 0.0;
double g_roll_off = 0.0, g_pitch_off = 0.0; // 2026-12-21: what RC.update_offsets has added to the levelling targets
double g_alt_off = 0.0;

double g_yaw_target = 0.0;
double g_el_target = 0.0;
double g_slew_deadline_s = 0.0; // Local fix 2026-12-08, see Globals.h
bool g_slew_end_idle = false;
int g_el_dir = 1; // Local fix 2026-12-09, see Globals.h
bool g_el_dir_set = false;
const char* g_el_dir_from = "default"; // Local fix 2026-12-16
double g_offset_time_s = 0.0;
Nudge g_nudge; // Local fix 2026-12-16, see Globals.h
double steady_seconds() {
    return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
}

struct Movements {
    double x;
    double y;
    double z;
    double az;
    double el;
};

// This is the watchdog thread that checks if the robot loop is alive (i.e. hasn't hung) and
// restarts it if it has. 
void watchdog() {
	//start up robot thread procedure
	robot_controller_thread = std::thread(robot_loop);
    //sch_params.sched_priority = 90;
    pthread_setschedparam(robot_controller_thread.native_handle(), SCHED_RR, &sch_params);
	cout << "started\n";
	usleep(1000000);
		// inner loop, while not disconnecting, check robot thread active
		// if not active, kill, restart
		// sleep 100ms
	while(GLOBAL_SERVER_STATUS!=GssState::ROBOT_DISCONNECT) {
		if (alive_counter==last_alive_counter) {
			cout << "killing\n";
			pthread_cancel(robot_controller_thread.native_handle());
			robot_controller_thread.join();
			robot_controller_thread = std::thread(robot_loop);
			pthread_setschedparam(robot_controller_thread.native_handle(), SCHED_RR, &sch_params);
		}
		last_alive_counter = alive_counter;
		usleep(100000);

	}
	usleep(100000);

	// send disconnect request
	// wait
	// if not disconnected, kill
	//join
	pthread_cancel(robot_controller_thread.native_handle());
	robot_controller_thread.join();
}

/*
This is the main singleton class, which is a struct because Julien liked this way - 
a simple class where everything is public. 
It contains the main robot loop, which is a thread that is started by the watchdog thread.
*/
struct RobotControlServer {
    RobotControlServer(){
        fmt::print("RobotControlServer\n");
        
    }

    ~RobotControlServer(){
        fmt::print("~RobotControlServer\n");
    }

	/*
	Start the robot loop (via the watchdog thread) in ROBOT_IDLE.
	*/
    int start_robot_loop() {
        GLOBAL_SERVER_STATUS = GssState::ROBOT_IDLE;
        GLOBAL_STATUS_CHANGED = true;
        { std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK); if (std::string(g_link) != "searching for the board") g_fault = ""; } // 2026-12-17
        // If the watchdog (and so the robot loop) is already running, only reset to ROBOT_IDLE.
        // Check the thread itself, not the state: RC.stop or RC.translate can set the state
        // before the loop has ever been started. disconnect() joins the thread, so after a
        // disconnect this starts a new one.
        if (watchdog_thread.joinable()) {
            return 0;
        }
        watchdog_thread = std::thread(watchdog);
        //sch_params.sched_priority = 90;
        pthread_setschedparam(watchdog_thread.native_handle(), SCHED_RR, &sch_params);
        return 0;
    }


    // Local fix 2026-12-16: turn by this much (arcsec; azimuth clockwise from above, altitude up) within
    // duration seconds, on top of the closed loop. The plate solver must be told at the same time that
    // the star belongs on another pixel (PS.set_ref_offset), otherwise the closed loop turns it back.
    // Without it, the closed loop alone needs half a minute for such a step. Returns true if accepted.
    bool nudge(double d_az, double d_alt, double duration) {
        if (!(std::abs(d_az) <= NUDGE_MAX_AZ && std::abs(d_alt) <= NUDGE_MAX_ALT)) {
            throw std::invalid_argument("RC.nudge: more than 2000\" in azimuth or 600\" in altitude");
        }
        if (!(duration >= 0.2 && duration <= 20.0) || std::abs(d_az) > NUDGE_MAX_AZ_RATE*duration
                || std::abs(d_alt) > NUDGE_MAX_ALT_RATE*duration) {
            throw std::invalid_argument("RC.nudge: duration must be 0.2 to 20 s, at most 600\"/s in azimuth and 200\"/s in altitude");
        }
        std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK);
        if (GLOBAL_SERVER_STATUS != GssState::ROBOT_TRACK || g_status.st_status != StState::ST_SLEW_CLOSE) {
            throw std::runtime_error("RC.nudge: only while tracking (ROBOT_TRACK, ST_SLEW_CLOSE)");
        }
        if (g_nudge.active) {
            throw std::runtime_error("RC.nudge: the last one is not finished");
        }
        g_nudge.az = g_nudge.az_left = d_az;
        g_nudge.alt = g_nudge.alt_left = d_alt;
        // The firmware cannot turn slower than about 10\"/s in azimuth and 3\"/s in altitude, so a small
        // turn is done faster than asked, and one too small for that is left to the closed loop.
        g_nudge.az_rate = std::abs(d_az) < 8.0 ? 0.0 : std::max(std::abs(d_az)/duration, 25.0);
        g_nudge.alt_rate = std::abs(d_alt) < 3.0 ? 0.0 : std::max(std::abs(d_alt)/duration, 10.0);
        g_nudge.yaw_steps0 = (double) g_status.delta_motors[0] + g_status.delta_motors[1] + g_status.delta_motors[2];
        g_nudge.el_steps0 = g_status.delta_motors[6];
        g_nudge.az_loop = g_nudge.alt_loop = 0.0;
        g_nudge.deadline_s = steady_seconds() + 2.0*duration + 1.0;
        g_nudge.count++;
        g_nudge.active = true;
        return true;
    }

    int stop_robot_loop() {
        { std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK); g_nudge.active = false; } // Local fix 2026-12-16
        // Set all the velocities to zero
        g_vel = g_zero_vel;
        g_ygain = 0;
        g_egain=0;
        // Local fix 2026-12-09: the integral gains (and sums) were left as they were, so RC.status
        // showed half the gains still set after a stop.
        g_yint = 0;
        g_eint = 0;
        g_ysum = 0.0;
        g_esum = 0.0;
        GLOBAL_SERVER_STATUS = GssState::ROBOT_TRANSLATE;
        GLOBAL_STATUS_CHANGED = true;
        return 0;
    }


    void translate_robot(double vel, double x_val, double y_val, double z_val, double roll_val, double pitch_val, double yaw_val, double el_val) {
        g_vel.velocity = vel;
        g_vel.x = x_val;
        g_vel.y = y_val;
        g_vel.z = z_val;
        g_vel.roll = roll_val;
        g_vel.yaw = yaw_val;
        g_vel.pitch = pitch_val;
        g_vel.el = el_val;
        GLOBAL_STATUS_CHANGED = true;
        GLOBAL_SERVER_STATUS = GssState::ROBOT_TRANSLATE;
    }

    void resonance_robot(double vel, double x_val, double y_val, double z_val, double roll_val, double pitch_val, double yaw_val) {
        g_vel.velocity = vel;
        g_vel.x = x_val;
        g_vel.y = y_val;
        g_vel.z = z_val;
        g_vel.roll = roll_val;
        g_vel.yaw = yaw_val;
        g_vel.pitch = pitch_val;
        GLOBAL_STATUS_CHANGED = true;
        GLOBAL_SERVER_STATUS = GssState::ROBOT_RESONANCE;
    }
    
    void change_file(string file) {
        g_filename = file;
    }

    void receive_ST_angles(double azimuth, double altitude, double pos_angle) {
        handle_ST_angles(azimuth, altitude, pos_angle, false);
    }

    // Local fix 2026-12-08: the body of receive_ST_angles, with force_blind_slew for set_el_90:
    // always slew to the target (no "< 0.5 deg -> closed loop" shortcut, since nothing
    // measures the elevation afterwards) and end in ST_IDLE.
    void handle_ST_angles(double azimuth, double altitude, double pos_angle, bool force_blind_slew) {
    	// Receives the star-tracker angles in arcseconds and stores them in
    	// global variables az, alt and pos
	    g_az = 206265.0*azimuth;
	    g_alt = 206265.0*altitude;
	    g_posang = 206265.0*pos_angle;
        //Edited by Qianhui: normalise tha azimuth and altitude angles to be within -180 degrees to 180 degrees
        double az_offset_deg = g_az / 3600.0 ;
        while (az_offset_deg > 180.0) az_offset_deg -= 360.0;
        while (az_offset_deg < -180.0) az_offset_deg += 360.0;
        g_az = az_offset_deg * 3600.0; // Convert back to arcseconds
        g_offset_time_s = steady_seconds(); // Local fix 2026-12-16, see track()
        // Offsets of exactly 0,0 are never a measurement: the plate solver sends them to say "stop
        // turning" (simulated sky switched off, end of PS.simulate), so drop the integral terms too.
        if (azimuth == 0.0 && altitude == 0.0) {
            g_ysum = 0.0;
            g_esum = 0.0;
        }
        // If the Star Tracker is in waiting state and the robot is tracking, set the robot velocity, set the 
        // target step counts, and set the Star Tracker state to MOVING.
        if ((g_status.st_status == StState::ST_READY_TO_SLEW) && (GLOBAL_SERVER_STATUS == GssState::ROBOT_TRACK)) {    
            // If we are less than 1800 arcsec away in both axes (0.5 degrees), we move to traking mode right away.
            if ((std::abs(g_az) < 1800) && (std::abs(g_alt) < 1800) && !force_blind_slew)
            {
                std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK);
                g_status.st_status = StState::ST_SLEW_CLOSE;
                g_ysum = 0.0; // Local fix 2026-12-08: start the integral terms afresh, as after a blind slew
                g_esum = 0.0;
                g_slew_end_idle = false;
                std::cout << "RobotControllerServer: Star Tracker angles are less than 0.5deg, moving to tracking mode.\n";
                return;
            }
            // If we are more than 1800 arcsec away in either axis, slew at 1 degree/s.
            // We need to know arcseconds per step for yaw.
            double arcsec_per_yaw_step = 295E-9/ROBOT_RADIUS/ARCSEC_TO_RAD/3;
            int current_yaw_steps = g_status.delta_motors[0] + g_status.delta_motors[1] + g_status.delta_motors[2];
            // Checked 2026-12-08 on Sinistra (seen from above) and on Navis (its coarse-metrology camera):
            // RC.translate yaw < 0 turns the robot clockwise seen from above (azimuth increases) and
            // raises the yaw step sum. The plate solver's g_az is target azimuth minus current azimuth
            // (azimuth north through east), so g_az > 0 needs a clockwise turn: yaw = -3600, as below.
            // (An earlier change the same morning had reversed this; it was wrong and is undone.)
            // For the same reason the closed loop in track() (g_ygain*g_az) needs a NEGATIVE yaw gain.
            g_yaw_target = current_yaw_steps + g_az / arcsec_per_yaw_step;
            if (g_az > 1800)
                g_vel.yaw = -3600;
            else if (g_az < -1800)
                g_vel.yaw = 3600; 
            else
                g_vel.yaw = 0.0;
            
            // We need to know arcseconds per step for elevation.
            double arcsec_per_el_step = 0.090;
            // Local fix 2026-12-09: g_el_dir (+1 or -1, RC.set_el_dir) says whether a rising step
            // count raises or lowers the altitude. With the default +1 this is the same as before.
            g_el_target = g_status.delta_motors[6] + g_el_dir * g_alt / arcsec_per_el_step;
            // Local fix 2026-12-08: the elevation velocity used to be -3600 for g_alt > 1800 and
            // +3600 for g_alt < -1800. 3600"/s is above the goniometer's full scale (3094"/s),
            // so the 16-bit velocity wrapped around and the motor actually ran at ~2605"/s in
            // the OPPOSITE direction to the sign written here; the end-of-slew test in track()
            // was written for that. A positive elevation velocity makes the elevation step
            // count go UP (firmware: step +1 when the raw velocity is > 0), and the target
            // above is current + g_alt/0.090, so the velocity must have the sign of g_alt.
            // This keeps the direction and (almost) the speed the robot really moved with
            // before (raw 27515 -> 2600"/s gives raw 27387), but no longer relies on the wrap.
            const double blind_slew_el_rate = 2600.0; // arcsec/s, must stay below 3094
            const double el_threshold = force_blind_slew ? 0.0 : 1800.0; // Local fix 2026-12-08
            if (g_alt > el_threshold)
                g_vel.el = g_el_dir * blind_slew_el_rate;
            else if (g_alt < -el_threshold)
                g_vel.el = -g_el_dir * blind_slew_el_rate;
            else
                g_vel.el = 0.0;

            // Local fix 2026-12-08: a slew that has not reached its target after twice the time
            // it should take, plus 10 s, is stopped in track() (e.g. step counts frozen because
            // the Teensy link failed - nothing else would end it).
            double expected_s = std::max(std::abs(g_vel.yaw) > 0 ? std::abs(g_az)/3600.0 : 0.0,
                                         std::abs(g_vel.el) > 0 ? std::abs(g_alt)/blind_slew_el_rate : 0.0);
            g_slew_deadline_s = steady_seconds() + 2.0*expected_s + 10.0;
            g_slew_end_idle = force_blind_slew;

            // Lock the mutex to ensure thread safety
            std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK);
            g_status.st_status = StState::ST_SLEW_BLIND;
            std::cout << "Yaw: current steps = " << current_yaw_steps
                    << ", target steps = " << g_yaw_target << std::endl;
            std::cout << "Elevation: current steps = " << g_status.delta_motors[6]
                    << ", target steps = " << g_el_target << std::endl;
            std::cout << "Current star tracker status is:" << to_string(g_status.st_status) << std::endl;
        }
    }

    void set_gains(double y, double e, double yi, double ei) {
    	// Set the gains for tracking altitude (callled "e" or elevation)
    	// and azimuth (called "y" or yaw) 
        // Also set the sums to zero.
	    g_ygain = y;
	    g_egain = e;
		g_yint = yi;
		g_eint = ei;
        g_esum = 0.0;
        g_ysum = 0.0;
    }
    
    void track_robot(double vel, double x_val, double y_val, double z_val, double roll_val, double pitch_val, double yaw_val, double el_val) {
        { std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK); if (std::string(g_link) != "searching for the board") g_fault = ""; } // 2026-12-17
        g_vel.velocity = vel;
        g_vel.x = x_val;
        g_vel.y = y_val;
        g_vel.z = z_val;
        g_vel.roll = roll_val;
        g_vel.yaw = yaw_val;
        g_vel.pitch = pitch_val;
        g_vel.el = el_val;
        GLOBAL_STATUS_CHANGED = true;
        GLOBAL_SERVER_STATUS = GssState::ROBOT_TRACK;
    }

	// Set everything to zero and stop threads.
    void disconnect() {
        g_vel = g_zero_vel;
        g_ygain = 0;
	    g_egain = 0;
        g_yint = 0; // Local fix 2026-12-09, as in stop_robot_loop
        g_eint = 0;
        g_ysum = 0.0;
        g_esum = 0.0;
        GLOBAL_SERVER_STATUS = GssState::ROBOT_DISCONNECT;
        GLOBAL_STATUS_CHANGED = true;
        // Guard: join() on a thread that was never started throws std::system_error.
        if (watchdog_thread.joinable()) {
            watchdog_thread.join();
        }
        return;
    }

	void offset_targets(double azimuth, double altitude, double rollval, double pitchval) {
		g_az_off += azimuth;
		g_alt_off += altitude;
		g_config.roll_target += rollval;
		g_config.pitch_target += pitchval;
		g_roll_off += rollval;
		g_pitch_off += pitchval;
		return;
	}

    //Added by Qianhui: receive the misalignment error from the coarse metrology and move correctly
    // z_offset is the offset in vertical direction, y_offset is the offset in horizontal direction
    int receive_AlignmentError(double z_offset, double y_offset) {
        double y_vel = 0;
        double z_vel = 0;

        // make robot move to reduce the offset
        if (y_offset < 1e-6 && y_offset > -1e-6) {
            y_vel = 0; // Y axis is aligned, no movement needed
        }
        else{
            y_vel = y_offset/10.0; // Divide by 10 to reduce the speed
            if (y_vel > 3.0) y_vel = 3.0;
            if (y_vel < -3.0) y_vel = -3.0;//cap the velocity to 10mm/s
        }

        // If the z_offset is zero, no movement is needed, otherwise move in the z direction
        if (z_offset < 1e-6 && z_offset > -1e-6) {
            z_vel = 0; // Z axis is aligned, no movement needed
        }
        else{
            z_vel = z_offset/10.0; // Divide by 10 to reduce the speed
            if (z_vel > 3.0) z_vel = 3.0;
            if (z_vel < -3.0) z_vel = -3.0; //cap the velocity to 10cm/s
        }


        // Local fix 2026-12-09 (afternoon): pupil alignment while the robot tracks a star.
        // translate_robot() switches the robot to ROBOT_TRANSLATE and zeroes the yaw and elevation
        // rates, which ended star tracking (levelling, blind slew, closed loop) at the first
        // alignment step, although the plan of operations has the two running together. track()
        // already applies the sideways/vertical velocities in g_vel, so in ROBOT_TRACK only those
        // two are changed now. The x velocity is kept as it was (g_vel.velocity only scales x, y
        // and z); yaw, elevation, roll and pitch, and the tracking state, are not touched.
        {
            std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK);
            if (GLOBAL_SERVER_STATUS == GssState::ROBOT_TRACK) {
                g_vel.x = g_vel.velocity * g_vel.x;
                g_vel.velocity = 1;
                g_vel.y = y_vel;
                g_vel.z = z_vel;
                std::cout << ", tracking: alignment velocity (y): " << y_vel << ", (z): " << z_vel << '\n';
                return 0;
            }
        }
        translate_robot(1, 0, y_vel, z_vel, 0.0, 0.0, 0.0, 0.0);
        std::cout << ", moving robot to reduce alignment error: "
                    << "vel(y): " << y_vel << ", vel(z): " << z_vel;
        return 0;
    }

    void set_st_state(int state) {
        // Set the RC ST (Star Tracker) state, which controls the robot's behaviour
        // in ROBOT_TRACK. Numbers are as in RobotStates.h; anything else is refused
        // (commander returns the exception message as an error).
        if (!is_valid_st_state(state)) {
            throw std::invalid_argument("RC.set_st: invalid ST state " + std::to_string(state));
        }
        std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK);
        g_status.st_status = static_cast<StState>(state);
    }

	Status status(){
        // Lock the global status mutex to ensure thread safety
        std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK);
        // Update the global status with the current loop status and counter
        // Other parts of the status are already changed as they are updated in the robot loop.
        g_status.loop_counter = loop_counter;
        g_status.loop_status = GLOBAL_SERVER_STATUS;
        g_status.link = g_link;
        g_status.fault = g_fault;
        // Unlock is automatic when going out of scope
        return g_status;
	}

    void move_single_actuator(int actuator_index, double velocity) {
        MoveSingleActuator(actuator_index, velocity);
    }
    void move_single_motor(int motor_index, double velocity) {
        MoveSingleMotor(motor_index, velocity);
    }

    int origin_delta_motors[7] = {0, 0, 0, 0, 0, 0, 0};
    void set_origin() {
        for (int i = 0; i < 7; ++i) {
            origin_delta_motors[i] = g_status.delta_motors[i];
        }
        std::cout << "Origin set to current step counts." << std::endl;
    }

    Movements get_movement() {
    // Calculate the culmulated movement of the robot in x, y, z, azimuth and elevation
        Movements m;

        // Use difference from origin
        // calulate the total azimuth in degrees
        double arcsec_per_yaw_step = 295E-9/ROBOT_RADIUS/ARCSEC_TO_RAD/3;
        m.az = (g_status.delta_motors[0] - origin_delta_motors[0] +
                g_status.delta_motors[1] - origin_delta_motors[1] +
                g_status.delta_motors[2] - origin_delta_motors[2]) * arcsec_per_yaw_step/3600.0;
        
        // Calculate the total elevation in degrees
        double arcsec_per_el_step = 0.090;
        m.el = g_status.delta_motors[6] * arcsec_per_el_step/3600.0;

        // Calculate the total movement in x, y, z in mm
        double mm_per_step = 295E-9* 1000; //millieter/step
        m.x = -mm_per_step *COS30 * (2.0/3)* (g_status.delta_motors[1] - origin_delta_motors[1]) +
            mm_per_step * COS30 * (2.0/3) * (g_status.delta_motors[2] - origin_delta_motors[2]);

        m.y = -mm_per_step * (2.0/3) * (g_status.delta_motors[0] - origin_delta_motors[0]) + 
            mm_per_step * (1.0/3) * (g_status.delta_motors[1] - origin_delta_motors[1]) + 
            mm_per_step * (1.0/3) * (g_status.delta_motors[2] - origin_delta_motors[2]);

        double mm_per_step_z = 39E-6; // millimeter/step for z
        m.z = (g_status.delta_motors[3]+
            g_status.delta_motors[4] +
            g_status.delta_motors[5]) * mm_per_step_z /3;

        return m;
}

    void set_el_90() {
        // Reset the elevation to vertical by calling receive_ST_angles.
        double arcsec_per_el_step = 0.090;
        double el_angle = g_status.delta_motors[6] * arcsec_per_el_step * ARCSEC_TO_RAD;
        GLOBAL_SERVER_STATUS = GssState::ROBOT_TRACK;
        GLOBAL_STATUS_CHANGED = true;
        g_status.st_status = StState::ST_READY_TO_SLEW;
        // Local fix 2026-12-08: always a blind slew that ends in ST_IDLE. Before, a small angle
        // went straight to closed loop with this one elevation error held for ever (nothing
        // updates it), and after a large one the closed loop re-applied the whole original
        // error: with a non-zero elevation gain the goniometer ran on to its end stop.
        // Local fix 2026-12-09: this move is in step counts (back to step 0), not in altitude,
        // so undo the g_el_dir that handle_ST_angles applies (g_el_dir * g_el_dir = 1).
        handle_ST_angles(0.0, -el_angle * g_el_dir, 0.0, true);
        std::cout << "Setting elevation to 90 degrees" << std::endl;
}

    // Local fix 2026-12-09: +1 if a rising goniometer step count raises the altitude seen by the
    // star tracker, -1 if it lowers it (see Globals.h). Refused during a blind slew, whose
    // target and velocity were computed with the old value.
    int set_el_dir(int dir) {
        if (dir != 1 && dir != -1) {
            throw std::invalid_argument("RC.set_el_dir: use 1 or -1, not " + std::to_string(dir));
        }
        std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK);
        if (g_status.st_status == StState::ST_SLEW_BLIND) {
            throw std::runtime_error("RC.set_el_dir: not during a blind slew");
        }
        g_el_dir = dir;
        g_el_dir_set = true;
        g_el_dir_from = "command";
        g_esum = 0.0; // the elevation integral was built up with the old direction
        std::cout << "Elevation direction set to " << g_el_dir << std::endl;
        return g_el_dir;
    }

};

// TODO: As this is hard to read, we should move the following to a separate file, and include it here.
namespace nlohmann {
	template <>
	struct adl_serializer<Status> {
        static void to_json(json& j, const Status& L) {
            j = json{{"roll", L.roll},
			{"pitch", L.pitch},
            // 2026-12-21: what the levelling works towards (config, plus RC.update_offsets since the start), so that
            // star_to_fibre.py can set the tilt it has now as the target when the legs cannot level it any further,
            // and set it back to the configured one before it levels again
            {"roll_target", g_config.roll_target}, {"pitch_target", g_config.pitch_target},
            {"roll_offset", g_roll_off}, {"pitch_offset", g_pitch_off}, // the targets less these: the config file's
            {"delta_motors", L.delta_motors},
            {"loop_status", static_cast<int>(L.loop_status)}, // RC GSS number
            {"gss_state", to_string(L.loop_status)},          // RC GSS name
            {"loop_counter", L.loop_counter},
            {"st_status", static_cast<int>(L.st_status)},     // RC ST number
            {"st_state", to_string(L.st_status)},             // RC ST name
            {"gonio_limits", L.gonio_limits},                 // Local fix 2026-12-08
            {"link", L.link}, {"fault", L.fault},             // 2026-12-17: the motor board; why the robot stopped by itself
            // Local fix 2026-12-09: what the tracking loop is working with, so that an operator
            // or a script can see it (the gains could not be read back before).
            {"el_dir", g_el_dir},                             // RC.set_el_dir
            {"el_dir_set", g_el_dir_set},                     // false = still the default, not measured
            {"el_dir_from", g_el_dir_from},                   // Local fix 2026-12-16: default, config or command
            // Local fix 2026-12-16: seconds since the last star tracker offsets (-1: none yet), and the
            // rates (arcsec/s, commanded yaw and altitude) the integral terms have learned.
            {"offset_age_s", g_offset_time_s > 0.0 ? steady_seconds() - g_offset_time_s : -1.0},
            {"int_rates", json::array({g_yint*g_ysum, g_eint*g_esum})},
            // Local fix 2026-12-16: RC.nudge. left: arcsec (az, alt) still to turn; count and timeouts since the start.
            {"nudge", {{"active", g_nudge.active}, {"left", json::array({g_nudge.az_left, g_nudge.alt_left})},
                       {"count", g_nudge.count}, {"timeouts", g_nudge.timeouts}}},
            {"gains", json::array({g_ygain, g_egain, g_yint, g_eint})}, // RC.set_gains: yaw, el, yaw int., el int.
            {"st_offsets", json::array({g_az, g_alt})}        // last star tracker offsets, arcsec (az, alt)
            };
        }

        static void from_json(const json& j, Status& L) {
			j.at("roll").get_to(L.roll);
			j.at("pitch").get_to(L.pitch);
            j.at("delta_motors").get_to(L.delta_motors);
            L.loop_status = static_cast<GssState>(j.at("loop_status").get<int>());
            j.at("loop_counter").get_to(L.loop_counter);
            L.st_status = static_cast<StState>(j.at("st_status").get<int>());
            if (j.contains("gonio_limits")) j.at("gonio_limits").get_to(L.gonio_limits);
        }
    };

    template <>
    struct adl_serializer<Movements> {
        static void to_json(json& j, const Movements& m) {
            j = json{{"x", m.x}, {"y", m.y}, {"z", m.z}, {"az", m.az}, {"el", m.el}};
        }

        static void from_json(const json& j, Movements& m) {
            j.at("x").get_to(m.x);
            j.at("y").get_to(m.y);
            j.at("z").get_to(m.z);
            j.at("az").get_to(m.az);
            j.at("el").get_to(m.el);
        }
};

}



COMMANDER_REGISTER(m)
{ 
    // You can register a function or any other callable object as
    // long as the signature is deductible from the type.
    m.instance<RobotControlServer>("RC")
        .def("stop", &RobotControlServer::stop_robot_loop, "A function that stops all motors and stops the robot loop")
        .def("start", &RobotControlServer::start_robot_loop, "A function that starts the robot control loop (in idle)")
        .def("translate", &RobotControlServer::translate_robot, "A function that translates the robot")
        .def("resonance", &RobotControlServer::resonance_robot, "A function that tests robot resonances")
        .def("file", &RobotControlServer::change_file, "Change the name of the log file (unused).")
        .def("receive_ST_angles", &RobotControlServer::receive_ST_angles, "Store the current angle offsets from the Star Tracker.")
        .def("track", &RobotControlServer::track_robot, "Level the robot, and track the star, depending on star tracker state.")
        .def("set_gains", &RobotControlServer::set_gains, "Set the gains for tracking alt/az, i.e. el/yaw")
		.def("receive_AlignmentError", &RobotControlServer::receive_AlignmentError, "Receive the Alignment offset [vertical, hortizontal].")
        .def("update_offsets", &RobotControlServer::offset_targets, "Offset the azimuth and altitude, roll, pitch.")
        .def("disconnect", &RobotControlServer::disconnect, "Disconnect from the robot controller and stop all threads.")
		.def("status", &RobotControlServer::status, "Get the status of all axes including roll and pitch.")
        .def("set_st", &RobotControlServer::set_st_state, "Set the Star Tracker state.")
        .def("move_actuator", &RobotControlServer::move_single_actuator, "Move a single actuator [index 0/1/2, velocity m/s].")
        .def("move_motor", &RobotControlServer::move_single_motor, "Move a single motor [index 0/1/2, velocity m/s].")
        .def("set_origin", &RobotControlServer::set_origin, "Set the current step counts as origin for the robot movement.")
        .def("get_movement", &RobotControlServer::get_movement, "Get the culmulated movement of the robot in x, y, z (mm), azimuth and elevation (deg).")
        .def("set_el_90", &RobotControlServer::set_el_90, "Align the elevation to vertical by moving the goniometer to zero step count.")
        .def("nudge", &RobotControlServer::nudge, "While tracking: turn by [azimuth arcsec, altitude arcsec, within seconds] on top of the closed loop.")
        .def("set_el_dir", &RobotControlServer::set_el_dir, "Elevation direction: 1 if a rising goniometer step count raises the altitude, -1 if it lowers it.");
}
