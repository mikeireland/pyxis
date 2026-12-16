/*
The robot controller runs a main thread via the "robot_loop" function, which exists here together
with required utility function. 

TODO: Find if everything here is actually needed, and if not, remove it. The code has been copied from the original robot controller, and some of it is not used.
*/
#include "TeensyLink.h"
#include "Globals.h"
#include <chrono>
#include <iostream>
#include <cmath>
#include <fstream>
#include <algorithm>
#include <fstream>
#include <string>

using std::chrono::steady_clock;
using std::chrono::duration_cast;
using std::chrono::microseconds;

GssState GLOBAL_SERVER_STATUS = GssState::ROBOT_IDLE;
int loop_counter = 0;
bool GLOBAL_STATUS_CHANGED = false;

// A pointer to the teensy port, which is used to communicate with the Teensy
Comms::TeensyLink *teensy_port=nullptr;

// 2026-12-17, see Globals.h
const char* g_link = "not started";
std::string g_fault = "";
static double g_driving_since_s = 0.0;  // steady_seconds() when the loop last began to talk to the board

// The board's readings in the last pass make sense: at least two accelerometers measure about 1 g and the
// robot stands within 15 degrees of upright.
static bool ReadingsPlausible();

// Stop turning and levelling by itself, and say why.
static void AbortTracking(const std::string& why) {
	std::cout << "ERROR: " << why << ". Tracking stopped, velocities zero." << std::endl;
	std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK);
	g_fault = why;
	g_vel = g_zero_vel;
	g_ygain = g_egain = g_yint = g_eint = 0.0;
	g_ysum = g_esum = 0.0;
	g_nudge.active = false;
	g_slew_end_idle = false;
	g_status.st_status = StState::ST_IDLE;
	GLOBAL_SERVER_STATUS = GssState::ROBOT_TRANSLATE; // goes on sending zero velocities
}

// Timing. Is all of this needed?
auto time_point_start = steady_clock::now();
auto time_point_current = steady_clock::now();
auto last_stabiliser_timepoint = duration_cast<microseconds>(time_point_current-time_point_start).count();
auto global_timepoint = duration_cast<microseconds>(time_point_current-time_point_start).count();
auto last_resonance_timepoint = duration_cast<microseconds>(time_point_current-time_point_start).count();

struct Leveller {
	Doubles acc0_latest_measurements_;
	Doubles acc1_latest_measurements_;
	Doubles acc2_latest_measurements_;
};

Leveller leveller;
double pitch_estimate_arr_[10] = {0.0};
double roll_estimate_arr_[10] = {0.0};
double pitch_estimate_filtered_ = 0.0;
double roll_estimate_filtered_ = 0.0;

bool resonance_enable_flag = true; 

void PassAccelBytesToLeveller() {
	// Levelling uses accelerometers 0-2. z is negated so that gravity is measured downwards.
	Doubles* latest[3] = {&leveller.acc0_latest_measurements_,
						  &leveller.acc1_latest_measurements_,
						  &leveller.acc2_latest_measurements_};
	for (int k = 0; k < 3; ++k) {
		const Comms::AccelBytes& a = teensy_port->accelerometer_in_[k];
		latest[k]->x = AccelerationBytesToPhysicalDouble(a.x[0], a.x[1]);
		latest[k]->y = AccelerationBytesToPhysicalDouble(a.y[0], a.y[1]);
		latest[k]->z = -AccelerationBytesToPhysicalDouble(a.z[0], a.z[1]);
	}
}

static bool ReadingsPlausible() {
	int upright = 0;
	for (const Doubles* a : {&leveller.acc0_latest_measurements_, &leveller.acc1_latest_measurements_,
							 &leveller.acc2_latest_measurements_}) {
		const double g = sqrt(a->x*a->x + a->y*a->y + a->z*a->z); // m/s^2
		if (g > 6.0 && g < 14.0) upright++;
	}
	return upright >= 2 && std::abs(pitch_estimate_filtered_) < 15.0 && std::abs(roll_estimate_filtered_) < 15.0;
}

void UpdateStepCounts(){
	// Convert the step counts from the Teensy to integers (BytesToInt from Decode.cpp)
	// and store them in g_status.
	std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK);
	for (int k = 0; k < Comms::kNumStepCounters; ++k) {
		const unsigned char* b = teensy_port->step_count_in_[k];
		g_status.delta_motors[k] = BytesToInt(b[0], b[1], b[2], b[3]);
	}
	// Local fix 2026-12-08 (evening): goniometer limit inputs (firmware >= 3 only).
	if (teensy_port->device_firmware_v_ < 3) {
		g_status.gonio_limits = -1;
	} else if (teensy_port->gonio_limit_in_[0] & 0x80) {
		g_status.gonio_limits = teensy_port->gonio_limit_in_[0] & 0x03;
	} else {
		g_status.gonio_limits = -2;
	}
}

