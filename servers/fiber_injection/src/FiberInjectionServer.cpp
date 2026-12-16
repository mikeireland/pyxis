#include <fstream>
#include <fmt/core.h>
#include <iostream>
#include <commander/commander.h>
#include <commander/client/socket.h>
#include "FLIRcamServerFuncs.h"
#include "globals.h"
#include "toml.hpp"
#include "centroid.hpp"
#include "spot.hpp"
#include <opencv2/opencv.hpp>

#include <chrono>
#include <ctime>

/*
Struct to hold information on relevant centroids:
    current_pos - current measured centroid
    target_pos - centroid to aim for
    diff_pos - difference between current and target
    centre - centre position of the FOV window
*/ 

struct injection_centroids{
    centroid current_pos {0.0,0.0};
    centroid target_pos {0.0,0.0};
    centroid diff_pos {0.0,0.0};
    centroid centre {0.0,0.0};
};


/*
Centroiding settings for the various modes:
    interp_size - number of pixels to interpolate centroid over
    gaussian_radius - radius of the gaussian blur
    window_size - size of the window to gaussian blur over
    gain - gain of WCOG centroid technique
    weights - weights of the WCOG centroid technique
*/
struct centroid_settings{
    int interp_size;
    int gaussian_radius;
    int window_size;
    double gain; // Local fix 2026-12-08: was int, so a gain of e.g. 1.2 in the config was never used
    cv::Mat weights;
};

/*
Struct to hold a region of interest
*/
struct ROI{
    int width;
    int height;
    int offset_x;
    int offset_y;
};

pthread_mutex_t GLOB_FI_FLAG_LOCK;

commander::client::Socket* CA_SOCKET;     // for the camera thread only (a socket must not be shared by threads)
commander::client::Socket* CA_CMD_SOCKET; // 2026-12-16: for the commands of the server

/*
2026-12-16: the tip/tilt servo of one deputy. Protected by GLOB_FI_FLAG_LOCK.
*/
struct tiptilt_axis{
    tiptilt_axis(const char* name_, int bit_) : name(name_), bit(bit_) {}
    const char* name;
    int bit;            // in GLOB_FI_TIPTILTSERVO_FLAG
    Spot spot;          // in the last image, full-sensor pixels
    double volts[2] = {NAN, NAN};   // X, Y, as told by the chief aux server
    std::chrono::steady_clock::time_point last_found;
    bool candidate = false; // there was a spot in the last image, at
    double last_x = 0, last_y = 0;
    bool centred = false;   // the piezos were put back in the middle because the star is gone
    // sums over the present second, and the results of the last one
    int n = 0, n_found = 0, n_limit = 0;
    double sum2 = 0;
    double found = 0, rms = 0, limit = 0;
};
tiptilt_axis GLOB_FI_TT[2] = {{"Dextra", 1}, {"Sinistra", 2}};
SpotSettings GLOB_FI_SPOT;
int GLOB_FI_WINDOW_SINGLE = 200;    // pixels: window around the target when only one deputy is servoed
double GLOB_FI_RECENTRE_S = 3.0;    // star gone for this long: piezos back to the middle
double GLOB_FI_LOCKED_PX = 3.0;     // "locked": star in 90 % of the images, rms distance below this
double GLOB_FI_FPS = 0;
std::string GLOB_FI_CA_ERROR;       // why the last message to the chief aux server failed, "" if it did not
// The camera's settings before the servo was switched on
configuration GLOB_FI_BEFORE_TT;
int GLOB_FI_BEFORE_NUMFRAMES = 0;

int GLOB_FI_ENABLECENTROID_FLAG; // Flag to enable/disable centroiding
int GLOB_FI_TIPTILTSERVO_FLAG; // Flag to do fine tip/tilt servoing. 0 for none, 1 for Dextra, 2 for Sinistra, 3 for both.
int GLOB_FI_SET_TARGET_FLAG; // Set a new target position flag

// Centroid structs for the two deputies
injection_centroids GLOB_FI_DEXTRA_CENTROIDS;
injection_centroids GLOB_FI_SINISTRA_CENTROIDS;

// Two different modes: fine and coarse. Fine is the Tip/Tilt servo mode, wheras coarse is designed
// to only be corrected by the deputy plate solver
centroid_settings GLOB_FI_COARSE_SETTINGS;
centroid_settings GLOB_FI_FINE_SETTINGS;

double GLOB_FI_SERVO_GAIN;

using json = nlohmann::json;

// Centroid/JSON serialiser
namespace nlohmann {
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
}

/*
Function to round up a number to the nearest multiple of another
Inputs:
    numToRound - number to round
    multiple - round numToRound up to the nearest multiple of this number
Outputs:
    rounded number
*/
int roundUp(int numToRound, int multiple) {
    assert(multiple && ((multiple & (multiple - 1)) == 0));
    return (numToRound + multiple - 1) & -multiple;
}

