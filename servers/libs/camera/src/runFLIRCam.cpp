#include <iostream>
#include <string>
#include <fstream>
#include <fmt/core.h>
#include <unistd.h>
#include <stdexcept>
#include <dirent.h>
#include <cstdlib>
#include <cstdio>
#include <cctype>
#include <ctime>
#include "FLIRCamera.h"
#include "Spinnaker.h"
#include "toml.hpp"
#include <pthread.h>
#include "runFLIRCam.h"
#include "globals.h"

using namespace Spinnaker;
using namespace std;

/* Program to run the camera based on a configuration file
   given to it in "toml" format. It will take a certain number
   of frames, during which it will apply a function "CallbackFunc"
   on each image as they are acquired. It then saves all of the image
   data into a FITS file (the specifications of which are in the
   configuration file.
*/


/* A function that can be used to perform real time data analysis on a frame (eg Fringe Tracking)
   INPUTS:
      data - raw image data of a single frame
   Returns 0 on regular exit, 1 if the stopping flag is set
*/
int CallbackFunc (unsigned short* data){

	if (GLOB_STOPPING==1){
		
		pthread_mutex_lock(&GLOB_FLAG_LOCK);
    	GLOB_STOPPING = 0;
		pthread_mutex_unlock(&GLOB_FLAG_LOCK);
		
		return 1;
	
	}

    if (GLOB_CALLBACK(data)){
        cerr << "Callback function error. Stopping Camera" << endl;
        pthread_mutex_lock(&GLOB_FLAG_LOCK);
    	GLOB_STOPPING = 0;
		pthread_mutex_unlock(&GLOB_FLAG_LOCK);
		return 1;
        }

    return 0;
}


/* Function to reconfigure all parameters
    INPUTS:
       c - configuration (json) structure with all the values
       Fcam - FLIRCamera class 
*/
void reconfigure(configuration c, FLIRCamera& Fcam){

	Fcam.ReconfigureAll(c.gain, c.exptime, c.width, c.height, c.offsetX, c.offsetY, c.blacklevel, c.buffersize, c.savedir);
	
	return;
}


/* Local fix 2026-12-07: after any error in this thread, say the camera is disconnected and
   clear the run flags, so that the server's connect/stop/disconnect replies don't wait forever. */
static void mark_disconnected(){
    pthread_mutex_lock(&GLOB_FLAG_LOCK);
    GLOB_CAM_STATUS = CAM_DISCONNECTED;
    GLOB_RUNNING = 0;
    GLOB_STOPPING = 0;
    GLOB_RECONFIGURE = 0;
    pthread_mutex_unlock(&GLOB_FLAG_LOCK);
}

/* Local fix 2026-12-07 (evening): the kernel's device number of the USB device with this serial
   number, or -1 if it is not on the bus. The number changes every time a device is plugged in or
   powered up, so "same number as when we connected" means "the very same camera is still there".
   cam_ID is e.g. "USB\VID_1E10&SRL_20031596"; the serial number is what follows "SRL_". */
static int usb_devnum_of(const string &cam_ID){
    string serial = cam_ID;
    size_t at = cam_ID.find("SRL_");
    if (at != string::npos) serial = cam_ID.substr(at + 4);
    DIR *dir = opendir("/sys/bus/usb/devices");
    if (dir == NULL) return -1;
    int devnum = -1;
    struct dirent *entry;
    while ((entry = readdir(dir)) != NULL){
        string base = string("/sys/bus/usb/devices/") + entry->d_name;
        ifstream serial_file(base + "/serial");
        string found;
        if (serial_file && getline(serial_file, found) && found == serial){
            ifstream devnum_file(base + "/devnum");
            if (devnum_file) devnum_file >> devnum;
            break;
        }
    }
    closedir(dir);
    return devnum;
}