// Check the three accelerometer readings and drop out anyone that is too different from the others
// Return the mean value of the remaining accelerometers
double robust_mean(double a, double b, double c, double acc_offset0, double acc_offset1, double acc_offset2) {
	a -= acc_offset0;
	b -= acc_offset1;
	c -= acc_offset2;
	double vals_[3] = {a, b, c};
	// sort a, b, c from smallest to largest
	std::sort(vals_, vals_ + 3);
	
	double threshold = 0.10; //0.1 rad/s in x & y axis, 0.1g in z axis
	// Check if there is any outlier
    if ((vals_[1] - vals_[0]) > std::max(threshold, (vals_[2] - vals_[1]) * 3)) {
        // vals_[0] is an outlier
        return (vals_[1] + vals_[2]) / 2.0;
    }
    else if ((vals_[2] - vals_[1]) > std::max(threshold, (vals_[1] - vals_[0]) * 3)) {
        // vals_[2] is an outlier
        return (vals_[0] + vals_[1]) / 2.0;
    }
    // No outliers or all three are very different
    else {
        return (vals_[0] + vals_[1] + vals_[2]) / 3.0;
    }
}

// Update the target for the levelling control loop.
void UpdateTarget() {
	Doubles acc_estimate_;
	// Combine the accelerations. Ideally the accelerometers should also be calibrated
	// against each other with the zero positions stored in the toml file.
	// !!! Qianhui !!!
	acc_estimate_.x = robust_mean(-1*leveller.acc0_latest_measurements_.x,
								   1*leveller.acc1_latest_measurements_.y,
								   leveller.acc2_latest_measurements_.x, g_config.x_acc_offset[0], g_config.x_acc_offset[1], g_config.x_acc_offset[2]);

	acc_estimate_.y = robust_mean(-1*leveller.acc0_latest_measurements_.y,
								   -1*leveller.acc1_latest_measurements_.x,
								   leveller.acc2_latest_measurements_.y, g_config.y_acc_offset[0], g_config.y_acc_offset[1], g_config.y_acc_offset[2]);

	//We flip the sign on the z component so that gravity is measured downwards
	acc_estimate_.z = robust_mean(leveller.acc0_latest_measurements_.z,
								  leveller.acc1_latest_measurements_.z,
								  leveller.acc2_latest_measurements_.z, g_config.z_acc_offset[0], g_config.z_acc_offset[1], g_config.z_acc_offset[2]);

	// Here we average the last 10 measurements.
	for(int i = 1; i <= 9; i++) {
        pitch_estimate_arr_[i-1] = pitch_estimate_arr_[i];
        roll_estimate_arr_[i-1] = roll_estimate_arr_[i];
    }

    pitch_estimate_arr_[9] =   atan(acc_estimate_.x/sqrt(acc_estimate_.z*acc_estimate_.z+
                                                  acc_estimate_.y*acc_estimate_.y))*180.0/PI;
    roll_estimate_arr_[9] = atan(acc_estimate_.y/acc_estimate_.z)*180/PI;

    pitch_estimate_filtered_ = 0.0;
    roll_estimate_filtered_ = 0.0;

    for(int i = 0; i <= 9; i++) {
        pitch_estimate_filtered_ += pitch_estimate_arr_[i]/10.0;
        roll_estimate_filtered_ += roll_estimate_arr_[i]/10.0;
    }
}

//Pull the three levelling accelerations from the device (21 Bytes of return data).
//Accelerometers 3-5 exist in the protocol but are not read.
void RequestAccelerations() {
	for (int k = 0; k < 3; ++k) {
		teensy_port->Request(Comms::kAccWr[k]);
	}
}

//Pull all of the step counts from the device (35 Bytes of return data)
void RequestStepCounts() {
	for (int k = 0; k < Comms::kNumStepCounters; ++k) {
		teensy_port->Request(Comms::kStepWr[k]);
	}
	// Local fix 2026-12-08 (evening): older firmware would answer UnrecVal, so only ask
	// firmware that knows the command.
	if (teensy_port->device_firmware_v_ >= 3) {
		teensy_port->Request(GLimWr);
	}
}