/*
Function to round down a number to the nearest multiple of another
Inputs:
    numToRound - number to round
    multiple - round numToRound down to the nearest multiple of this number
Outputs:
    rounded number
*/
int roundDown(int numToRound, int multiple) {
    assert(multiple && ((multiple & (multiple - 1)) == 0));
    return (numToRound) & -multiple;
}

/*
Calculate the ROI for the fine centroiding (for the tip/tilt servo)
Designed such that it will have the spots of the deputies in frame with the full motion of
the tip/tilt piezos.
2026-12-16: flag (1 Dextra, 2 Sinistra, 3 both). With one deputy there is room for a larger window
around its target, and fewer rows to read than with both.
Returns the ROI needed for the tip/tilt servo to run at ~200Hz
*/
int fineWindow(int flag){
    return flag == 3 ? GLOB_FI_FINE_SETTINGS.window_size : GLOB_FI_WINDOW_SINGLE;
}

ROI calcROI(int flag){
    ROI ret_ROI;

    // Get centroid information
    pthread_mutex_lock(&GLOB_FI_FLAG_LOCK);
    injection_centroids dCentroid = GLOB_FI_DEXTRA_CENTROIDS;
    injection_centroids sCentroid = GLOB_FI_SINISTRA_CENTROIDS;
    pthread_mutex_unlock(&GLOB_FI_FLAG_LOCK);
    if (flag == 1) sCentroid = dCentroid;
    if (flag == 2) dCentroid = sCentroid;
    const int window = fineWindow(flag);

    // Set the width to include the target spots, and additional buffer according to the window size
    int width = abs(dCentroid.target_pos.x - sCentroid.target_pos.x) + window;
    int height = abs(dCentroid.target_pos.y - sCentroid.target_pos.y) + window;

    int xoffset, yoffset;

    // Calculate offsets
    if (dCentroid.target_pos.x < sCentroid.target_pos.x){
        xoffset = dCentroid.target_pos.x - window/2;
    } else {
        xoffset = sCentroid.target_pos.x - window/2;
    }
    if (dCentroid.target_pos.y < sCentroid.target_pos.y){ // Local fix 2026-12-08: compared .y with .x
        yoffset = dCentroid.target_pos.y - window/2;
    } else {
        yoffset = sCentroid.target_pos.y - window/2;
    }

    // Round for FLIR reasons
    ret_ROI.width = roundUp(width,4)+4;
    ret_ROI.height = roundUp(height,4)+4;
    ret_ROI.offset_x = roundDown(xoffset,4);
    ret_ROI.offset_y = roundDown(yoffset,4);
    // Fix 2026-12-16: stay on the sensor, whatever the targets and the window size are
    ret_ROI.width = std::min(ret_ROI.width, roundDown(GLOB_WIDTH_MAX,4));
    ret_ROI.height = std::min(ret_ROI.height, roundDown(GLOB_HEIGHT_MAX,4));
    ret_ROI.offset_x = std::max(0, std::min(ret_ROI.offset_x, roundDown(GLOB_WIDTH_MAX - ret_ROI.width,4)));
    ret_ROI.offset_y = std::max(0, std::min(ret_ROI.offset_y, roundDown(GLOB_HEIGHT_MAX - ret_ROI.height,4)));

    return ret_ROI;
}

// Take over the voltages in a reply of the chief aux server
static void storeVolts(const json &reply){
    pthread_mutex_lock(&GLOB_FI_FLAG_LOCK);
    for (auto &tt : GLOB_FI_TT){
        tt.volts[0] = reply.at(string(tt.name) + "_X_V").get<double>();
        tt.volts[1] = reply.at(string(tt.name) + "_Y_V").get<double>();
        const double low = reply.at("V_min").get<double>(), high = reply.at("V_max").get<double>();
        for (double v : tt.volts) if (v <= low + 0.1 || v >= high - 0.1) { tt.n_limit++; break; }
    }
    GLOB_FI_CA_ERROR = "";
    pthread_mutex_unlock(&GLOB_FI_FLAG_LOCK);
}

static void caFailed(const std::exception &e){
    cout << "Tip/tilt servo: the chief aux server did not take the message: " << e.what() << endl;
    pthread_mutex_lock(&GLOB_FI_FLAG_LOCK);
    GLOB_FI_CA_ERROR = e.what();
    pthread_mutex_unlock(&GLOB_FI_FLAG_LOCK);
}

// Local fix 2026-12-08: send the tip/tilt offsets to the chief aux server without blocking the camera
// thread for long, and without killing it. The client socket now gives up after its timeout and
// throws (it used to wait forever, e.g. while the chief aux server was down). After a failure the
// sending pauses for 5 s, so that the camera keeps delivering frames (and Stop still works).
static std::chrono::steady_clock::time_point GLOB_FI_CA_RETRY_AFTER;
template <typename... Ts>
static bool sendFromCamera(const char* command, Ts... args){
    if (std::chrono::steady_clock::now() < GLOB_FI_CA_RETRY_AFTER) return false;
    try {
        storeVolts(CA_SOCKET->send<json>(command, args...));
        return true;
    } catch (const std::exception &e) {
        caFailed(e);
        GLOB_FI_CA_RETRY_AFTER = std::chrono::steady_clock::now() + std::chrono::seconds(5);
        return false;
    }
}

