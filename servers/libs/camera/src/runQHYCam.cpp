#include <iostream>
#include <string>
#include <fstream>
#include <unistd.h>
#include <ctime>
#include <fmt/core.h>
#include "QHYCamera.h"
#include "qhyccd.h"
#include "toml.hpp"
#include <pthread.h>
#include "runQHYCam.h"
#include "globals.h"

using namespace std;

/* Program to run the camera based on a configuration file
   given to it in "toml" format. It will take a certain number
   of frames, during which it will apply a function "CallbackFunc"
   on each image as they are acquired. It then saves periodically a number 
   of the image data into a FITS file (the specifications of which are 
   in the configuration file.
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
        cerr << "Callback function return. Stopping Camera" << endl;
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
       Qcam - QHYCamera class 
    Returns 0 on success, 1 on error
*/
int reconfigure(configuration c, QHYCamera& Qcam){

	int ret_val = 0;

	ret_val = Qcam.ReconfigureAll(c.gain, c.exptime, c.width, c.height, c.offsetX, c.offsetY, static_cast<int>(c.blacklevel), c.buffersize, c.savedir);
	
	return ret_val;
}

/* Local fix 2026-12-07: every way of failing to connect must set the status back to 0.
   Before, most failures just ended the thread, and connectcam() waited for "connected" forever. */
static void fail_connect(const char *why, bool release_sdk){
    printf("Camera connection failed: %s\n", why);
    if (release_sdk) ReleaseQHYCCDResource();
    pthread_mutex_lock(&GLOB_FLAG_LOCK);
    GLOB_CAM_STATUS = 0;
    pthread_mutex_unlock(&GLOB_FLAG_LOCK);
    pthread_exit(NULL);
}