void UpdateBFFVelocityAngle(double x, double y, double z, double r, double p, double s, double e) {
	// Set the motor velocities, based on x,y,z, roll, pitch, yaw.
	// Units are SI (m/s and rad/s)
    Doubles motor_velocity_target_;
    Doubles actuator_velocity_target_;
    motor_velocity_target_.x = -y - s * ROBOT_RADIUS;                     	//Motor 0
    motor_velocity_target_.y = ( -x * sin(PI / 3) + y * cos(PI / 3)) - s *  ROBOT_RADIUS;   //Motor 1
    motor_velocity_target_.z = (x * sin(PI / 3) + y * cos(PI / 3)) - s * ROBOT_RADIUS;   //Motor 2
 	actuator_velocity_target_.x = z + ACT_RADIUS*(  COS30*r - SIN30*p); //Actuator 0
    actuator_velocity_target_.y = z + ACT_RADIUS*p;                     //Actuator 1
    actuator_velocity_target_.z = z + ACT_RADIUS*(- COS30*r - SIN30*p);
	// The function below converts m/s to 15mm/s (the max speed) divided by 2^15 (the largest signed 2 byte int).
	// Actuator velocities are negated.
	const double motor[Comms::kNumMotors] = {motor_velocity_target_.x, motor_velocity_target_.y, motor_velocity_target_.z};
	const double actuator[Comms::kNumActuators] = {actuator_velocity_target_.x, actuator_velocity_target_.y, actuator_velocity_target_.z};
	for (int k = 0; k < Comms::kNumMotors; ++k) {
		PhysicalDoubleToVelocityBytes(motor[k],
									  &teensy_port->motor_velocity_out_[k][0],
									  &teensy_port->motor_velocity_out_[k][1]);
	}
	for (int k = 0; k < Comms::kNumActuators; ++k) {
		PhysicalDoubleToVelocityBytes(-actuator[k],
									  &teensy_port->actuator_velocity_out_[k][0],
									  &teensy_port->actuator_velocity_out_[k][1]);
	}
	PhysicalDoubleToVelocityBytes(e,
								  &teensy_port->goniometer_velocity_out_[0],
								  &teensy_port->goniometer_velocity_out_[1]);
	// Same request order as before: motors, actuators, goniometer.
	for (int k = 0; k < Comms::kNumMotors; ++k) {
		teensy_port->Request(Comms::kSetRawMotor[k]);
	}
	for (int k = 0; k < Comms::kNumActuators; ++k) {
		teensy_port->Request(Comms::kSetRawActuator[k]);
	}
	teensy_port->Request(SetRaw6);
}


// Move a single actuator (index 0, 1, or 2) at the given velocity (in m/s).
// The other two actuators are set to zero.
void MoveSingleActuator(int actuator_index, double velocity) {
    if (teensy_port == nullptr) { // Local fix 2026-12-08: before RC.start this crashed the server
        std::cerr << "MoveSingleActuator: robot loop not started (RC.start), no Teensy link." << std::endl;
        return;
    }
    if (actuator_index < 0 || actuator_index >= Comms::kNumActuators) {
        std::cerr << "Invalid actuator index: " << actuator_index << std::endl;
        return;
    }
    for (int k = 0; k < Comms::kNumActuators; ++k) {
        PhysicalDoubleToVelocityBytes(k == actuator_index ? velocity : 0.0,
                &teensy_port->actuator_velocity_out_[k][0],
                &teensy_port->actuator_velocity_out_[k][1]);
        teensy_port->Request(Comms::kSetRawActuator[k]);
    }
    teensy_port->SendAllRequests();
}

// Move a single motor (index 0, 1, or 2) at the given velocity (in m/s).
// The other two motors are set to zero.
void MoveSingleMotor(int motor_index, double velocity) {
    if (teensy_port == nullptr) { // Local fix 2026-12-08: before RC.start this crashed the server
        std::cerr << "MoveSingleMotor: robot loop not started (RC.start), no Teensy link." << std::endl;
        return;
    }
    if (motor_index < 0 || motor_index >= Comms::kNumMotors) {
        std::cerr << "Invalid actuator index: " << motor_index << std::endl;
        return;
    }
    for (int k = 0; k < Comms::kNumMotors; ++k) {
        PhysicalDoubleToVelocityBytes(k == motor_index ? velocity : 0.0,
                &teensy_port->motor_velocity_out_[k][0],
                &teensy_port->motor_velocity_out_[k][1]);
        teensy_port->Request(Comms::kSetRawMotor[k]);
    }
    teensy_port->SendAllRequests();
}