/*
2026-12-16: one step of the tip/tilt servo, for every image. Only moves the piezos of a deputy whose
star is really there (findSpot); without one they stay where they are, and after GLOB_FI_RECENTRE_S go
back to the middle, so that they can reach equally far when the star comes back.
*/
static void tipTiltStep(const cv::Mat &img, int flag){
    const cv::Point offset(GLOB_CONFIG_PARAMS.offsetX, GLOB_CONFIG_PARAMS.offsetY);
    injection_centroids* const deputies[2] = {&GLOB_FI_DEXTRA_CENTROIDS, &GLOB_FI_SINISTRA_CENTROIDS};
    const int size = fineWindow(flag);
    const auto now = std::chrono::steady_clock::now();
    centroid move[2] = {{0.0,0.0},{0.0,0.0}};
    bool any = false;
    int recentre = 0;
    for (int k = 0; k < 2; k++){
        tiptilt_axis &tt = GLOB_FI_TT[k];
        if (!(flag & tt.bit)) continue;
        pthread_mutex_lock(&GLOB_FI_FLAG_LOCK);
        const centroid target = deputies[k]->target_pos;
        pthread_mutex_unlock(&GLOB_FI_FLAG_LOCK);

        Spot spot = findSpot(img, cv::Rect(lround(target.x) - offset.x - size/2, lround(target.y) - offset.y - size/2, size, size), GLOB_FI_SPOT);
        spot.x += offset.x;
        spot.y += offset.y;

        pthread_mutex_lock(&GLOB_FI_FLAG_LOCK);
        tt.spot = spot;
        tt.n++;
        // One image in several thousand shows a spot where there is only noise. Believe it when the image before
        // had one near it.
        const bool again = tt.candidate && hypot(spot.x - tt.last_x, spot.y - tt.last_y) < 40.0;
        tt.candidate = spot.found;
        tt.last_x = spot.x;
        tt.last_y = spot.y;
        if (spot.found && again){
            move[k].x = target.x - spot.x;
            move[k].y = target.y - spot.y;
            deputies[k]->current_pos.x = spot.x;
            deputies[k]->current_pos.y = spot.y;
            deputies[k]->diff_pos = move[k];
            tt.n_found++;
            tt.sum2 += move[k].x*move[k].x + move[k].y*move[k].y;
            tt.last_found = now;
            tt.centred = false;
            any = true;
        } else if (!tt.centred && std::chrono::duration<double>(now - tt.last_found).count() > GLOB_FI_RECENTRE_S){
            recentre |= tt.bit;
        }
        pthread_mutex_unlock(&GLOB_FI_FLAG_LOCK);
    }
    if (any) sendFromCamera("CA.receiveRelativeTipTiltPos", move[0], move[1], GLOB_FI_SERVO_GAIN);
    if (recentre && sendFromCamera("CA.centreTipTilt", recentre)){
        for (auto &tt : GLOB_FI_TT) if (recentre & tt.bit){
            tt.centred = true;
            cout << "Tip/tilt servo: no star from " << tt.name << " for " << GLOB_FI_RECENTRE_S << " s: piezos back to the middle" << endl;
        }
    }
}

/*
Coarse centroiding: the brightest place in a large window around the middle of each deputy's field. It
always finds one, also without a star.
*/
static void coarseCentroids(cv::Mat &img){
    const cv::Point2i offset(GLOB_CONFIG_PARAMS.offsetX, GLOB_CONFIG_PARAMS.offsetY);
    injection_centroids* const deputies[2] = {&GLOB_FI_DEXTRA_CENTROIDS, &GLOB_FI_SINISTRA_CENTROIDS};
    const centroid_settings &c = GLOB_FI_COARSE_SETTINGS;
    pthread_mutex_lock(&GLOB_FI_FLAG_LOCK);
    const int set_target = GLOB_FI_SET_TARGET_FLAG;
    const cv::Point2i centres[2] = {cv::Point2i(deputies[0]->centre.x, deputies[0]->centre.y) - offset,
                                    cv::Point2i(deputies[1]->centre.x, deputies[1]->centre.y) - offset};
    pthread_mutex_unlock(&GLOB_FI_FLAG_LOCK);
    for (int k = 0; k < 2; k++){
        // Fix 2026-12-16: a window that sticks out of the image threw an exception, which closed the camera
        const cv::Rect window(centres[k].x - c.window_size/2, centres[k].y - c.window_size/2, c.window_size, c.window_size);
        if ((window & cv::Rect(0, 0, img.cols, img.rows)) != window) continue;
        const cv::Point2d p = centroid_funcs::windowCentroidWCOG(img, c.interp_size, c.gaussian_radius, centres[k],
                                        c.window_size, c.weights, c.gain) + cv::Point2d(offset);
        pthread_mutex_lock(&GLOB_FI_FLAG_LOCK);
        deputies[k]->current_pos.x = p.x;
        deputies[k]->current_pos.y = p.y;
        if (set_target) deputies[k]->target_pos = deputies[k]->current_pos; // Set a new target position!
        deputies[k]->diff_pos.x = deputies[k]->target_pos.x - p.x;
        deputies[k]->diff_pos.y = deputies[k]->target_pos.y - p.y;
        pthread_mutex_unlock(&GLOB_FI_FLAG_LOCK);
    }
    if (set_target) GLOB_FI_SET_TARGET_FLAG = 0;
}

