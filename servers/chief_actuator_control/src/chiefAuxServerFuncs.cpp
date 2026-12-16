#include <fmt/core.h>
#include <iostream>
#include <stdint.h>
#include <commander/commander.h>
#include <time.h>
#include <cstdlib>
#include <cmath>
#include "SerialPort.h"
#include "chiefAuxGlobals.hpp"

using json = nlohmann::json;

using std::chrono::steady_clock;
using std::chrono::duration_cast;
using std::chrono::duration;
using std::chrono::milliseconds;

using namespace std;

Comms::SerialPort teensy_port(130);

/*
Struct to hold piezo voltages and displacements
*/
struct piezoPWMvals{
    double DextraX_V = -12.0;
    double DextraY_V = -12.0;
    double SinistraX_V = -12.0;
    double SinistraY_V = -12.0;
    double Science_V =  -12.0;
    
    double DextraX_um = 0.0;
    double DextraY_um = 0.0;
    double SinistraX_um = 0.0;
    double SinistraY_um = 0.0;
    double Science_um = 0.0;
};

/*
Struct to hold PC/Motor voltages and currents
*/
struct powerStatus{
    double PC_V;
    double PC_A;
    double motor_V;
    double motor_A;
};

/*
Struct to hold the displacement, voltage and status of a piezo
for return of server
*/
struct piezoStatus{
    double um;
    double voltage;
    string msg;
};

/*
2026-12-16: where the tip/tilt piezos are, without talking to the Teensy. Reply of
receiveRelativeTipTiltPos, centreTipTilt and getTipTilt.
*/
struct tipTiltStatus{
    double DextraX_V, DextraY_V, SinistraX_V, SinistraY_V;
};

/*
Struct to hold all relevant status information
*/
struct status{
    piezoPWMvals ppv; // Piezo positions
    int32_t sdc_step_count; // SDC step count
    powerStatus ps; // Power status
    string msg; // Message
};

/*
Struct for a 2D centroid
*/
struct centroid {
    double x;
    double y;
};

// Global struct initialisation
piezoPWMvals PPV;
powerStatus PS;
double SDC_pos;
int32_t SDC_step_count;

// Voltage range
double V_max = 100.0;
double V_min = -12.0;
double V_diff = V_max - V_min;
double V_centre = 0.5*(V_max + V_min); // 44 V: the tip/tilt lenses can go equally far both ways
const double V_to_um = 1.313333333; // tip/tilt piezos


// Chief Auxillary server
struct ChiefAuxServer {

    ChiefAuxServer(){
        fmt::print("ChiefAuxServer\n");
        
    }

    ~ChiefAuxServer(){
        fmt::print("~ChiefAuxServer\n");
    }

    /*
    Request the full status of the aux server from the global struct
    */
    status requestStatus(){
        status ret_status;
        
        ret_status.ppv = PPV;
        readWattmeterAndSDC();
        ret_status.ps = PS;
        ret_status.sdc_step_count = SDC_step_count;

        ret_status.msg = "Updated values";

        return ret_status;
    }

    /*
    Move the SDC stage
    Inputs:
        steps - number of steps to take
        period - how long between steps (in us)
    Output:
        returns message of what command was sent
    */
    string moveSDC(int32_t steps, uint16_t period) {
        string ret_msg;
        // -ve steps is towards middle of injection system
        int32_to_bytes(steps, &teensy_port.steps[0], &teensy_port.steps[1], &teensy_port.steps[2], &teensy_port.steps[3]);
        uint16_to_bytes(period, &teensy_port.period[0], &teensy_port.period[1]);
        teensy_port.Request(SETSDC);
        teensy_port.SendAllRequests();
        ret_msg = "Moving fine stage " + to_string(steps) + " at " + to_string(period) + " microseconds per step";
        return ret_msg;
    }