bool stabiliser_file_open_flag_ = false;
void LogSteps(int t_step, std::string filename, double f) {
	std::ofstream output; 
	output.open(filename ,std::ios::out);
	
	if(!stabiliser_file_open_flag_){
		//Create a new file and write the state to it
		output << "time" << ',' << "freq" << ',' 
			//<< "M0_steps" << ',' << "M1_steps" << ',' << "M2_steps" << ',' 
			//<< "LA0_steps" << ',' << "LA1_steps" << ',' << "LA2_steps" << ',' 
			<< "accelerometer0_x" << ',' << "accelerometer0_y" << ',' << "accelerometer0_z" << ','
			   << "accelerometer1_x" << ',' << "accelerometer1_y" << ',' << "accelerometer1_z" << ','
			   << "accelerometer2_x" << ',' << "accelerometer2_y" << ',' << "accelerometer2_z" 
			   << '\n';
		//Set the flag to say that the leveller state file is already open for this run
		stabiliser_file_open_flag_ = true;
	}
	output << t_step << ',' << f << ',' << g_status.delta_motors[0] << ',' << g_status.delta_motors[1] << ','  << g_status.delta_motors[2] << ',' 
			   << g_status.delta_motors[3] << ',' << g_status.delta_motors[4] << ',' << g_status.delta_motors[5] << ',' 
			   << leveller.acc0_latest_measurements_.x << ',' << leveller.acc0_latest_measurements_.y << ',' << leveller.acc0_latest_measurements_.z << ','
			   << leveller.acc1_latest_measurements_.x << ',' << leveller.acc1_latest_measurements_.y << ',' << leveller.acc1_latest_measurements_.z << ','
		 	   << leveller.acc2_latest_measurements_.x << ',' << leveller.acc2_latest_measurements_.y << ',' << leveller.acc2_latest_measurements_.z 
			   <<'\n';
	output.close();
}

// Manual translation of robot, for coarse positioning.
void translate() {
	Doubles velocity_target;
	Doubles angle_target;
	teensy_port->ReadMessage();
	PassAccelBytesToLeveller(); 
	UpdateTarget(); 	
	UpdateStepCounts();
	
	// These should convert velocities from mm/s and arcsec/sec to m/s and rad/s.
	double elevation_target = ARCSEC_TO_RAD*g_vel.el;
	velocity_target.x = 0.001*g_vel.velocity*g_vel.x;
	velocity_target.y = 0.001*g_vel.velocity*g_vel.y;
	velocity_target.z = 0.001*g_vel.velocity*g_vel.z;
	angle_target.x = ARCSEC_TO_RAD*g_vel.roll; 
	angle_target.y = ARCSEC_TO_RAD*g_vel.pitch; 
	angle_target.z = ARCSEC_TO_RAD*g_vel.yaw;
	
	RequestAccelerations();
	RequestStepCounts();

	//As a stress on the messaging, we update the velocity to the same value each time (this is a more realistic version of the system)
	UpdateBFFVelocityAngle(velocity_target.x, velocity_target.y, velocity_target.z, angle_target.x, angle_target.y, angle_target.z, elevation_target);
	
	teensy_port->SendAllRequests();
	last_stabiliser_timepoint = global_timepoint;

	// Update the status. 
	std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK);
	g_status.roll = 3600*roll_estimate_filtered_;
	g_status.pitch = 3600*pitch_estimate_filtered_;
}

// Local fix 2026-12-16: limit val to +-limit.
double limited(double val, double limit) {
    return std::max(-limit, std::min(limit, val));
}

double saturation(double val) {
    if (val > 5000.0) {
        return 5000.0;
    }
    if (val < -5000.0) {
        return -5000.0;
    }
    return val;
}

// Local fix 2026-12-16: extra yaw and altitude rates (arcsec/s, as in track(): yaw anticlockwise, altitude
// up) for RC.nudge. yaw_closed and alt_closed are the closed loop's own rates: what they turn does not
// count. How far the robot has turned is read from the step counts, so it does not matter that the
// firmware rounds slow speeds down.
void nudge_rates(double dt, double yaw_closed, double alt_closed, double& yaw, double& alt) {
	yaw = alt = 0.0;
	std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK);
	if (!g_nudge.active) return;
	if (g_status.st_status != StState::ST_SLEW_CLOSE) {
		g_nudge.active = false;
		return;
	}
	if (steady_seconds() > g_nudge.deadline_s) {
		g_nudge.active = false;
		g_nudge.timeouts++;
		std::cout << "WARNING: RC.nudge not finished in time, left: " << g_nudge.az_left << "\" azimuth, "
			<< g_nudge.alt_left << "\" altitude" << std::endl;
		return;
	}
	g_nudge.az_loop += -dt*yaw_closed;
	g_nudge.alt_loop += dt*alt_closed;
	double yaw_steps = (double) g_status.delta_motors[0] + g_status.delta_motors[1] + g_status.delta_motors[2];
	double az_turned = (yaw_steps - g_nudge.yaw_steps0)*ARCSEC_PER_YAW_STEP - g_nudge.az_loop;
	double alt_turned = g_el_dir*(g_status.delta_motors[6] - g_nudge.el_steps0)*ARCSEC_PER_EL_STEP - g_nudge.alt_loop;
	g_nudge.az_left = g_nudge.az - az_turned;
	g_nudge.alt_left = g_nudge.alt - alt_turned;
	// Each axis stops once it has got there, and is not turned back if it went a little too far.
	if (g_nudge.az_left*g_nudge.az <= 0.0) g_nudge.az_rate = 0.0;
	if (g_nudge.alt_left*g_nudge.alt <= 0.0) g_nudge.alt_rate = 0.0;
	if (g_nudge.az_rate == 0.0 && g_nudge.alt_rate == 0.0) {
		g_nudge.active = false;
		return;
	}
	yaw = g_nudge.az > 0.0 ? -g_nudge.az_rate : g_nudge.az_rate; // a negative yaw turns clockwise, azimuth up
	alt = g_nudge.alt > 0.0 ? g_nudge.alt_rate : -g_nudge.alt_rate;
}