// 2026-12-16: once a second, close the sums of the tip/tilt servo and print one line (was 12 lines every 10 images)
static void everySecond(int flag){
    static auto since = std::chrono::steady_clock::now();
    static int images = 0;
    images++;
    const double seconds = std::chrono::duration<double>(std::chrono::steady_clock::now() - since).count();
    if (seconds < 1.0) return;
    char stamp[16];
    const time_t now = time(nullptr);
    strftime(stamp, sizeof(stamp), "%H:%M:%S", localtime(&now));
    string line = fmt::format("{} {:.0f} images/s", stamp, images/seconds);
    pthread_mutex_lock(&GLOB_FI_FLAG_LOCK);
    GLOB_FI_FPS = images/seconds;
    for (auto &tt : GLOB_FI_TT){
        tt.found = tt.n ? double(tt.n_found)/tt.n : 0.0;
        tt.rms = tt.n_found ? sqrt(tt.sum2/tt.n_found) : 0.0;
        tt.limit = tt.n ? std::min(1.0, double(tt.n_limit)/tt.n) : 0.0;
        tt.n = tt.n_found = tt.n_limit = 0;
        tt.sum2 = 0;
        if (flag & tt.bit) line += fmt::format("; {} T/T: star in {:.0f} %, {:.1f} px from the target, piezos {:.0f} {:.0f} V{}", tt.name,
                                               100*tt.found, tt.rms, tt.volts[0], tt.volts[1], tt.found > 0 ? "" : " (" + tt.spot.why + ")");
    }
    if (!flag) line += fmt::format("; brightest at D ({:.1f}, {:.1f}) S ({:.1f}, {:.1f})", GLOB_FI_DEXTRA_CENTROIDS.current_pos.x, GLOB_FI_DEXTRA_CENTROIDS.current_pos.y,
                                   GLOB_FI_SINISTRA_CENTROIDS.current_pos.x, GLOB_FI_SINISTRA_CENTROIDS.current_pos.y);
    pthread_mutex_unlock(&GLOB_FI_FLAG_LOCK);
    if (flag || GLOB_FI_ENABLECENTROID_FLAG) cout << line << endl;
    images = 0;
    since = std::chrono::steady_clock::now();
}

/*
Callback function to do do centroiding!
Inputs:
    data - array of the raw camera data
Output:
    return 1 if error
*/
int FibreInjectionCallback (unsigned short* data){
    const int flag = GLOB_FI_TIPTILTSERVO_FLAG;
    // Fix 2026-12-16: the servo runs whether or not centroiding is enabled, and no OpenCV error gets out
    // of here (it would close the connection to the camera)
    if (flag > 0 || GLOB_FI_ENABLECENTROID_FLAG){
        try {
            cv::Mat img (GLOB_IMSIZE/GLOB_WIDTH, GLOB_WIDTH, CV_16U, data);
            if (flag > 0) tipTiltStep(img, flag);
            else coarseCentroids(img);
        } catch (const std::exception &e) {
            static time_t last = 0;
            if (time(nullptr) - last > 5) cout << "Image processing failed: " << e.what() << endl;
            last = time(nullptr);
        }
    }
    everySecond(flag);
    return 0;
}


// FLIR Camera Server
struct FiberInjection: FLIRCameraServer{