/* Main pThread function to run the camera with a separate thread */ 
void *runCam(void*) {
	
	// Cam status of 1 indicates camera is starting up
	pthread_mutex_lock(&GLOB_FLAG_LOCK);
    GLOB_CAM_STATUS = 1;
    string config_file = GLOB_CONFIGFILE;
	pthread_mutex_unlock(&GLOB_FLAG_LOCK);
	
	cout << GLOB_CONFIGFILE << endl;
	
    // Print application build information
    cout << "Application build date: " << __DATE__ << " " << __TIME__ << endl << endl;


    // Check whether config file is readable/exists
    if (access(config_file.c_str(), R_OK) == -1) {
        cerr << "Config file is not readable" << endl;
        fail_connect("config file is not readable", false); // (the old code also left the lock locked)
    }

    // Parse the configuration file
    
	//toml::table config;
    toml::table config;
    try {
        config = toml::parse_file(config_file);
    } catch (const std::exception &e) {
        cerr << "Config file could not be parsed: " << e.what() << endl;
        fail_connect("config file could not be parsed", false);
    }

	SDKVersion();

    // Init SDK
  	unsigned int retVal = InitQHYCCDResource();
  	if (QHYCCD_SUCCESS == retVal){
  		printf("SDK resources initialized.\n");
  	}
  	else{
  		printf("Cannot initialize SDK resources, error: %d\n", retVal);
  	    fail_connect("cannot initialize SDK resources", false);
  	}

  	// Scan cameras
  	int camCount = ScanQHYCCD();
  	if (camCount > 0){
  		printf("Number of QHYCCD cameras found: %d \n", camCount);
  	}
  	else{
  		printf("No QHYCCD camera found, please check USB or power.\n");
  		fail_connect("no camera found", true);
  	}

  	//Get first camera
  	bool camFound = false;
  	char camId[32];

    retVal = GetQHYCCDId(0, camId);
    if (QHYCCD_SUCCESS == retVal){
    	printf("Application connected to the following camera from the list: cameraID = %s\n", camId);
    	camFound = true;
    }

    // Return if no camera is found
  	if (!camFound){
    	printf("The detected camera is not QHYCCD or other error.\n");
    	// release sdk resources
    	retVal = ReleaseQHYCCDResource();
    	if (QHYCCD_SUCCESS == retVal){
      		printf("SDK resources released.\n");
    	} else{
      		printf("Cannot release SDK resources, error %d.\n", retVal);
    	}
    	fail_connect("camera ID not read", false);
  	}
    // Open Camera
    qhyccd_handle *pCamHandle = OpenQHYCCD(camId);
    if (pCamHandle != NULL){
        printf("Open QHYCCD success.\n");
    }else {
        printf("Open QHYCCD failure.\n");
        fail_connect("open failed", true);
    }

    // Get the settings for the particular camera
    if (config.get("QHYcamera") == nullptr || config.get("QHYcamera")->as_table() == nullptr){
        CloseQHYCCD(pCamHandle);
        fail_connect("no [QHYcamera] table in the config file", true);
    }
    toml::table cam_config = *config.get("QHYcamera")->as_table();


    // Initialise QHYCamera instance from the first available camera
    QHYCamera Qcam (pCamHandle, cam_config);

	 // Setup and start the camera
    if(Qcam.InitCamera()){
    	printf("Init failed\n");
    	Qcam.DeinitCamera(); // closes the camera handle
    	fail_connect("camera init failed", true);
    }

    // Local fix 2026-12-07 (evening): the camera sometimes comes up with a few columns frozen
    // (see QHYCamera::CountStuckColumns). Check for that here, and if it happened try to cure it:
    // first ask the sensor to re-train its readout phase (the SDK has a call for exactly this
    // camera family), then close and open the camera again, which is what cured it on 2026-12-07.
    for (int attempt = 1; attempt <= 3; attempt++){
        int stuck = Qcam.CountStuckColumns();
#ifdef PYXIS_TEST_STUCK
        // TEST BUILDS ONLY: pretend the first PYXIS_TEST_STUCK checks found stuck columns
        if (attempt <= PYXIS_TEST_STUCK){
            printf("TEST BUILD: pretending that 4 stuck columns were found\n");
            stuck = 4;
            Qcam.stuck_columns = 4;
        }
#endif
        if (stuck <= 0) break;
        if (attempt == 1){
            printf("Stuck columns: asking the sensor to re-train its readout phase.\n");
            QHYCCDSensorPhaseReTrain(Qcam.pCamHandle);
            sleep(1);
        } else if (attempt == 2){
            printf("Stuck columns still there: closing and re-opening the camera.\n");
            Qcam.DeinitCamera();
            ReleaseQHYCCDResource();
            if (InitQHYCCDResource() != QHYCCD_SUCCESS) fail_connect("cannot initialize SDK resources (re-open)", false);
            if (ScanQHYCCD() < 1) fail_connect("no camera found (re-open)", true);
            if (GetQHYCCDId(0, camId) != QHYCCD_SUCCESS) fail_connect("camera ID not read (re-open)", true);
            pCamHandle = OpenQHYCCD(camId);
            if (pCamHandle == NULL) fail_connect("open failed (re-open)", true);
            Qcam.pCamHandle = pCamHandle;
            if (Qcam.InitCamera()){
                Qcam.DeinitCamera();
                fail_connect("camera init failed (re-open)", true);
            }
        } else {
            printf("WARNING: %d stuck columns remain after re-training and re-opening the camera. Carrying on; "
                   "the count is written to the FITS header (STUCKCOL). Unplugging the camera's USB cable and "
                   "plugging it back in is the next thing to try.\n", stuck);
        }
    }

  	// Cam status of 2 indicates camera is waiting     
    pthread_mutex_lock(&GLOB_FLAG_LOCK);
    GLOB_CAM_STATUS = 2;
    pthread_mutex_unlock(&GLOB_FLAG_LOCK);

    // Run a waiting loop as long as the camera remains "waiting"
    while (GLOB_CAM_STATUS==2){
        
        // Check if camera needs reconfiguring
    	if(GLOB_RECONFIGURE==1){

    		if (reconfigure(GLOB_CONFIG_PARAMS,Qcam)){
    		    printf("Reconfig failed");
    		}
    		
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

		    // Local fix 2026-12-07 (evening): every run (every SC.start) gets its own file names,
		    // <prefix>_<UTC time of the start>_<number>.fits. Before, every run wrote
		    // <prefix>_0000.fits again, over the data of the run before.
		    char run_stamp[32];
		    time_t run_start = time(0);
		    strftime(run_stamp, sizeof(run_stamp), "%Y%m%dT%H%M%SZ", gmtime(&run_start));

		    // Allocate memory for the image data (given by size of image and buffer size), and mutex array
		    // Local fix 2026-12-08: allocated and published in one place (see globals.h), so that
		    // getlatestimage never sees a half-built or freed buffer. A failed malloc (e.g. full frame
		    // with buffersize 50000 = 400 GB) stops the run with a message instead of a segfault.
		    if (Qcam.imsize <= 0 || Qcam.buffer_size <= 0
		        || !GLOB_AllocImageBuffer((size_t)Qcam.imsize, (size_t)Qcam.buffer_size)){
			    printf("ERROR: could not allocate the image buffer (%d frames of %d pixels = %.1f GB). "
			           "Not starting; reduce buffersize or the window.\n", Qcam.buffer_size, Qcam.imsize,
			           2.0*(double)Qcam.imsize*(double)Qcam.buffer_size/1e9);
			    pthread_mutex_lock(&GLOB_FLAG_LOCK);
			    GLOB_RUNNING = 0;
			    GLOB_STOPPING = 0;
			    pthread_mutex_unlock(&GLOB_FLAG_LOCK);
			    sleep(1);
			    continue;
		    }

		    while (finish == 0){
		    
			    // Acquire the images, saving them to GLOB_IMG_ARRAY, and call "CallbackFunc"
			    // after each image is retrieved. CallbackFunc to return 1 when exiting!
			    finish = Qcam.GrabFrames(num_frames, buffer_no, CallbackFunc);
			    
			    // Check if grabFrames returned an error
			    if (finish == 1){
			        printf("Error in Grab Frames");
    	            break;
			    }

			    // Local fix 2026-12-07 (evening): save only the frames that were really taken. After a
			    // Stop the file used to be padded to num_frames with whatever was in the buffer (zeros).
			    if (SAVE_FLAG == 1 && Qcam.frames_grabbed > 0){
				    // Save the data as a FITS file
				    cout << "Saving Data" << endl;

					string save_no_str = fmt::format("{:04d}", save_no);
				    Qcam.savefilename = Qcam.savefilename_prefix + "_" + run_stamp + "_" + save_no_str;
				    
				    Qcam.SaveFITS(Qcam.frames_grabbed, buffer_no);
				    
				    save_no = save_no + 1;
				    if (Qcam.num_savefiles > 0) save_no = save_no % Qcam.num_savefiles;
			    }
			    
			    // Index of the next available spot in the circular buffer
			    buffer_no = (buffer_no+num_frames)%Qcam.buffer_size;
		    }
						    
	       	// Free the memory
		    pthread_mutex_lock(&GLOB_FLAG_LOCK);
    		GLOB_RUNNING = 0;
    		pthread_mutex_unlock(&GLOB_FLAG_LOCK);
    		
    		GLOB_FreeImageBuffer(); // Local fix 2026-12-08: withdraw under the lock, then free
	    }
	    
	    sleep(1); // Sleep to save resources

	}

    Qcam.DeinitCamera(); // Deinit camera

    // release SDK resources
    retVal = ReleaseQHYCCDResource();
    if (QHYCCD_SUCCESS == retVal){
      printf("SDK resources released.\n");
    }else {
        printf("Cannot release SDK resources, error %d.\n", retVal);
        pthread_exit(NULL);
    }

    pthread_exit(NULL);
}