void track() {
	// Main tracking function, including bothleveling and tracking. 
	// This is called in the main loop when we are in ST_TRACKING or ST_MOVING.
	// Track the star, based on the g_az and g_alt offsets received previously from
	// the star tracker. This supercedes much of the machinery in the RobotDriver.
	Doubles velocity_target;
	Doubles angle_target;
	double roll_error, pitch_error;
	double is_tracking = 0.0;
	
	// Here we get the latest data (i.e. accelerometers) from the Teensy.
	teensy_port->ReadMessage();

	// Send the raw data to the leveller object, so that it can compute acclerations.
	PassAccelBytesToLeveller();
	
	// Update our pitch and roll targets (internally in degrees)
	UpdateTarget();

	// Update the step counts from the Teensy.
	UpdateStepCounts();

	// 2026-12-17: do not level or turn on readings that cannot be true (Sinistra, 9 December 21:10).
	// Random numbers look right now and then, so good passes only take back half of their time.
	static double bad_s = 0.0, last_check_s = 0.0;
	const double checked_s = steady_seconds();
	const double passed_s = checked_s - last_check_s;
	const bool plausible = ReadingsPlausible();
	last_check_s = checked_s;
	if (checked_s - g_driving_since_s < BAD_READINGS_S || passed_s > 0.1) bad_s = 0.0;
	else bad_s = plausible ? std::max(0.0, bad_s - 0.5*passed_s) : bad_s + passed_s;
	if (bad_s > BAD_READINGS_S) {
		bad_s = 0.0;
		AbortTracking("the accelerometer readings make no sense (roll " + std::to_string(3600*roll_estimate_filtered_)
			+ "\", pitch " + std::to_string(3600*pitch_estimate_filtered_) + "\")");
		translate(); // sends the zero velocities
		return;
	}
	
	// Now that we have updated steps, if we are in ST_SLEW_BLIND, lets see if we are close enough to the target.
	if (g_status.st_status == StState::ST_SLEW_BLIND) {
		// First check elevation. !!! Qianhui check signs. Also we should stop when we are close enough to the target.
		// Local fix 2026-12-08: a positive elevation velocity makes the step count go UP (see
		// receive_ST_angles); the old test assumed the opposite, which was only true because the
		// 16-bit velocity wrapped around.
		if ( (g_vel.el > 0.0) && (g_status.delta_motors[6] >= g_el_target) ) {
			// Print out the current elevation target and delta_motors[6] for debugging.
			std::cout << "Elevation target: " << g_el_target << ", current steps: " << g_status.delta_motors[6] << '\n';
			// Set the elevation velocity to zero.
			g_vel.el = 0.0;
		} else if ( (g_vel.el < 0.0) && (g_status.delta_motors[6] <= g_el_target) ) {
			g_vel.el = 0.0;
		}
		// Now check yaw.
		double current_yaw_steps = g_status.delta_motors[0] + g_status.delta_motors[1] + g_status.delta_motors[2];
		if ( (g_vel.yaw > 0.0) && (current_yaw_steps <= g_yaw_target) ) {
			g_vel.yaw = 0.0;
		} else if ( (g_vel.yaw < 0.0) && (current_yaw_steps >= g_yaw_target) ) {
			g_vel.yaw = 0.0;
		}
		// Local fix 2026-12-08: stop a slew that is taking far too long (see receive_ST_angles).
		if ( ((g_vel.el != 0.0) || (g_vel.yaw != 0.0)) && (steady_seconds() > g_slew_deadline_s) ) {
			std::cout << "WARNING: blind slew did not reach its target in time (elevation steps "
				<< g_status.delta_motors[6] << " -> " << g_el_target << ", yaw steps "
				<< current_yaw_steps << " -> " << g_yaw_target << "). Stopping it.\n";
			g_vel.el = 0.0;
			g_vel.yaw = 0.0;
		}
		// If both velocities have been set to zero, we are done with our big movement.
		// Set integral term sums to zero!
		if ( (g_vel.el == 0.0) && (g_vel.yaw == 0.0) ) {
			// Local fix 2026-12-08: also forget the offsets measured before the slew. Otherwise
			// the closed loop applied the whole original offset a second time until a new
			// plate solve arrived (images during a 1 deg/s slew are smeared and do not solve).
			g_az = 0.0;
			g_alt = 0.0;
			g_status.st_status = g_slew_end_idle ? StState::ST_IDLE : StState::ST_SLEW_CLOSE;
			g_slew_end_idle = false;
			g_ysum = 0.0;
			g_esum = 0.0;
		}
	}

	// The leveller simply estimates the roll and pitch in degrees. We save these
	// in arcseconds. 
	g_status.roll = 3600*roll_estimate_filtered_;
	g_status.pitch = 3600*pitch_estimate_filtered_;
	roll_error = g_config.roll_target - g_status.roll;
	pitch_error = g_config.pitch_target - g_status.pitch;
	if (!plausible) roll_error = pitch_error = 0.0; // 2026-12-17: do not level on these

	if (g_status.st_status == StState::ST_SLEW_CLOSE) is_tracking = 1.0;

	// Local fix 2026-12-16: the closed loop as a PI servo that copes with gaps between plate solves.
	// On 9 December, with a proportional term only, both robots settled 1200-1500" (azimuth) behind
	// the sky: the robot only turns at the sky's rate if the offset is large enough. An integral
	// term removes that lag, but the old one also grew while no new offset came in (Navis in the
	// wind: up to 110 s without a solve), and the proportional term kept acting on the old offset
	// however far the robot had turned since. Now, between two offsets:
	//  - the proportional term acts on what should be left of the offset after its own correction,
	//    offset * exp(-gain * age), so in total it never turns further than the offset measured;
	//  - the integral term grows for ST_FRESH_S only, then holds, and the robot coasts at the
	//    rate learned so far, i.e. it goes on following the sky;
	//  - after ST_COAST_MAX_S without any offset the robot stops turning.
	static double last_pass_s = 0.0;
	static bool coast_reported = false;
	double now_s = steady_seconds();
	double dt = limited(now_s - last_pass_s, 0.01); // s; about 0.001. Not more than 0.01 after a pause
	last_pass_s = now_s;
	double yaw_closed = 0.0, el_closed = 0.0;
	if (is_tracking > 0.0) {
		double age = now_s - g_offset_time_s;
		double az_left = (g_az + g_az_off)*exp(-std::abs(g_ygain)*age);
		double alt_left = (g_alt + g_alt_off)*exp(-std::abs(g_egain)*age);
		if (age < ST_FRESH_S) {
			g_ysum += dt*limited(az_left, ST_INT_MAX_ERR);
			g_esum += dt*limited(alt_left, ST_INT_MAX_ERR);
			if (g_yint != 0.0) g_ysum = limited(g_ysum, ST_YAW_INT_MAX/std::abs(g_yint));
			if (g_eint != 0.0) g_esum = limited(g_esum, ST_EL_INT_MAX/std::abs(g_eint));
		}
		if (age < ST_COAST_MAX_S) {
			yaw_closed = limited(g_ygain*az_left + g_yint*g_ysum, ST_YAW_MAX);
			el_closed = limited(g_egain*alt_left + g_eint*g_esum, ST_EL_MAX);
			coast_reported = false;
		} else if (!coast_reported) {
			std::cout << "WARNING: no star tracker offsets for " << ST_COAST_MAX_S
				<< " s in ST_SLEW_CLOSE: no longer turning until new ones arrive." << std::endl;
			coast_reported = true;
		}
	}
	double yaw_nudge, el_nudge; // Local fix 2026-12-16
	nudge_rates(dt, yaw_closed, el_closed, yaw_nudge, el_nudge);
	// Local fix 2026-12-09: g_el_dir (+1/-1, RC.set_el_dir) is the measured sense of the goniometer.
	// With it set correctly a POSITIVE elevation gain closes the loop; with the default +1 this
	// line is what it always was.
	double elevation_target = ARCSEC_TO_RAD*saturation(g_vel.el +
		g_el_dir*(el_closed + el_nudge));
	velocity_target.x = 0.001*g_vel.velocity*g_vel.x;
	velocity_target.y = 0.001*g_vel.velocity*g_vel.y;
	velocity_target.z = 0.001*g_vel.velocity*g_vel.z;
	
	// Create velocities for pitch and roll, based on a proportional server and our
	// errors. Convert to radians/s.
	angle_target.x = ARCSEC_TO_RAD*saturation(g_vel.roll + g_config.roll_gain*roll_error);
	angle_target.y = ARCSEC_TO_RAD*saturation(g_vel.pitch + g_config.pitch_gain*pitch_error);
	
	// Create a yaw velocity based on the target yaw velocity "yaw" and a PI servo loop
	// based on the g_az. 
	// (yaw_closed and the integral sums are worked out above, only while the closed loop is on.)
	angle_target.z = ARCSEC_TO_RAD*saturation(g_vel.yaw + yaw_closed + yaw_nudge);

	// This requests accelerations and step counts (other parts commented out)
	RequestAccelerations();
	RequestStepCounts();

	//This sends all velocities to the teensy queue of requests.
	UpdateBFFVelocityAngle(velocity_target.x, velocity_target.y, velocity_target.z, angle_target.x, angle_target.y, angle_target.z, elevation_target);
	
	// This sends all request to the Teensy via USB2
	teensy_port->SendAllRequests();

	last_stabiliser_timepoint = global_timepoint;
}