    /*
    Homes the fine stage to 0
    */
    string homeSDC() {
        string ret_msg;
        // -ve steps is towards middle of injection system
        int32_t steps = 450000;
        uint16_t period = 100;
        int32_to_bytes(steps, &teensy_port.steps[0], &teensy_port.steps[1], &teensy_port.steps[2], &teensy_port.steps[3]);
        uint16_to_bytes(period, &teensy_port.period[0], &teensy_port.period[1]);
        teensy_port.Request(SETSDC);
        teensy_port.SendAllRequests();

        // Local fix 2026-12-08: give up after 120 s (the move itself is 450000 x 100 us = 45 s).
        // Before, a limit switch that was never reached (or replies that never arrived) kept
        // this loop - and with it the whole chief aux server - going for ever.
        int waited_s = 0;
        while (true){
            if (waited_s >= 120){
                return "Fine stage NOT homed: the home limit switch was not reached within 120 s.";
            }
            waited_s++;
            sleep(1); // Sleep while moving
            
            // Request current position
            teensy_port.Request(GETSDC);
            teensy_port.SendAllRequests();
            usleep(150);
            teensy_port.ReadMessage();
            // Check if done, exit if it iss
            if (teensy_port.current_step == 0){
                break;
            }       
        }

        ret_msg = "Fine stage is homed";
        return ret_msg;
    }

    /*
    Moves one of the tip/tilt piezos to a new voltage
    Inputs:
        flag - which piezo:
            0 - Dextra X
            1 - Dextra Y
            2 - Sinistra X
            3 - Sinistra Y
        voltage - new voltage for the piezo
    Output:
        piezoStatus of the chosen piezo
    */
    piezoStatus moveTipTiltPiezo(int flag, double voltage){
        
        piezoStatus ps;

        // Check if at limits
        if (voltage < V_max && voltage >= V_min){
            
            //double um_to_V = 0.7614213197969543;
            //double voltage = um_to_V*um-15;
            double um = V_to_um*(voltage - V_min);

            string ret_msg_tmp; 

            // Set current status depending on flag
            if (flag == 0){
                PPV.DextraX_V = voltage;
                PPV.DextraX_um = um;
                ret_msg_tmp = "Dextra X";
            } else if (flag == 1){
                PPV.DextraY_V = voltage;
                PPV.DextraY_um = um;
                ret_msg_tmp = "Dextra Y";
            } else if (flag == 2){
                PPV.SinistraX_V = voltage;
                PPV.SinistraX_um = um;
                ret_msg_tmp = "Sinistra X";
            } else if (flag == 3){
                PPV.SinistraY_V = voltage;
                PPV.SinistraY_um = um;
                ret_msg_tmp = "Sinistra Y";
            }

            sendPiezoVals(PPV);
            string ret_msg = "Moved " + ret_msg_tmp + " piezo to " + to_string(voltage) + "V (" + to_string(um) + " microns)";
            
            ps.um = um;
            ps.voltage = voltage;
            ps.msg = ret_msg;

        } else{
            ps.um = 0.0;
            ps.voltage = 0.0;
            ps.msg = "Piezo value out of range";
        }
        
        return ps;
    }

    /*
    Accepts differential positions from the client (tip/tilt camera) and moves the relevant piezos to match them.
    Inputs:
        Dpos - Dextra differential position to move (centroid struct of x and y)
        Spos - Sinistra differential position to move (centroid struct of x and y)
        gain - gain of the proportional controller
    Output:
        returns the new voltages (2026-12-16; was a text with the changes)
    */
    tipTiltStatus receiveRelativeTipTiltPos(centroid Dpos, centroid Spos, double gain){

        // Fix 2026-12-16: one NaN would stay in the voltages for ever
        if (!std::isfinite(Dpos.x + Dpos.y + Spos.x + Spos.y + gain)) return getTipTilt();

        // Convert pixel differential position to voltage movement (including proportional gain)
        double px_to_um = 1.725; 
        double um_to_V = 0.7614213197969543;
        double conversion = px_to_um*um_to_V*gain;
        
        // Convert between pixel positions and piezo X/Y movements
        double Dx = cos(Dextra_angle)*Dpos.x - sin(Dextra_angle)*Dpos.y;
        double Dy = -sin(Dextra_angle)*Dpos.x - cos(Dextra_angle)*Dpos.y;
        double Sx = cos(Sinistra_angle)*Spos.x - sin(Sinistra_angle)*Spos.y;
        double Sy = sin(Sinistra_angle)*Spos.x + cos(Sinistra_angle)*Spos.y;

        // Set values
        PPV.DextraX_V += conversion*Dx;
        PPV.DextraY_V += conversion*Dy;
        PPV.SinistraX_V += conversion*Sx;
        PPV.SinistraY_V += conversion*Sy;
        
        // Ensure we don't go beyond the range
        if (PPV.DextraX_V > V_max){
            PPV.DextraX_V = V_max;
        } else if (PPV.DextraX_V < V_min){
            PPV.DextraX_V = V_min;
        }
        
        if (PPV.DextraY_V > V_max){
            PPV.DextraY_V = V_max;
        } else if (PPV.DextraY_V < V_min){
            PPV.DextraY_V = V_min;
        }
        
        if (PPV.SinistraX_V > V_max){
            PPV.SinistraX_V = V_max;
        } else if (PPV.SinistraX_V < V_min){
            PPV.SinistraX_V = V_min;
        }
        
        if (PPV.SinistraY_V > V_max){
            PPV.SinistraY_V = V_max;
        } else if (PPV.SinistraY_V < V_min){
            PPV.SinistraY_V = V_min;
        }

        // Send values
        updateTipTiltMicrons();
        sendPiezoVals(PPV);
        
        return getTipTilt();
    }