    FiberInjection() : FLIRCameraServer(FibreInjectionCallback){

        // Set up client parameters
        toml::table config = toml::parse_file(GLOB_CONFIGFILE);
        // Retrieve port and IP
        std::string CA_port = config["FibreInjection"]["CA_port"].value_or("4100");
        std::string IP = config["IP"].value_or("192.168.1.3");

        // Turn into a TCPString
        std::string CA_TCP = "tcp://" + IP + ":" + CA_port;
        
        // 2026-12-16: the chief aux server answers within a millisecond, unless it is homing its stage.
        // The camera must not wait for that.
        CA_SOCKET = new commander::client::Socket(CA_TCP, 200);
        CA_CMD_SOCKET = new commander::client::Socket(CA_TCP, 1000);

        // Set up initial positions
        GLOB_FI_DEXTRA_CENTROIDS.target_pos.x = config["FibreInjection"]["Dextra"]["target_x"].value_or(720.0);
        GLOB_FI_DEXTRA_CENTROIDS.target_pos.y = config["FibreInjection"]["Dextra"]["target_y"].value_or(420.0);
        
        GLOB_FI_SINISTRA_CENTROIDS.target_pos.x = config["FibreInjection"]["Sinistra"]["target_x"].value_or(720.0);
        GLOB_FI_SINISTRA_CENTROIDS.target_pos.y = config["FibreInjection"]["Sinistra"]["target_y"].value_or(420.0);

        GLOB_FI_DEXTRA_CENTROIDS.centre.x = config["FibreInjection"]["Dextra"]["centre_x"].value_or(720.0);
        GLOB_FI_DEXTRA_CENTROIDS.centre.y = config["FibreInjection"]["Dextra"]["centre_y"].value_or(420.0);
        
        GLOB_FI_SINISTRA_CENTROIDS.centre.x = config["FibreInjection"]["Sinistra"]["centre_x"].value_or(720.0);
        GLOB_FI_SINISTRA_CENTROIDS.centre.y = config["FibreInjection"]["Sinistra"]["centre_y"].value_or(420.0);

        //Set up centroiding parameters
        GLOB_FI_COARSE_SETTINGS.interp_size = config["FibreInjection"]["CoarseCentroid"]["interp_size"].value_or(9);
        GLOB_FI_COARSE_SETTINGS.gaussian_radius = config["FibreInjection"]["CoarseCentroid"]["gaussian_radius"].value_or(9);
        GLOB_FI_COARSE_SETTINGS.window_size = config["FibreInjection"]["CoarseCentroid"]["window_size"].value_or(250);
        GLOB_FI_COARSE_SETTINGS.gain = config["FibreInjection"]["CoarseCentroid"]["WCOG_gain"].value_or(1.0); // Local fix 2026-12-08: double default (gain is now a double)
        double sigma = config["FibreInjection"]["CoarseCentroid"]["WCOG_sigma"].value_or(4);
        GLOB_FI_COARSE_SETTINGS.weights = centroid_funcs::weightFunction(GLOB_FI_COARSE_SETTINGS.interp_size, sigma);

        GLOB_FI_FINE_SETTINGS.interp_size = config["FibreInjection"]["FineCentroid"]["interp_size"].value_or(9);
        GLOB_FI_FINE_SETTINGS.gaussian_radius = config["FibreInjection"]["FineCentroid"]["gaussian_radius"].value_or(9);
        GLOB_FI_FINE_SETTINGS.window_size = config["FibreInjection"]["FineCentroid"]["window_size"].value_or(100);
        GLOB_FI_FINE_SETTINGS.gain = config["FibreInjection"]["FineCentroid"]["WCOG_gain"].value_or(1.0); // Local fix 2026-12-08: double default (gain is now a double)
        sigma = config["FibreInjection"]["FineCentroid"]["WCOG_sigma"].value_or(4);
        GLOB_FI_FINE_SETTINGS.weights = centroid_funcs::weightFunction(GLOB_FI_FINE_SETTINGS.interp_size, sigma);

        // 2026-12-16: tip/tilt servo
        auto tt = config["FibreInjection"]["TipTilt"];
        GLOB_FI_WINDOW_SINGLE = tt["window_size_single"].value_or(200);
        GLOB_FI_RECENTRE_S = tt["recentre_after_s"].value_or(3.0);
        GLOB_FI_LOCKED_PX = tt["locked_px"].value_or(3.0);
        GLOB_FI_SPOT.snr_min = tt["snr_min"].value_or(8.0);
        GLOB_FI_SPOT.sigma_min = tt["sigma_min"].value_or(0.7);
        GLOB_FI_SPOT.sigma_max = tt["sigma_max"].value_or(7.0);

        GLOB_FI_SERVO_GAIN = config["FibreInjection"]["servo_gain"].value_or(0.1);

    }

    ~FiberInjection(){
        delete CA_SOCKET;
        delete CA_CMD_SOCKET;
    }

    /*
    Function to get the differential position of one of the deputies
    Inputs:
        index - 1 for Dextra, 2 for Sinistra
    Output:
        returns differential centroid
    */
    centroid getDiffPosition(int index){
        centroid dpos;
        pthread_mutex_lock(&GLOB_FI_FLAG_LOCK);
        if (index == 1){
            dpos = GLOB_FI_DEXTRA_CENTROIDS.diff_pos;
        } else if (index == 2){
            dpos = GLOB_FI_SINISTRA_CENTROIDS.diff_pos;
        } else {
            cout << "BAD INDEX" << endl;
            dpos.x = 0.0;
            dpos.y = 0.0;
        }
        pthread_mutex_unlock(&GLOB_FI_FLAG_LOCK);
        return dpos;
    }

    /*
    Function to get the target position of one of the deputies
    Inputs:
        index - 1 for Dextra, 2 for Sinistra
    Output:
        returns target centroid
    */
    centroid getTargetPosition(int index){
        centroid pos;
        pthread_mutex_lock(&GLOB_FI_FLAG_LOCK);
        if (index == 1){
            pos = GLOB_FI_DEXTRA_CENTROIDS.target_pos;
        } else if (index == 2){
            pos = GLOB_FI_SINISTRA_CENTROIDS.target_pos;
        } else {
            cout << "BAD INDEX" << endl;
            pos.x = 0.0;
            pos.y = 0.0;
        }
        pthread_mutex_unlock(&GLOB_FI_FLAG_LOCK);
        return pos;
    }