// This function makes a periodic change to the robot velocity of amplitude
// "velocity" or 0.001 * "velocity" in order to test resonances. It is an update
// to the original resonance function, which was not working correctly (why?)

void unambig() {	
	double f = 0.5; // Frequency in Hz. This has to be a global and an input!!!
	Doubles velocity_target;
	Doubles angle_target;
	velocity_target.x = 0.001*g_vel.velocity*g_vel.x*sin(2*3.14159265*f*global_timepoint*0.000001);
	velocity_target.y = 0.001*g_vel.velocity*g_vel.y*sin(2*3.14159265*f*global_timepoint*0.000001);
	velocity_target.z = 0.001*g_vel.velocity*g_vel.z*sin(2*3.14159265*f*global_timepoint*0.000001);
	angle_target.x = 0.001*g_vel.roll*sin(2*3.14159265*f*global_timepoint*0.000001);
	angle_target.y = 0.001*g_vel.pitch*sin(2*3.14159265*f*global_timepoint*0.000001);
	angle_target.z = 0.001*g_vel.yaw*sin(2*3.14159265*f*global_timepoint*0.000001);
	
	if(global_timepoint-last_stabiliser_timepoint > 1000) {
		if (f>100) {
			teensy_port->Request(STOP);
			g_vel = g_zero_vel;
			resonance_enable_flag = false;
			std::cout << global_timepoint*0.000001 << '\n';
		}	
		if(resonance_enable_flag) {
            teensy_port->ReadMessage();	
			RequestAccelerations();
			RequestStepCounts();
			//As a stress on the messaging, we update the velocity to the same value each time (this is a more realistic version of the system)
			UpdateBFFVelocityAngle(velocity_target.x, velocity_target.y, velocity_target.z, angle_target.x, angle_target.y, angle_target.z, g_vel.el);
			LogSteps(global_timepoint, g_filename, f);
		}
		if (global_timepoint-last_stabiliser_timepoint > 1500) {
		    last_stabiliser_timepoint = global_timepoint;
		} else {
		    last_stabiliser_timepoint += 1000;
		}
		if (global_timepoint-last_resonance_timepoint > 5000000 && sin(2*3.14159265*f*global_timepoint*0.000001)<0.01) {
			teensy_port->Request(STOP);
			g_vel = g_zero_vel;
			teensy_port->SendAllRequests();
			sleep(5);
			f = f + 0.5;
			std::cout << f << '\n';
			time_point_start = steady_clock::now();
			time_point_current = steady_clock::now();
			last_stabiliser_timepoint = duration_cast<microseconds>(time_point_current-time_point_start).count();
			global_timepoint = duration_cast<microseconds>(time_point_current-time_point_start).count();
			last_resonance_timepoint = global_timepoint;
		}
		teensy_port->SendAllRequests();

	}
}
 