/* Local fix 2026-12-07 (evening): last resort when a camera that is still on the USB bus cannot be
   made to deliver frames again. Measured on Navis: when a second process tried to open the Dextra
   coarse metrology camera, the Sinistra camera on the same hub stopped delivering frames; restarting
   the acquisition, re-initialising the camera and even Disconnect + Connect did not bring it back
   ("Camera ... not found, but others are"). Only switching the power of its USB port off and on did.
   The camera thread now does that by itself, connects again, puts the settings back and carries on.

   Which port to switch comes from flush_FLIR.sh, which starts the server and exports
   PYXIS_YKUSH_SERIAL and PYXIS_YKUSH_PORT. Without them (or if no such hub is attached) nothing
   is switched and the behaviour is as before. sudo is never used here. */
struct CamRecovery {
    bool can_power_cycle = false; // is there a YKUSH port for this camera?
    bool want = false;            // the camera loop asks for a power cycle
    bool resume = false;          // we are reconnecting after a power cycle
    bool connected = false;       // the last connection attempt got as far as "connected"
    string cam_ID;                // e.g. "USB\VID_1E10&SRL_20031596"
    configuration params;         // camera settings to put back
};

static string shell_output(const string &cmd){
    string out;
    FILE *pipe = popen(cmd.c_str(), "r");
    if (pipe == NULL) return out;
    char buf[256];
    while (fgets(buf, sizeof(buf), pipe) != NULL) out += buf;
    pclose(pipe);
    return out;
}

// The start of the ykushcmd command line for this server's own hub, or "" if there is none.
// The lock file is the one flush_FLIR.sh uses: ykushcmd cannot open one board twice at a time.
static string ykush_command(string &port){
    const char *s = getenv("PYXIS_YKUSH_SERIAL");
    const char *p = getenv("PYXIS_YKUSH_PORT");
    if (s == NULL || p == NULL) return "";
    string serial = s;
    port = p;
    if (serial.empty() || port.empty()) return "";
    for (char ch : serial) if (!isalnum((unsigned char)ch)) return "";
    for (char ch : port) if (!isdigit((unsigned char)ch)) return "";
    string board = (serial.size() > 1 && serial[1] == '3') ? "ykush3" : "ykush";
    string base = "flock /tmp/pyxis_ykush_$(id -u).lock ykushcmd " + board;
    if (shell_output(base + " -l 2>&1").find(serial) == string::npos) return "";
    return base + " -s " + serial;
}

static bool power_cycle_own_port(const string &cam_ID){
    static bool wrong_port = false;
    string port;
    string base = ykush_command(port);
    if (base.empty() || wrong_port) return false;
    cout << "Switching the camera's USB power off and on (" << base.substr(base.find("ykushcmd")) << ", port " << port << ")" << endl;
    string out = shell_output(base + " -d " + port + " 2>&1");
    if (out.find("Unable to open") != string::npos || out.find("cannot claim") != string::npos){
        cout << "The USB hub could not be switched: " << out << endl;
        return false;
    }
    // The camera must now disappear from the USB bus. If it does not, the port number is not this
    // camera's: put the power back and never try again.
    for (int i = 0; i < 10 && usb_devnum_of(cam_ID) >= 0; i++) usleep(500000);
    bool gone = (usb_devnum_of(cam_ID) < 0);
    sleep(1);
    shell_output(base + " -u " + port + " 2>&1");
    if (!gone){
        cout << "The camera stayed on the USB bus with port " << port << " off: PYXIS_YKUSH_PORT is not this camera's port. Not trying again." << endl;
        wrong_port = true;
        return false;
    }
    for (int i = 0; i < 30 && usb_devnum_of(cam_ID) < 0; i++) usleep(500000);
    if (usb_devnum_of(cam_ID) < 0){
        cout << "The camera did not come back on the USB bus within 15 s" << endl;
        return false;
    }
    // Let the camera finish starting up: connecting to it earlier fails, and disturbs the other
    // cameras on the same hub (measured on Navis).
    sleep(4);
    return true;
}