    /*
    Function to get the current position of one of the deputies
    Inputs:
        index - 1 for Dextra, 2 for Sinistra
    Output:
        returns current centroid
    */
    centroid getCurrentPosition(int index){
        centroid pos;
        pthread_mutex_lock(&GLOB_FI_FLAG_LOCK);
        if (index == 1){
            pos = GLOB_FI_DEXTRA_CENTROIDS.current_pos;
        } else if (index == 2){
            pos = GLOB_FI_SINISTRA_CENTROIDS.current_pos;
        } else {
            cout << "BAD INDEX" << endl;
            pos.x = 0.0;
            pos.y = 0.0;
        }
        pthread_mutex_unlock(&GLOB_FI_FLAG_LOCK);
        return pos;
    }

    /*
    Function enable centroiding (i.e the coarse version)
    Inputs:
        flag - 0 for off, 1 for on
    Output:
        returns status message
    */
    string enableCentroiding(int flag){
        string ret_msg = "Changing centroiding flag to: " + to_string(flag);
        pthread_mutex_lock(&GLOB_FI_FLAG_LOCK);
        GLOB_FI_ENABLECENTROID_FLAG = flag;
        pthread_mutex_unlock(&GLOB_FI_FLAG_LOCK);
        return ret_msg;
    }

    // 2026-12-16: the camera must be running with these settings; returns "" if the camera took them
    string restart_with(configuration c, int num_frames){
        string ret_msg = this->reconfigure_all(c);
        const bool ok = (ret_msg == "Camera Reconfigured");
        const string start_msg = this->startcam(num_frames, GLOB_COADD);
        cout << ret_msg << ", " << start_msg << endl;
        return ok ? "" : ret_msg;
    }

    // 2026-12-16: piezos to the middle of their range. Returns "" or what went wrong.
    string centre_piezos(int which){
        try {
            storeVolts(CA_CMD_SOCKET->send<json>("CA.centreTipTilt", which));
            return "";
        } catch (const std::exception &e) {
            caFailed(e);
            return string("the piezos could not be moved to the middle: ") + e.what();
        }
    }

    /*
    Function to enable the fine tip/tilt servo loop.
    Rewritten 2026-12-16: needs no FI.enable_centroiding first; puts the piezos in the middle of their range
    before it starts and after it ends; changes the camera's window in one step and puts back the one
    there was (not the one in the config file).
    Inputs:
        flag - 0 for off, 1 for Dextra, 2 for Sinistra, 3 for both
    Outputs:
        returns status message
    */
    string enableTipTiltServo(int flag){
        const int old = GLOB_FI_TIPTILTSERVO_FLAG;
        if (flag < 0 || flag > 3) return "Tip/tilt servo: 0 off, 1 Dextra, 2 Sinistra, 3 both";
        if (flag == old) return "Flag is already set";
        if (GLOB_CAM_STATUS != 2) return "Camera Not Connected or Currently Connecting!";
        if (GLOB_RECONFIGURE != 0 or GLOB_STOPPING != 0) return "Camera Busy!";
        if (flag > 0 && GLOB_RUNNING != 1) return "Camera not running! Start it first.";
        return switchTipTilt(flag, true);
    }

    // run: start the camera again afterwards
    string switchTipTilt(int flag, bool run){
        const int old = GLOB_FI_TIPTILTSERVO_FLAG;
        if (GLOB_RUNNING == 1){
            const string ret_msg = this->stopcam();
            if (GLOB_RUNNING == 1) return ret_msg;
        }
        // Nothing reads images now
        if (old == 0){
            GLOB_FI_BEFORE_TT = this->getparams();
            GLOB_FI_BEFORE_NUMFRAMES = GLOB_NUMFRAMES;
        }
        configuration c = GLOB_FI_BEFORE_TT;
        // Exposure and gain may have been changed since
        const configuration present = this->getparams();
        c.gain = present.gain; c.exptime = present.exptime; c.blacklevel = present.blacklevel;
        c.buffersize = present.buffersize; c.savedir = present.savedir;
        const string piezo_msg = centre_piezos(flag | old);
        if (flag > 0){
            const ROI r = calcROI(flag);
            configuration f = c;
            f.width = r.width; f.height = r.height; f.offsetX = r.offset_x; f.offsetY = r.offset_y;
            for (auto &tt : GLOB_FI_TT){
                tt.last_found = std::chrono::steady_clock::now();
                tt.centred = true;
                tt.spot = Spot();
                tt.candidate = false;
                tt.found = 0;
            }
            GLOB_FI_TIPTILTSERVO_FLAG = flag;
            // never save the images of the servo: 200 files a second
            const string problem = restart_with(f, 0);
            if (problem != ""){
                this->stopcam();
                GLOB_FI_TIPTILTSERVO_FLAG = 0;
                restart_with(c, GLOB_FI_BEFORE_NUMFRAMES);
                return "Tip/tilt servo NOT started: " + problem;
            }
            return fmt::format("Tip/tilt servo on for {}, camera window {}x{} at ({}, {}){}", flag == 3 ? "both deputies" : GLOB_FI_TT[flag-1].name,
                               r.width, r.height, r.offset_x, r.offset_y, piezo_msg == "" ? "" : ". WARNING: " + piezo_msg);
        }
        GLOB_FI_TIPTILTSERVO_FLAG = 0;
        string problem;
        if (run) problem = restart_with(c, GLOB_FI_BEFORE_NUMFRAMES);
        else if ((problem = this->reconfigure_all(c)) == "Camera Reconfigured") problem = "";
        return "Tip/tilt servo off" + (problem == "" ? string("") : ". WARNING: the camera window was not restored: " + problem)
               + (piezo_msg == "" ? string("") : ". WARNING: " + piezo_msg);
    }