/*
This is the main robot loop, that has an interior loop that is run about every 
milli-second, which is forked as a thread from the RobotControlServer's start_robot_loop 
*/
static void KeepAlive() {
	alive_counter++;
}

// 2026-12-17: look for the board until it is there. Nothing can be sent to the motors meanwhile: the board goes on
// with the last velocities it was given, so this has to be quick, and a blind slew, which counts its steps, must
// not go on as if nothing had happened.
static void FindBoard() {
	g_link = "searching for the board";
	const double t0 = steady_seconds();
	bool said = false;
	for (int tries = 1; !teensy_port->Search(); ++tries) {
		if (GLOBAL_SERVER_STATUS == GssState::ROBOT_DISCONNECT) return;
		if (!said) {
			std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK);
			g_fault = "the motor board does not answer. It keeps the last velocities: if the robot moves, switch the motor power off";
			std::cout << "ERROR: " << g_fault << std::endl;
			said = true;
		}
		// half a second; later 3 s, because asking for the ID disturbs the auxiliary board's own server
		for (int k = 0; k < (tries < 5 ? 25 : 150); ++k) {
			if (GLOBAL_SERVER_STATUS == GssState::ROBOT_DISCONNECT) return;
			KeepAlive();
			usleep(20000);
		}
	}
	g_link = "ok";
	g_driving_since_s = steady_seconds();
	std::cout << "Motor board found after " << g_driving_since_s - t0 << " s" << std::endl;
	if (said) {
		std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK);
		g_fault = "";
	}
}