/* One connection to the camera: from Connect until Disconnect or an error. Returns with the
   camera and Spinnaker released. If rec.want is set on return, the caller should power-cycle. */
static void run_cam_once(CamRecovery &rec) {
	
	// Cam status of 1 indicates camera is starting up
	pthread_mutex_lock(&GLOB_FLAG_LOCK);
    GLOB_CAM_STATUS = CAM_CONNECTING; //!!! This should have been set outside this function, but just in case...
    string config_file = GLOB_CONFIGFILE;
	pthread_mutex_unlock(&GLOB_FLAG_LOCK);
	
	cout << GLOB_CONFIGFILE << endl;
	
    // Print application build information
    cout << "Application build date: " << __DATE__ << " " << __TIME__ << endl << endl;

    // Check whether config file is readable/exists
    if (access(config_file.c_str(), R_OK) == -1) {
        cerr << "Config file is not readable" << endl;
        return;
    }

    // Parse the configuration file
    toml::table config;
    try {
        config = toml::parse_file(config_file);
    } catch (const std::exception &e) {
        cerr << "Config file could not be parsed: " << e.what() << endl;
        return;
    }

    // Local fix 2026-12-07: everything that talks to Spinnaker is inside try/catch. An uncaught
    // Spinnaker exception in this thread used to terminate the whole server process.
    SystemPtr system;
    CameraList cam_list;
    try {
        cout << "Getting system" << endl;
        // Retrieve singleton reference to system object
        system = System::GetInstance();

        // Print out current library version
        const LibraryVersion spinnaker_library_version = system->GetLibraryVersion();
        cout << "Spinnaker library version: " << spinnaker_library_version.major << "." << spinnaker_library_version.minor
             << "." << spinnaker_library_version.type << "." << spinnaker_library_version.build << endl
             << endl;

        // Retrieve list of cameras from the system
        cam_list = system->GetCameras();

        // Are cameras connected?
        if(cam_list.GetSize() == 0) {
            cerr << "No camera connected" << endl;
        } else if (config.get("FLIRcamera") == nullptr || config.get("FLIRcamera")->as_table() == nullptr) {
            cerr << "No [FLIRcamera] table in the config file" << endl;
        } else {
            // Get the settings for the particular camera
            toml::table cam_config = *config.get("FLIRcamera")->as_table();
            string serialNum = cam_config["cam_ID"].value_or("00000000");
            rec.cam_ID = serialNum;
            int sleeptime = cam_config["sleep_time"].value_or(1000000);

            // Initialise FLIRCamera instance from the serial number
            Spinnaker::CameraPtr pCam = cam_list.GetByDeviceID(serialNum);
            if (pCam == nullptr){
                // See if three are any cameras seen by GetCameras()
                cerr << "Camera with serial number " << serialNum << " not found, but others are." << endl;
                // Print the serial numbers of the cameras found
                for (unsigned int i = 0; i < cam_list.GetSize(); i++) {
                    Spinnaker::CameraPtr cam = cam_list.GetByIndex(i);
                    cout << "Camera " << i << ": " << cam->GetDeviceID() << endl;
                }
                cerr << "Please check the serial number in the configuration file." << endl;
            } else {
                cout << "Camera found" << endl;
                FLIRCamera Fcam (pCam, cam_config);
                bool initialised = false;
                try {
                    // Setup and start the camera
                    Fcam.InitCamera();
                    initialised = true;
                    // Local fix 2026-12-07 (evening): remember which USB device this is (see usb_devnum_of)
                    const int devnum_at_connect = usb_devnum_of(serialNum);

                    // Local fix 2026-12-07 (evening): back after a USB power cycle (see CamRecovery)
                    if (rec.resume){
                        cout << "Camera is back after the USB power cycle: putting its settings back and starting again" << endl;
                        reconfigure(rec.params, Fcam);
                        pthread_mutex_lock(&GLOB_FLAG_LOCK);
                        GLOB_CONFIG_PARAMS = rec.params;
                        GLOB_RUNNING = 1;
                        pthread_mutex_unlock(&GLOB_FLAG_LOCK);
                        rec.resume = false;
                    }
                    rec.connected = true;

                    // Cam status of 2 indicates camera is waiting   
                    pthread_mutex_lock(&GLOB_FLAG_LOCK);
                    GLOB_CAM_STATUS = CAM_CONNECTED;
                    pthread_mutex_unlock(&GLOB_FLAG_LOCK);
                    
                    cout << "Beginning Loop" << endl;
                    // Run a waiting loop as long as the camera remains "waiting"
                    while (GLOB_CAM_STATUS==CAM_CONNECTED){
                    
                        // Check if camera needs reconfiguring
                        if(GLOB_RECONFIGURE==1){
                            reconfigure(GLOB_CONFIG_PARAMS,Fcam);
                            
                            pthread_mutex_lock(&GLOB_FLAG_LOCK);
                            GLOB_RECONFIGURE=0;
                            pthread_mutex_unlock(&GLOB_FLAG_LOCK);
                        }
                    
                        // Check if camera needs to start acquisition
                        if(GLOB_RUNNING==1){

                            int finish = 0;
                            
                            // How many frames to take?
                            pthread_mutex_lock(&GLOB_FLAG_LOCK);
                            unsigned long num_frames = GLOB_NUMFRAMES;
                            pthread_mutex_unlock(&GLOB_FLAG_LOCK);
                            
                            int SAVE_FLAG = 1;
                            
                            // No saving if num_frames = 0; continuous acquisition
                            if(num_frames == 0){
                                SAVE_FLAG = 0;
                                num_frames = 10000000;
                            };

                            unsigned long buffer_no = 0;
                            unsigned long save_no = 0;

                            // Allocate memory for the image data (given by size of image and buffer size), and mutex array
                            // Local fix 2026-12-08: allocated and published in one place (see globals.h), so that
                            // getlatestimage never sees a half-built or freed buffer; a failed malloc stops the run
                            // with a message instead of crashing on the first frame.
                            if (!GLOB_AllocImageBuffer(Fcam.imsize, Fcam.buffer_size)){
                                cerr << "ERROR: could not allocate the image buffer (" << Fcam.buffer_size << " frames of "
                                     << Fcam.imsize << " pixels). Not starting; reduce the buffer size or the window." << endl;
                                pthread_mutex_lock(&GLOB_FLAG_LOCK);
                                GLOB_RUNNING = 0;
                                GLOB_STOPPING = 0;
                                pthread_mutex_unlock(&GLOB_FLAG_LOCK);
                                usleep(sleeptime);
                                continue;
                            }

                            // Local fix 2026-12-07 (evening): see the "finish == 3" branch below
                            int reinits_in_a_row = 0;
                            int errors_in_a_row = 0;
                            bool give_up = false;
                            bool camera_lost = false;
                            bool power_cycle = false;

                            while (finish == 0){
                            
                                // Acquire the images, saving them to GLOB_IMG_ARRAY, and call "CallbackFunc"
                                // after each image is retrieved. CallbackFunc to return 1 when exiting!
                                finish = Fcam.GrabFrames(num_frames, buffer_no, CallbackFunc);

                                // Local fix 2026-12-07 (evening): 4 means Spinnaker reported an error while
                                // grabbing. Two very different things cause that (both measured on Navis):
                                //  a) The camera is gone: USB unplugged or powered off ("Stream is not
                                //     started"). Then the connection must be closed WITHOUT touching the
                                //     camera again (see after the loop): re-initialising it made Spinnaker
                                //     abort the whole server process (boost::lock_error).
                                //  b) The camera is fine, but another camera on the same USB hub was being
                                //     connected while it was still starting up ("Unable to set
                                //     StreamBufferCountMax ..."). This is the multi-camera problem of the TODO
                                //     log. Then waiting a moment and starting again is enough, and closing
                                //     the connection as in a) aborts the process, because the camera is
                                //     still initialised.
                                // The USB bus tells the two apart: in b) the same device is still there.
                                if (finish == 4){
                                    int devnum_now = usb_devnum_of(serialNum);
                                    if (devnum_at_connect < 0 || devnum_now != devnum_at_connect){
                                        cout << "The camera is no longer on the USB bus (device " << devnum_at_connect
                                             << " at connection, " << devnum_now << " now)" << endl;
                                        camera_lost = true;
                                        break;
                                    }
                                    errors_in_a_row++;
                                    if (errors_in_a_row > 5 && rec.can_power_cycle){
                                        power_cycle = true;
                                        break;
                                    }
                                    if (errors_in_a_row > 5){
                                        cout << "Still failing after 5 tries: stopping the acquisition. The camera stays connected; press Start Camera to try again." << endl;
                                        break;
                                    }
                                    cout << "The camera is still on the USB bus: trying again in 2 s (" << errors_in_a_row << " of 5)" << endl;
                                    sleep(2);
                                    if (GLOB_STOPPING == 1 || GLOB_CAM_STATUS != CAM_CONNECTED){
                                        pthread_mutex_lock(&GLOB_FLAG_LOCK);
                                        GLOB_STOPPING = 0;
                                        pthread_mutex_unlock(&GLOB_FLAG_LOCK);
                                        break;
                                    }
                                    finish = 0;
                                    continue;
                                }
                                if (errors_in_a_row > 0) cout << "Camera delivers frames again" << endl;
                                errors_in_a_row = 0;

                                // Local fix 2026-12-07 (evening): 3 means the camera stopped delivering frames
                                // and restarting the acquisition did not help. Re-initialise the camera with its
                                // current settings and carry on, so nobody has to press Stop and Start.
                                if (finish == 3){
                                    // With a USB port to power-cycle, one re-initialisation is tried, then that.
                                    const int max_reinits = rec.can_power_cycle ? 1 : 3;
                                    reinits_in_a_row++;
                                    if (reinits_in_a_row > max_reinits){
                                        give_up = true;
                                        break;
                                    }
                                    cout << "Camera stalled: re-initialising the camera (try " << reinits_in_a_row << " of " << max_reinits << ")" << endl;
                                    Fcam.DeinitCamera();
                                    Fcam.InitCamera();
                                    finish = 0;
                                    continue;
                                }
                                reinits_in_a_row = 0;

                                if (SAVE_FLAG == 1){
                                    // Save the data as a FITS file
                                    cout << "Saving Data" << endl;

                                    string save_no_str = fmt::format("{:04d}", save_no);
                                    Fcam.savefilename = Fcam.savefilename_prefix + "_" + save_no_str;
                                    
                                    Fcam.SaveFITS(num_frames, buffer_no);
                                    
                                    save_no = (save_no + 1) % Fcam.num_savefiles;
                                }
                                
                                // Index of the next available spot in the circular buffer
                                buffer_no = (buffer_no+num_frames)%Fcam.buffer_size;
                            }
                                            
                            // Free the memory
                            pthread_mutex_lock(&GLOB_FLAG_LOCK);
                            GLOB_RUNNING = 0;
                            pthread_mutex_unlock(&GLOB_FLAG_LOCK);
                            
                            GLOB_FreeImageBuffer(); // Local fix 2026-12-08: withdraw under the lock, then free

                            if ((give_up || power_cycle) && rec.can_power_cycle){
                                rec.want = true;
                                rec.params = GLOB_CONFIG_PARAMS;
                                // "Connecting" from here until the camera is back, so that no command gets in between
                                pthread_mutex_lock(&GLOB_FLAG_LOCK);
                                GLOB_CAM_STATUS = CAM_CONNECTING;
                                pthread_mutex_unlock(&GLOB_FLAG_LOCK);
                                throw std::runtime_error("the camera is on the USB bus but does not deliver frames: closing the connection to power-cycle its USB port");
                            }
                            if (give_up) throw std::runtime_error("the camera keeps stalling, also after re-initialising it 3 times: giving up");
                            if (camera_lost){
                                // Do not DeInit a camera that is gone: Spinnaker aborts the process if we do.
                                initialised = false;
                                throw std::runtime_error("the camera was unplugged or lost its power while grabbing. "
                                                         "Connection closed; press Connect to use the camera again.");
                            }
                        
                            // Reset latest file for plate solver to stop solving when not running
                            pthread_mutex_lock(&GLOB_LATEST_FILE_LOCK);
                            GLOB_LATEST_FILE = "CAMERA_NOT_SAVING";
                            pthread_mutex_unlock(&GLOB_LATEST_FILE_LOCK);

                        }
                        
                        usleep(sleeptime); // Sleep to save resources

                    }
                } catch (Spinnaker::Exception &e) {
                    cerr << "Spinnaker error in the camera thread: " << e.what() << endl;
                } catch (const std::exception &e) {
                    cerr << "Error in the camera thread: " << e.what() << endl;
                }
                // Local fix 2026-12-08: an exception in the middle of an acquisition skipped the free above
                GLOB_FreeImageBuffer();
                if (initialised){
                    try {
                        Fcam.DeinitCamera(); // Deinit camera
                    } catch (Spinnaker::Exception &e) {
                        cerr << "Spinnaker error while closing the camera: " << e.what() << endl;
                    }
                }
            }
        }
    } catch (Spinnaker::Exception &e) {
        cerr << "Spinnaker error while connecting: " << e.what() << endl;
    } catch (const std::exception &e) {
        cerr << "Error while connecting: " << e.what() << endl;
    }

    try {
        // Clear camera list before releasing system
        cam_list.Clear();
        // Release system
        if (system.IsValid()) system->ReleaseInstance();
    } catch (Spinnaker::Exception &e) {
        cerr << "Spinnaker error while releasing the system: " << e.what() << endl;
    }
}