    // Fix 2026-12-16: Stop Camera and Disconnect left the servo flag on, so the servo went on by itself when
    // the camera was started again, and the buttons of the GUI said it was off.
    string stopcam_and_servo(){
        if (GLOB_FI_TIPTILTSERVO_FLAG == 0 || GLOB_CAM_STATUS != 2) return this->stopcam();
        return "Stopping Camera Exposures. " + switchTipTilt(0, false);
    }

    string disconnectcam_and_servo(){
        if (GLOB_FI_TIPTILTSERVO_FLAG > 0 && GLOB_CAM_STATUS == 2) switchTipTilt(0, false);
        return this->disconnectcam();
    }

    string connectcam_without_servo(){
        if (GLOB_CAM_STATUS == 0) GLOB_FI_TIPTILTSERVO_FLAG = 0; // the camera was lost while the servo was on
        return this->connectcam();
    }

    /*
    2026-12-16: how the tip/tilt servo is doing. found, rms_px and at_limit are over the last second.
    */
    json tipTiltStatus(){
        pthread_mutex_lock(&GLOB_FI_FLAG_LOCK);
        const int flag = GLOB_FI_TIPTILTSERVO_FLAG;
        const bool running = (GLOB_RUNNING == 1);
        json j = {{"flag", flag}, {"running", running}, {"fps", running ? GLOB_FI_FPS : 0.0}, {"gain", GLOB_FI_SERVO_GAIN}, {"chief_aux_error", GLOB_FI_CA_ERROR}};
        for (auto &tt : GLOB_FI_TT){
            const bool on = running && (flag & tt.bit);
            j[tt.name] = {{"on", on}, {"locked", on && tt.found >= 0.9 && tt.rms < GLOB_FI_LOCKED_PX && GLOB_FI_CA_ERROR == ""},
                          {"found", on ? tt.found : 0.0}, {"rms_px", tt.rms}, {"at_limit", on ? tt.limit : 0.0},
                          {"x", tt.spot.x}, {"y", tt.spot.y}, {"snr", tt.spot.snr}, {"sigma_px", tt.spot.sigma}, {"why", tt.spot.why},
                          {"volts", {tt.volts[0], tt.volts[1]}}};
        }
        pthread_mutex_unlock(&GLOB_FI_FLAG_LOCK);
        return j;
    }

    /*
    Function to set a new target position
    */
    string setTargetPosition(){
        string ret_msg;
        if (GLOB_FI_SET_TARGET_FLAG){
            ret_msg = "Target flag already set";
        } else if (GLOB_FI_TIPTILTSERVO_FLAG > 0){
            ret_msg = "Can't set target when tip/tilt servo is running";
        } else {
            pthread_mutex_lock(&GLOB_FI_FLAG_LOCK);
            GLOB_FI_SET_TARGET_FLAG = 1;
            pthread_mutex_unlock(&GLOB_FI_FLAG_LOCK);
            ret_msg = "Target flag set";
        }
        return ret_msg;
    }
    
    /*
    2026-12-17: put the target of one deputy on a given pixel, also while the tip/tilt servo runs (it then moves
    the star there). Used by the search for the fibre's exact pixel (servers/fi_search/fibre_scan.py). Only until
    the server is restarted: the config file is not changed.
    Inputs:
        index - 1 for Dextra, 2 for Sinistra
        x, y - full-sensor pixels
    Output:
        returns status message
    */
    string setTargetTo(int index, double x, double y){
        if (index != 1 && index != 2) return "Target NOT changed: index must be 1 (Dextra) or 2 (Sinistra)";
        if (GLOB_WIDTH_MAX <= 0) return "Target NOT changed: connect the camera first"; // the size of the sensor is not known yet
        if (!(x >= 20.0 && x <= GLOB_WIDTH_MAX - 20.0 && y >= 20.0 && y <= GLOB_HEIGHT_MAX - 20.0))
            return "Target NOT changed: not on the sensor";
        injection_centroids &c = (index == 1) ? GLOB_FI_DEXTRA_CENTROIDS : GLOB_FI_SINISTRA_CENTROIDS;
        pthread_mutex_lock(&GLOB_FI_FLAG_LOCK);
        const centroid old = c.target_pos;
        // The servo reads a window around the target it was switched on with: stay well inside it
        const bool servo = (GLOB_FI_TIPTILTSERVO_FLAG & index) != 0;
        const double margin = 30.0;
        const bool inside = x - GLOB_CONFIG_PARAMS.offsetX > margin && y - GLOB_CONFIG_PARAMS.offsetY > margin
                         && GLOB_CONFIG_PARAMS.offsetX + GLOB_CONFIG_PARAMS.width - x > margin
                         && GLOB_CONFIG_PARAMS.offsetY + GLOB_CONFIG_PARAMS.height - y > margin;
        if (!servo || inside){
            c.target_pos.x = x;
            c.target_pos.y = y;
        }
        pthread_mutex_unlock(&GLOB_FI_FLAG_LOCK);
        if (servo && !inside) return "Target NOT changed: too close to the edge of the camera window while the tip/tilt servo is on";
        return fmt::format("Target of {} at ({:.2f}, {:.2f}), was ({:.2f}, {:.2f})", GLOB_FI_TT[index-1].name, x, y, old.x, old.y);
    }