int robot_loop() {
    // Initialise the communication port to the Teensy
    // Local fix 2026-12-07: when the watchdog cancels this thread (or cancels it during the
    // 1 s sleep in ClosePort() after a disconnect), the code at the end of this function is
    // never reached, so the serial port stayed open and one file descriptor leaked per
    // restart. After about 1000 restarts the process hit its limit of 1024 descriptors and
    // the server stopped answering. Close the previous loop's port here, once the new one
    // is open. The old object itself is not deleted, because the command thread
    // (MoveSingleActuator/MoveSingleMotor) may still be holding the pointer.
    // 2026-12-17: close the old port first. With both open, the new one could get the rest of a reply meant for the
    // old one; and while the board was looked for a second time its port was still taken.
    Comms::TeensyLink::while_waiting_ = KeepAlive;
    Comms::TeensyLink *old_port = teensy_port;
    if (old_port != nullptr && old_port->teensy_ >= 0) {
        int fd = old_port->teensy_;
        old_port->teensy_ = -1;
        close(fd);
    }
    g_link = "searching for the board";
    teensy_port = new Comms::TeensyLink(128);
    if (teensy_port->Connected()) g_link = "ok";
    else FindBoard();
    g_driving_since_s = steady_seconds();

	// Reset the loop counter
	loop_counter = 0;
	
	//Necessary global timing measures (why needed?)
    time_point_start = steady_clock::now();
    time_point_current = steady_clock::now();
    global_timepoint = duration_cast<microseconds>(time_point_current-time_point_start).count();
	last_stabiliser_timepoint = duration_cast<microseconds>(time_point_current-time_point_start).count();
    last_resonance_timepoint = duration_cast<microseconds>(time_point_current-time_point_start).count();

	bool closed_loop_enable_flag = true;
	time_point_start = steady_clock::now();
	while(closed_loop_enable_flag) {
		//Boolean to store if we have done anything on this loop and wait a little bit if we haven't
		alive_counter++;
		
		if (GLOBAL_STATUS_CHANGED) {
			time_point_start = steady_clock::now();
			time_point_current = steady_clock::now();
            last_stabiliser_timepoint = duration_cast<microseconds>(time_point_current-time_point_start).count();
 			resonance_enable_flag = true;
			GLOBAL_STATUS_CHANGED = false;
		}
		time_point_current = steady_clock::now();
		global_timepoint = duration_cast<microseconds>(time_point_current-time_point_start).count();

		// 2026-12-17: the board must answer while it is being driven (in ROBOT_IDLE it is not spoken to)
		if (GLOBAL_SERVER_STATUS == GssState::ROBOT_IDLE || GLOBAL_SERVER_STATUS == GssState::ROBOT_DISCONNECT) {
			g_driving_since_s = steady_seconds();
		} else if (steady_seconds() - std::max(teensy_port->LastDataTime(), g_driving_since_s) > LINK_MAX_SILENCE_S) {
			std::cout << "ERROR: no readings from the motor board for " << LINK_MAX_SILENCE_S << " s, looking for it again" << std::endl;
			FindBoard();
			if (g_status.st_status == StState::ST_SLEW_BLIND && GLOBAL_SERVER_STATUS == GssState::ROBOT_TRACK) {
				AbortTracking("the motor board was lost during a blind slew");
			}
			std::lock_guard<std::mutex> lock(GLOB_STATUS_LOCK);
			g_nudge.active = false; // it counts steps, and the board may have started again from zero
		}

		switch(GLOBAL_SERVER_STATUS) {
			case GssState::ROBOT_IDLE:
				usleep(10);
				break;
			case GssState::ROBOT_TRANSLATE:
				translate();
				break;
			case GssState::ROBOT_RESONANCE:
				unambig();
				break;
			case GssState::ROBOT_TRACK:
				track();
				break;
			case GssState::ROBOT_DISCONNECT:
			    std::cout << "disconnecting\n";
			    translate();
			    closed_loop_enable_flag = false;
			default:
			    usleep(10);
				break;
		}
		// Local fix 2026-12-07: sleep for what is left of this 1 ms pass, and only if something
		// is left. usleep() takes an unsigned number, so when a pass had already taken more
		// than 1 ms the negative value became about 4.29e9 us and the loop slept for 71
		// minutes, until the watchdog cancelled and restarted it.
		long remaining_us = duration_cast<microseconds>(time_point_current-steady_clock::now()).count() + 1000;
		if (remaining_us > 0) {
			usleep(remaining_us);
		}
		loop_counter++;
		
	}
	teensy_port->ClosePort();
    delete teensy_port;
    teensy_port = nullptr; // Local fix 2026-12-07: so that the next robot_loop does not close it again
    g_link = "not started";
    return 0;
}