/* Main pThread function to run the camera with a separate thread */ 
void *runCam(void*) {
    // Local fix 2026-12-07 (evening): see CamRecovery above
    CamRecovery rec;
    { string port; rec.can_power_cycle = !ykush_command(port).empty(); }
    time_t last_power_cycle = 0;
    int power_cycles = 0;
    int reconnect_tries = 0;
    for (;;){
        rec.want = false;
        rec.connected = false;
        run_cam_once(rec);
        if (rec.want){
            if (time(NULL) - last_power_cycle > 600) power_cycles = 0;
            if (power_cycles >= 2){
                cout << "The USB power was already cycled twice in the last 10 minutes: not trying again. Use Toggle USB Port and Connect." << endl;
                break;
            }
            if (!power_cycle_own_port(rec.cam_ID)) break;
            power_cycles++;
            last_power_cycle = time(NULL);
            reconnect_tries = 0;
            rec.resume = true;
        } else if (rec.resume && !rec.connected && reconnect_tries < 3){
            // The first connection after a power cycle often fails ("not communicating in U3V protocol")
            reconnect_tries++;
            cout << "Connecting after the USB power cycle failed: trying again (" << reconnect_tries << " of 3)" << endl;
            sleep(2);
        } else {
            break;
        }
        pthread_mutex_lock(&GLOB_FLAG_LOCK);
        GLOB_CAM_STATUS = CAM_CONNECTING;
        pthread_mutex_unlock(&GLOB_FLAG_LOCK);
    }
    // Only now say "disconnected": a new connect must not start while this thread still
    // holds the camera. Also ends connectcam()'s wait after a failed connect.
    mark_disconnected();

    pthread_exit(NULL);
}