    /*
    2026-12-16: put the tip/tilt piezos in the middle of their range. They start at the bottom
    (-12 V), where the servo can only push the spot one way. Going from there to the middle moves
    the spot on the fibre injection camera by about 50 pixels, so do it before looking for the star.
    Inputs:
        which - 1 for Dextra, 2 for Sinistra, 3 for both
    */
    tipTiltStatus centreTipTilt(int which){
        if (which & 1) PPV.DextraX_V = PPV.DextraY_V = V_centre;
        if (which & 2) PPV.SinistraX_V = PPV.SinistraY_V = V_centre;
        if (which & 3){
            updateTipTiltMicrons();
            sendPiezoVals(PPV);
        }
        return getTipTilt();
    }

    /*
    2026-12-16: the tip/tilt voltages last sent to the Teensy
    */
    tipTiltStatus getTipTilt(){
        return tipTiltStatus{PPV.DextraX_V, PPV.DextraY_V, PPV.SinistraX_V, PPV.SinistraY_V};
    }

    // Fix 2026-12-16: the servo used to add up microns that ignored its gain and the limits
    void updateTipTiltMicrons(){
        PPV.DextraX_um = V_to_um*(PPV.DextraX_V - V_min);
        PPV.DextraY_um = V_to_um*(PPV.DextraY_V - V_min);
        PPV.SinistraX_um = V_to_um*(PPV.SinistraX_V - V_min);
        PPV.SinistraY_um = V_to_um*(PPV.SinistraY_V - V_min);
    }

    /*
    Moves the science piezo stack to a new voltage
    Inputs:
        voltage - new voltage
    Output:
        piezoStatus of the science stack
    */
    piezoStatus moveSciPiezo(double voltage){

        piezoStatus ps;

        if (voltage < V_max && voltage >= V_min){
            //double img_px_to_img_um = 6.5;
            //double img_um_to_piezo_um = 0.8333333333;
            //double um_to_V = 6.428801028608165;
            //double conversion = img_px_to_img_um*img_um_to_piezo_um*um_to_V;
            //double im_px_to_piezo_um = 5.41666666;
            double V_to_um = 0.15555;
            
            // Calculate voltage and displacement
            double um = V_to_um*(voltage - V_min);
            PPV.Science_V = voltage;
            PPV.Science_um = um;

            string ret_msg = "Moved science piezo to " + to_string(PPV.Science_V) + "V (moved " + to_string(um) + " microns)";
            
            // Send updated values
            sendPiezoVals(PPV);

            // Prepare return status
            ps.um = um;
            ps.voltage = voltage;
            ps.msg = ret_msg;
        
        } else {
            ps.um = 0.0;
            ps.voltage = 0.0;
            ps.msg = "Piezo value out of range";
        }
        return ps;
    }

    /*
    Get current SDC position; returns step count
    */
    int32_t getSDCpos(){
        teensy_port.Request(GETSDC);
        teensy_port.SendAllRequests();
        usleep(150);
        teensy_port.ReadMessage();
        // Recall that negative values are towards the centre of the injection system from home
        SDC_step_count = -teensy_port.current_step; 
        return SDC_step_count;
    }