    /*
    Function to set a new servo gain on the fly
    Inputs:
        gain - servo gain
    Outputs:
        returns status message
    */
    string setGain(double gain){
        string ret_msg;
        pthread_mutex_lock(&GLOB_FI_FLAG_LOCK);
        GLOB_FI_SERVO_GAIN = gain;
        pthread_mutex_unlock(&GLOB_FI_FLAG_LOCK);
        ret_msg = "Set servo gain to " + to_string(gain);
        return ret_msg;
    }

};

// Register as commander server
COMMANDER_REGISTER(m)
{
    m.instance<FiberInjection>("FI")
        // To insterface a class method, you can use the `def` method.
        .def("status", &FiberInjection::status, "Camera Status")
        .def("connect", &FiberInjection::connectcam_without_servo, "Connect the camera")
        .def("disconnect", &FiberInjection::disconnectcam_and_servo, "Disconnect the camera")
        .def("start", &FiberInjection::startcam, "Start exposures [number of frames, coadd flag]")
        .def("stop", &FiberInjection::stopcam_and_servo, "Stop exposures (and the tip/tilt servo)")
        .def("getlatestfilename", &FiberInjection::getlatestfilename, "Get the latest image filename")
        .def("getlatestimage", &FiberInjection::getlatestimage, "Get the latest image data [compression parameter, binning flag]")
        .def("reconfigure_all", &FiberInjection::reconfigure_all, "Reconfigure all parameters [configuration struct as a json]")
        .def("reconfigure_gain", &FiberInjection::reconfigure_gain, "Reconfigure the gain [gain]")
        .def("reconfigure_exptime", &FiberInjection::reconfigure_exptime, "Reconfigure the exposure time [exptime in us]")
        .def("reconfigure_width", &FiberInjection::reconfigure_width, "Reconfigure the width [width in px]")
        .def("reconfigure_height", &FiberInjection::reconfigure_height, "Reconfigure the height [height in px]")
        .def("reconfigure_offsetX", &FiberInjection::reconfigure_offsetX, "Reconfigure the X offset [xoffset in px]")
        .def("reconfigure_offsetY", &FiberInjection::reconfigure_offsetY, "Reconfigure the Y offset [yoffset in px]")
        .def("reconfigure_blacklevel", &FiberInjection::reconfigure_blacklevel, "Reconfigure the black level [black_level]")
        .def("reconfigure_buffersize", &FiberInjection::reconfigure_buffersize, "Reconfigure the buffer size [buffer size in frames]")
        .def("reconfigure_savedir", &FiberInjection::reconfigure_savedir, "Reconfigure the save directory [save directory as a string]")
        .def("getparams", &FiberInjection::getparams, "Get all parameters")
        .def("resetUSBPort", &FiberInjection::resetUSBPort, "Reset the USB port on the HUB [string HUB name, string port number]")
        .def("get_diff_position", &FiberInjection::getDiffPosition, "Get differential position [index (1 for Dextra, 2 for Sinistra)]")
        .def("get_target_position", &FiberInjection::getTargetPosition, "Get target position  [index (1 for Dextra, 2 for Sinistra)]")
        .def("set_target_position", &FiberInjection::setTargetPosition, "Set target position (when centroid running with corner cubes)")
        .def("set_target", &FiberInjection::setTargetTo, "Set the target pixel of one deputy [index (1 for Dextra, 2 for Sinistra), x, y]")
        .def("set_gain", &FiberInjection::setGain, "Set servo gain [gain]")
        .def("get_current_position", &FiberInjection::getCurrentPosition, "Get current position [index (1 for Dextra, 2 for Sinistra)]")
        .def("enable_centroiding", &FiberInjection::enableCentroiding, "Enable centroiding [flag]")
        .def("enable_tiptiltservo", &FiberInjection::enableTipTiltServo, "Enable tip/tilt servo loop [0 off, 1 Dextra, 2 Sinistra, 3 both]")
        .def("tiptilt_status", &FiberInjection::tipTiltStatus, "How the tip/tilt servo is doing");
}