    /*
    Read the Wattmeter and SDC together, update the status struct and output to terminal
    */
    void readWattmeterAndSDC() {
        teensy_port.Request(WATTMETER);
        teensy_port.Request(GETSDC);
        teensy_port.SendAllRequests();
        usleep(150);
        teensy_port.ReadMessage();
        
        // Update values
        PS.PC_V = teensy_port.PC_Voltage;
        PS.PC_A = teensy_port.PC_Current;
        PS.motor_V = teensy_port.Motor_Voltage;
        PS.motor_A = teensy_port.Motor_Current;
        
        // Recall that negative values are towards the centre of the injection system from home
        SDC_step_count = -teensy_port.current_step;

        // Local fix 2026-12-08: these five lines were printed on every status request (~1.5 a second,
        // no time stamp), which filled logs/n0_Auxillary.log. Now one time-stamped line a minute,
        // which still gives a usable power history. The live values are in every status reply.
        static auto last_print = steady_clock::now() - std::chrono::minutes(2);
        if (steady_clock::now() - last_print >= std::chrono::minutes(1)) {
            last_print = steady_clock::now();
            time_t now = time(nullptr);
            char stamp[32];
            strftime(stamp, sizeof(stamp), "%Y-%m-%d %H:%M:%S", localtime(&now));
            cout << stamp << " power: PC " << PS.PC_V << " mV " << PS.PC_A << " mA, motor "
                 << PS.motor_V << " mV " << PS.motor_A << " mA, SDC position (um) " << SDC_step_count << endl;
        }
    }

    /*
    Takes the voltage and converts to the PWM integer
    Inputs:
        voltage - voltage to convert
    Output:
        rounded PWM value
    */  
    uint8_t roundPWM(double voltage){
        uint8_t ret_val;
        double V_to_PWM = 256/(V_max - V_min); // Conversion factor
        long temp = lround(V_to_PWM*(voltage-V_min)); // Convert
        // Local fix 2026-12-08: from ~99.8 V up this gave 256, which became 0 (= V_min) as uint8:
        // a tip/tilt servo reaching its upper limit sent the piezo to the bottom of its range.
        if (temp > 255) temp = 255;
        if (temp < 0) temp = 0;
        ret_val = (uint8_t) temp; // to uint8
        return ret_val;
    }

    /*
    Send the piezo status values to the teensy
    Inputs:
        ppv - current/updated piezo values (in struct)
    */  
    void sendPiezoVals(piezoPWMvals ppv) {
        // Convert all voltages to PWM, and put in message buffer
        teensy_port.piezo_duties[0] = roundPWM(ppv.DextraX_V);
        teensy_port.piezo_duties[1] = roundPWM(ppv.DextraY_V);
        teensy_port.piezo_duties[2] = roundPWM(ppv.SinistraX_V);
        teensy_port.piezo_duties[3] = roundPWM(ppv.SinistraY_V);
        teensy_port.piezo_duties[4] = roundPWM(ppv.Science_V);

        // Send values to teensy
        teensy_port.Request(SETPWM);
        teensy_port.SendAllRequests();
    }

};


namespace nlohmann {
    // Serialiser to convert status struct to/from JSON
    template <>
    struct adl_serializer<status> {
        static void to_json(json& j, const status& s) {
            j = json{{"PC_current", s.ps.PC_A}, 
                     {"PC_voltage", s.ps.PC_V},
                     {"Motor_current", s.ps.motor_A}, 
                     {"Motor_voltage", s.ps.motor_V},
                     {"Dextra_X_V", s.ppv.DextraX_V}, 
                     {"Dextra_Y_V", s.ppv.DextraY_V},
                     {"Sinistra_X_V", s.ppv.SinistraX_V}, 
                     {"Sinistra_Y_V", s.ppv.SinistraY_V},
                     {"Science_V", s.ppv.Science_V},
                     {"Dextra_X_um", s.ppv.DextraX_um}, 
                     {"Dextra_Y_um", s.ppv.DextraY_um},
                     {"Sinistra_X_um", s.ppv.SinistraX_um}, 
                     {"Sinistra_Y_um", s.ppv.SinistraY_um},
                     {"Science_um", s.ppv.Science_um},
                     {"SDC_step_count", s.sdc_step_count},
                     {"message",s.msg}};
        }

        static void from_json(const json& j, status& s) {
            j.at("PC_current").get_to(s.ps.PC_A);
            j.at("PC_voltage").get_to(s.ps.PC_V);
            j.at("Motor_current").get_to(s.ps.motor_A);
            j.at("Motor_voltage").get_to(s.ps.motor_V);
            j.at("Dextra_X_V").get_to(s.ppv.DextraX_V);
            j.at("Dextra_Y_V").get_to(s.ppv.DextraY_V);
            j.at("Sinistra_X_V").get_to(s.ppv.SinistraX_V);
            j.at("Sinistra_Y_V").get_to(s.ppv.SinistraY_V);
            j.at("Science_V").get_to(s.ppv.Science_V);
            j.at("Dextra_X_um").get_to(s.ppv.DextraX_um);
            j.at("Dextra_Y_um").get_to(s.ppv.DextraY_um);
            j.at("Sinistra_X_um").get_to(s.ppv.SinistraX_um);
            j.at("Sinistra_Y_um").get_to(s.ppv.SinistraY_um);
            j.at("Science_um").get_to(s.ppv.Science_um);
            j.at("SDC_step_count").get_to(s.sdc_step_count);
            j.at("message").get_to(s.msg);
        }
    };

    // 2026-12-16
    template <>
    struct adl_serializer<tipTiltStatus> {
        static void to_json(json& j, const tipTiltStatus& s) {
            j = json{{"Dextra_X_V", s.DextraX_V}, {"Dextra_Y_V", s.DextraY_V},
                     {"Sinistra_X_V", s.SinistraX_V}, {"Sinistra_Y_V", s.SinistraY_V},
                     {"V_centre", V_centre}, {"V_min", V_min}, {"V_max", V_max}};
        }

        static void from_json(const json& j, tipTiltStatus& s) {
            j.at("Dextra_X_V").get_to(s.DextraX_V);
            j.at("Dextra_Y_V").get_to(s.DextraY_V);
            j.at("Sinistra_X_V").get_to(s.SinistraX_V);
            j.at("Sinistra_Y_V").get_to(s.SinistraY_V);
        }
    };

    // Serialiser to convert centroid struct to/from JSON
    template <>
    struct adl_serializer<centroid> {
        static void to_json(json& j, const centroid& c) {
            j = json{{"x", c.x},{"y", c.y}};
        }

        static void from_json(const json& j, centroid& c) {
            j.at("x").get_to(c.x);
            j.at("y").get_to(c.y);
        }
    };

    // Serialiser to convert piezoStatus struct to/from JSON
    template <>
    struct adl_serializer<piezoStatus> {
        static void to_json(json& j, const piezoStatus& ps) {
            j = json{{"voltage", ps.voltage},{"position", ps.um},{"message", ps.msg}};
        }

        static void from_json(const json& j, piezoStatus& ps) {
            j.at("voltage").get_to(ps.voltage);
            j.at("position").get_to(ps.um);
            j.at("message").get_to(ps.msg);
        }
    };
}

// Register as commander server
COMMANDER_REGISTER(m)
{
    m.instance<ChiefAuxServer>("CA")
        // .def("requestStatus", &ChiefAuxServer::requestStatus, "Get information on all actuators and power")
        .def("status", &ChiefAuxServer::requestStatus, "Get information on all actuators and power") //rename the command to algin with FSM
		.def("moveSDC", &ChiefAuxServer::moveSDC, "Move fine stage [steps, period (us)]")
        .def("homeSDC", &ChiefAuxServer::homeSDC, "Home fine stage")
        .def("SDCpos", &ChiefAuxServer::getSDCpos, "Get fine stage position")
		.def("moveTipTiltPiezo", &ChiefAuxServer::moveTipTiltPiezo, "Set the tip/tilt piezos. Flag parameter is 0 for DX, 1 for DY, 2 for SX, 3 for SY [flag, voltage]")
		.def("receiveRelativeTipTiltPos", &ChiefAuxServer::receiveRelativeTipTiltPos, "Receive positions to update tip tilt piezos [Dextra differential centroid, Sinistra differential centroid, gain]")
		.def("centreTipTilt", &ChiefAuxServer::centreTipTilt, "Put the tip/tilt piezos in the middle of their range [1 Dextra, 2 Sinistra, 3 both]")
		.def("getTipTilt", &ChiefAuxServer::getTipTilt, "Get the tip/tilt piezo voltages (does not talk to the Teensy)")
		.def("moveSciPiezo", &ChiefAuxServer::moveSciPiezo, "Set the science piezo [voltage]");
}
