#include <iostream>
#include <string>
#include <fstream>
#include <unistd.h>
#include <pthread.h>
#include "globals.h"
#include "QHYcamServerFuncs.h"
#include "runQHYCam.h"
#include <fmt/core.h>
#include <opencv2/opencv.hpp>
#include <commander/commander.h>
#include <functional>

using namespace std;
using json = nlohmann::json;

/* ---- Local fix 2026-12-07 (Pyxis lab PC, see CLAUDE.md "服务器改动"): never wait forever ----
   Before this, connect/stop/disconnect/reconfigure each waited in an endless loop for the
   camera thread. If that thread had died or was busy (e.g. reconfigure while running in
   continuous mode = 10 million frames), the whole server stopped answering. */
#include <chrono>
static const int CONNECT_TIMEOUT_MS     = 60000;
static const int STOP_TIMEOUT_MS        = 30000;
static const int RECONFIGURE_TIMEOUT_MS = 30000;

// Wait while cond() is true, at most timeout_ms. Returns true if cond() became false.
template <typename F> static bool wait_while(F cond, int timeout_ms){
    auto t0 = std::chrono::steady_clock::now();
    while (cond()){
        if (std::chrono::steady_clock::now() - t0 > std::chrono::milliseconds(timeout_ms)) return false;
        usleep(1000);
    }
    return true;
}

// The camera thread only applies a reconfigure between acquisitions, so only accept one
// when the camera is connected and idle. Returns "" if OK, otherwise the reason.
static std::string reconfigure_refusal(){
    if (GLOB_CAM_STATUS != 2) return "Camera Not Connected or Currently Connecting! Cannot reconfigure.";
    if (GLOB_RUNNING == 1 or GLOB_STOPPING == 1) return "Camera Running! Stop the camera before reconfiguring.";
    if (GLOB_RECONFIGURE == 1) return "Camera Busy!";
    return "";
}

static std::string wait_reconfigured(std::string ret_msg){
    if (!wait_while([]{ return GLOB_RECONFIGURE == 1; }, RECONFIGURE_TIMEOUT_MS))
        return "Reconfigure not finished after 30 s! Check the camera server log.";
    return ret_msg;
}
/* ---- end of local fix helpers ---- */

/*
Callback function to do nothing!
Inputs:
    data - array of the raw camera data
Output:
    return 1 if error
*/
int SimpleCallback (unsigned short* data){
    cout << "I could be working here!" << endl;
    return 0;
}

/*
Constructor with no callback
*/
QHYCameraServer::QHYCameraServer(){
        fmt::print("QHYCameraServer\n");
        GLOB_CALLBACK = SimpleCallback;
    }

/*
Constructor with callback
*/
QHYCameraServer::QHYCameraServer(std::function<int(unsigned short*)> AnalysisFunc){
        fmt::print("FLIRCameraServer\n");
        GLOB_CALLBACK = AnalysisFunc;
    }

/*
Destructor
*/
QHYCameraServer::~QHYCameraServer(){
        fmt::print("~QHYCameraServer\n");
    }

//Get status of camera
string QHYCameraServer::status(){
	string ret_msg;
	pthread_mutex_lock(&GLOB_FLAG_LOCK);
	if(GLOB_CAM_STATUS == 0){
		ret_msg = "Camera Not Connected!";
	}else if(GLOB_CAM_STATUS == 1){
		ret_msg = "Camera Connecting";
	}else if(GLOB_RECONFIGURE == 1){
		ret_msg = "Camera Reconfiguring";
	}else if(GLOB_RUNNING == 1){
		ret_msg = "Camera Running! Saving " + std::to_string(GLOB_NUMFRAMES) + " frames per file";
	}else if(GLOB_STOPPING == 1){
		ret_msg = "Camera Stopping";
	}else{
		ret_msg = "Camera Waiting";
	}
	pthread_mutex_unlock(&GLOB_FLAG_LOCK);

	return ret_msg;

}

// Get parameters from the global variable
configuration QHYCameraServer::getparams(){
	configuration ret_c;
    pthread_mutex_lock(&GLOB_FLAG_LOCK);
    ret_c = GLOB_CONFIG_PARAMS;
    pthread_mutex_unlock(&GLOB_FLAG_LOCK);
    return ret_c;
	}

/*
Reconfigure all parameters on the camera;
The complexity here is due to checking for bounds
Inputs:
    c - configuration struct
*/
string QHYCameraServer::reconfigure_all(configuration c){
    string ret_msg;
    { std::string refusal = reconfigure_refusal(); if (refusal != "") return refusal; } // local fix 2026-12-07
    pthread_mutex_lock(&GLOB_FLAG_LOCK);
    if ((unsigned)(c.gain-GLOB_GAIN_MIN) > (GLOB_GAIN_MAX-GLOB_GAIN_MIN)){
        ret_msg = "Gain out of bounds! Gain should be between "+ std::to_string(GLOB_GAIN_MIN) + " and " + std::to_string(GLOB_GAIN_MAX);
    } else if ((unsigned)(c.exptime-GLOB_EXPTIME_MIN) > (GLOB_EXPTIME_MAX-GLOB_EXPTIME_MIN)){
        ret_msg = "Exposure Time out of bounds! Exposure Time should be between "+ std::to_string(GLOB_EXPTIME_MIN) + " and " + std::to_string(GLOB_EXPTIME_MAX);
    } else if (((unsigned)(c.width-GLOB_WIDTH_MIN) > (GLOB_WIDTH_MAX-GLOB_WIDTH_MIN)) || (c.width % 4 > 0)){
        ret_msg = "Width out of bounds! Width should be a multiple of 4 and between "+ std::to_string(GLOB_WIDTH_MIN) + " and " + std::to_string(GLOB_WIDTH_MAX);
    } else if (((unsigned)(c.height-GLOB_HEIGHT_MIN) > (GLOB_HEIGHT_MAX-GLOB_HEIGHT_MIN)) || (c.height % 4 > 0)){
        ret_msg = "Height out of bounds! Height should be a multiple of 4 and between "+ std::to_string(GLOB_HEIGHT_MIN) + " and " + std::to_string(GLOB_HEIGHT_MAX);
    } else if (((unsigned)(c.offsetX) > (GLOB_WIDTH_MAX-c.width)) || (c.offsetX % 4 > 0)){
        ret_msg = "X offset out of bounds! Offset X should be a multiple of 4 and between 0 and " + std::to_string(GLOB_WIDTH_MAX-c.width);
    } else if (((unsigned)(c.offsetY) > (GLOB_HEIGHT_MAX-c.height)) || (c.offsetY % 4 > 0)){
        ret_msg = "Y offset out of bounds! Offset Y should be a multiple of 4 and between 0 and " + std::to_string(GLOB_HEIGHT_MAX-c.height);
    } else if ((unsigned)(c.blacklevel-GLOB_BLACKLEVEL_MIN) > (GLOB_BLACKLEVEL_MAX-GLOB_BLACKLEVEL_MIN)){
        ret_msg = "Black Level out of bounds! Black level should be between "+ std::to_string(GLOB_BLACKLEVEL_MIN) + " and " + std::to_string(GLOB_BLACKLEVEL_MAX);
    } else {
        GLOB_CONFIG_PARAMS = c; // Set global variable from the input configuration (JSON) struct
        GLOB_RECONFIGURE = 1;
        ret_msg = "Camera Reconfigured";
    }

    pthread_mutex_unlock(&GLOB_FLAG_LOCK);
    return wait_reconfigured(ret_msg); // local fix 2026-12-07: bounded wait
}


/* ##################################################### */

/* Set each parameter separately: */
string QHYCameraServer::reconfigure_gain(float gain){
    string ret_msg;
    { std::string refusal = reconfigure_refusal(); if (refusal != "") return refusal; } // local fix 2026-12-07
    pthread_mutex_lock(&GLOB_FLAG_LOCK);
    if ((unsigned)(gain-GLOB_GAIN_MIN) <= (GLOB_GAIN_MAX-GLOB_GAIN_MIN)){
        GLOB_CONFIG_PARAMS.gain = gain;
        GLOB_RECONFIGURE = 1;
        ret_msg = "Camera Reconfigured Gain";
    } else{
        ret_msg = "Gain out of bounds! Gain should be between "+ std::to_string(GLOB_GAIN_MIN) + " and " + std::to_string(GLOB_GAIN_MAX);
    }
    pthread_mutex_unlock(&GLOB_FLAG_LOCK);
    return wait_reconfigured(ret_msg); // local fix 2026-12-07: bounded wait
}

string QHYCameraServer::reconfigure_exptime(float exptime){
    string ret_msg;
    { std::string refusal = reconfigure_refusal(); if (refusal != "") return refusal; } // local fix 2026-12-07
    pthread_mutex_lock(&GLOB_FLAG_LOCK);
    if ((unsigned)(exptime-GLOB_EXPTIME_MIN) <= (GLOB_EXPTIME_MAX-GLOB_EXPTIME_MIN)){
        GLOB_CONFIG_PARAMS.exptime = exptime;
        GLOB_RECONFIGURE = 1;
        ret_msg = "Camera Reconfigured Exposure Time";
    } else{
        ret_msg = "Exposure Time out of bounds! Exposure Time should be between "+ std::to_string(GLOB_EXPTIME_MIN) + " and " + std::to_string(GLOB_EXPTIME_MAX);
    }
    pthread_mutex_unlock(&GLOB_FLAG_LOCK);
    return wait_reconfigured(ret_msg); // local fix 2026-12-07: bounded wait
}

string QHYCameraServer::reconfigure_width(int width){
    string ret_msg;
    { std::string refusal = reconfigure_refusal(); if (refusal != "") return refusal; } // local fix 2026-12-07
    pthread_mutex_lock(&GLOB_FLAG_LOCK);
    if ((unsigned)(width-GLOB_WIDTH_MIN) <= (GLOB_WIDTH_MAX-GLOB_WIDTH_MIN)){
        GLOB_CONFIG_PARAMS.width = width;
        GLOB_RECONFIGURE = 1;
        ret_msg = "Camera Reconfigured Width";
    } else{
        ret_msg = "Width out of bounds! Width should be between "+ std::to_string(GLOB_WIDTH_MIN) + " and " + std::to_string(GLOB_WIDTH_MAX);
    }
    pthread_mutex_unlock(&GLOB_FLAG_LOCK);
    return wait_reconfigured(ret_msg); // local fix 2026-12-07: bounded wait
}

string QHYCameraServer::reconfigure_height(int height){
    string ret_msg;
    { std::string refusal = reconfigure_refusal(); if (refusal != "") return refusal; } // local fix 2026-12-07
    pthread_mutex_lock(&GLOB_FLAG_LOCK);
    if ((unsigned)(height-GLOB_HEIGHT_MIN) <= (GLOB_HEIGHT_MAX-GLOB_HEIGHT_MIN)){
        GLOB_CONFIG_PARAMS.height = height;
        GLOB_RECONFIGURE = 1;
        ret_msg = "Camera Reconfigured Height";
    } else{
        ret_msg = "Height out of bounds! Height should be between "+ std::to_string(GLOB_HEIGHT_MIN) + " and " + std::to_string(GLOB_HEIGHT_MAX);
    }
    pthread_mutex_unlock(&GLOB_FLAG_LOCK);
    return wait_reconfigured(ret_msg); // local fix 2026-12-07: bounded wait
}

string QHYCameraServer::reconfigure_offsetX(int offsetX){
    string ret_msg;
    { std::string refusal = reconfigure_refusal(); if (refusal != "") return refusal; } // local fix 2026-12-07
    pthread_mutex_lock(&GLOB_FLAG_LOCK);
    if (((unsigned)(offsetX) <= (GLOB_WIDTH_MAX-GLOB_CONFIG_PARAMS.width)) && (offsetX % 4 == 0)){ // Local fix 2026-12-08: was "|| (offsetX % 4 > 0)", i.e. accepted anything not a multiple of 4
        GLOB_CONFIG_PARAMS.offsetX = offsetX;
        GLOB_RECONFIGURE = 1;
        ret_msg = "Camera Reconfigured X offset";
    } else{
        ret_msg = "X offset out of bounds! Offset X should be a multiple of 4 and between 0 and " + std::to_string(GLOB_WIDTH_MAX-GLOB_CONFIG_PARAMS.width);
    }
    pthread_mutex_unlock(&GLOB_FLAG_LOCK);
    return wait_reconfigured(ret_msg); // local fix 2026-12-07: bounded wait
}

string QHYCameraServer::reconfigure_offsetY(int offsetY){
    string ret_msg;
    { std::string refusal = reconfigure_refusal(); if (refusal != "") return refusal; } // local fix 2026-12-07
    pthread_mutex_lock(&GLOB_FLAG_LOCK);
    if (((unsigned)(offsetY) <= (GLOB_HEIGHT_MAX-GLOB_CONFIG_PARAMS.height)) && (offsetY % 4 == 0)){ // Local fix 2026-12-08: was "|| (offsetY % 4 > 0)", i.e. accepted anything not a multiple of 4
        GLOB_CONFIG_PARAMS.offsetY = offsetY;
        GLOB_RECONFIGURE = 1;
        ret_msg = "Camera Reconfigured Y offset";
    } else{
        ret_msg = "Y offset out of bounds! Offset Y should be a multiple of 4 and between 0 and " + std::to_string(GLOB_HEIGHT_MAX-GLOB_CONFIG_PARAMS.height);
    }
    pthread_mutex_unlock(&GLOB_FLAG_LOCK);
    return wait_reconfigured(ret_msg); // local fix 2026-12-07: bounded wait
}

string QHYCameraServer::reconfigure_blacklevel(int blacklevel){
    string ret_msg;
    { std::string refusal = reconfigure_refusal(); if (refusal != "") return refusal; } // local fix 2026-12-07
    pthread_mutex_lock(&GLOB_FLAG_LOCK);
    if ((unsigned)(static_cast<double>(blacklevel)-GLOB_BLACKLEVEL_MIN) <= (GLOB_BLACKLEVEL_MAX-GLOB_BLACKLEVEL_MIN)){
        GLOB_CONFIG_PARAMS.blacklevel = static_cast<float>(blacklevel);
        GLOB_RECONFIGURE = 1;
        ret_msg = "Camera Reconfigured Black Level";
    } else{
        ret_msg = "Black Level out of bounds! Black level should be between "+ std::to_string(GLOB_BLACKLEVEL_MIN) + " and " + std::to_string(GLOB_BLACKLEVEL_MAX);
    }
    pthread_mutex_unlock(&GLOB_FLAG_LOCK);
    return wait_reconfigured(ret_msg); // local fix 2026-12-07: bounded wait
}

string QHYCameraServer::reconfigure_buffersize(float buffersize){
    string ret_msg;
    { std::string refusal = reconfigure_refusal(); if (refusal != "") return refusal; } // local fix 2026-12-07
    pthread_mutex_lock(&GLOB_FLAG_LOCK);
    GLOB_CONFIG_PARAMS.buffersize = buffersize;
    GLOB_RECONFIGURE = 1;
    pthread_mutex_unlock(&GLOB_FLAG_LOCK);
	ret_msg = "Camera Reconfigured Buffer Size";
    return wait_reconfigured(ret_msg); // local fix 2026-12-07: bounded wait
}

string QHYCameraServer::reconfigure_savedir(std::string savedir){ // Local fix 2026-12-08: was float (assigned to a string as one char)
    string ret_msg;
    { std::string refusal = reconfigure_refusal(); if (refusal != "") return refusal; } // local fix 2026-12-07
    pthread_mutex_lock(&GLOB_FLAG_LOCK);
    GLOB_CONFIG_PARAMS.savedir = savedir;
    GLOB_RECONFIGURE = 1;
    pthread_mutex_unlock(&GLOB_FLAG_LOCK);
	ret_msg = "Camera Reconfigured Save Directory";
    return wait_reconfigured(ret_msg); // local fix 2026-12-07: bounded wait
}
/* ##################################################### */

// Connect to a camera, by starting up the runCam pThread
string QHYCameraServer::connectcam(){
	string ret_msg;
	if(GLOB_CAM_STATUS == 0){
		// Local fix 2026-12-07: set "connecting" before the thread starts, and stop waiting
		// when runCam gives up (it now sets status 0 on every failure). This used to wait
		// for status 2 forever when no camera was found, freezing the whole server.
		pthread_mutex_lock(&GLOB_FLAG_LOCK);
		GLOB_CAM_STATUS = 1;
		pthread_mutex_unlock(&GLOB_FLAG_LOCK);
		pthread_create(&GLOB_CAMTHREAD, NULL, runCam, NULL);
		wait_while([]{ return GLOB_CAM_STATUS == 1; }, CONNECT_TIMEOUT_MS);
		if (GLOB_CAM_STATUS == 2){
			ret_msg = "Connecting Camera"; // same reply as before on success
		} else if (GLOB_CAM_STATUS == 0){
			pthread_join(GLOB_CAMTHREAD, NULL);
			ret_msg = "Camera Failed to Connect! See the server log (USB cable, power, udev rules).";
		} else {
			ret_msg = "Camera still connecting after 60 s! Check the server log.";
		}
	}else{
		ret_msg = "Camera Already Connecting/Connected!";
	}

	return ret_msg;
}

// Disconnect to a camera, by signalling and joining the runCam pThread
string QHYCameraServer::disconnectcam(){
	string ret_msg;
	if(GLOB_CAM_STATUS == 2){
		// Local fix 2026-12-07: stop a running acquisition first. The camera thread only sees
		// the disconnect between acquisitions (continuous mode = 10 million frames, ~11 h).
		if (GLOB_RUNNING == 1){
			pthread_mutex_lock(&GLOB_FLAG_LOCK);
			GLOB_STOPPING = 1;
			pthread_mutex_unlock(&GLOB_FLAG_LOCK);
			if (!wait_while([]{ return GLOB_RUNNING == 1; }, STOP_TIMEOUT_MS)){
				return "Camera did not stop within 30 s, so not disconnecting! Check the server log.";
			}
		}
		pthread_mutex_lock(&GLOB_FLAG_LOCK);
		GLOB_CAM_STATUS = 0;
		pthread_mutex_unlock(&GLOB_FLAG_LOCK);

		pthread_join(GLOB_CAMTHREAD, NULL);
		ret_msg = "Disconnected Camera";

	}else{
		ret_msg = "Camera Not Connected or Currently Connecting!";
	}

	return ret_msg;
}

/* 
Start acquisition of the camera. 
Inputs:
    num_frames - number of frames to save. 0 is continuous, no saving
    coadd_flag - add frames together?
*/
string QHYCameraServer::startcam(int num_frames){
	string ret_msg;
	if(GLOB_CAM_STATUS == 2){
		if(GLOB_RUNNING == 0){
			if(GLOB_RECONFIGURE == 0 and GLOB_STOPPING == 0 and num_frames < 0){ // Local fix 2026-12-08
				ret_msg = "Number of frames must be 0 (continuous, no saving) or more!";
			}else if(GLOB_RECONFIGURE == 0 and GLOB_STOPPING == 0 and num_frames > GLOB_CONFIG_PARAMS.buffersize){
				// Local fix 2026-12-08: a FITS file is copied out of the circular buffer after the frames
				// were taken, so more frames per file than buffer slots gave files with frames
				// overwritten (repeated / out of order). 0 (continuous, no saving) is still fine.
				ret_msg = "Too many frames per file! At most the buffer size (" + std::to_string(GLOB_CONFIG_PARAMS.buffersize)
				          + "); reconfigure the buffer size first, or use 0 for continuous without saving.";
			}else if(GLOB_RECONFIGURE == 0 and GLOB_STOPPING == 0){
				pthread_mutex_lock(&GLOB_FLAG_LOCK);
				GLOB_NUMFRAMES = num_frames;
				GLOB_RUNNING = 1;
				pthread_mutex_unlock(&GLOB_FLAG_LOCK);
				ret_msg = "Starting Camera Exposures";
			}else{
				ret_msg = "Camera Busy!";
			}
		}else{
			ret_msg = "Camera already running!";
		}
	}else{
		ret_msg = "Camera Not Connected or Currently Connecting!";
	}

	return ret_msg;

}

// Stop acquisition of the camera
string QHYCameraServer::stopcam(){
	string ret_msg;
	if(GLOB_CAM_STATUS == 2){
		if(GLOB_RUNNING == 1){
			if(GLOB_RECONFIGURE == 0 and GLOB_STOPPING == 0){
				pthread_mutex_lock(&GLOB_FLAG_LOCK);
				GLOB_STOPPING = 1;
				pthread_mutex_unlock(&GLOB_FLAG_LOCK);
				ret_msg = "Stopping Camera Exposures";
				// Local fix 2026-12-07: bounded wait
				if (!wait_while([]{ return GLOB_RUNNING == 1; }, STOP_TIMEOUT_MS)){
					ret_msg = "Camera did not stop within 30 s! Check the server log.";
				}
			}else{
				ret_msg = "Camera Busy!";
			}
		}else{
			ret_msg = "Camera not running!";
		}
	}else{
		ret_msg = "Camera Not Connected or Currently Connecting!";
	}

	return ret_msg;
}

// Get the filename of the latest saved FITS image
string QHYCameraServer::getlatestfilename(){
	string ret_msg;
    pthread_mutex_lock(&GLOB_LATEST_FILE_LOCK);
    ret_msg = GLOB_LATEST_FILE;
    pthread_mutex_unlock(&GLOB_LATEST_FILE_LOCK);
	return ret_msg;
}

/* 
Get latest image 
Inputs:
    compression - PNG compression parameter (see imencode, goes from 0-9)
    binning - NOT USED
*/
string QHYCameraServer::getlatestimage(int compression, int binning){
	string ret_msg;
	if(GLOB_CAM_STATUS == 2){
		if(GLOB_RUNNING == 1){
			if(GLOB_RECONFIGURE == 0 and GLOB_STOPPING == 0){
			    // Local fix 2026-12-08: copy the latest frame while holding GLOB_LATEST_IMG_INDEX_LOCK, and only
			    // if the buffer exists and holds a frame (see globals.h). Right after Start the camera
			    // thread has not allocated the buffer yet; this used to lock a NULL or freed mutex
			    // array and crash the server. Offsets are size_t (int overflow for full frames).
			    int width = GLOB_WIDTH;
			    int imsize = GLOB_IMSIZE;
			    cv::Mat mat;
			    bool have_frame = false;
			    if (width > 0 && imsize > 0 && imsize % width == 0){
				    mat.create(imsize/width, width, CV_16U);
				    pthread_mutex_lock(&GLOB_LATEST_IMG_INDEX_LOCK);
				    int img_index = GLOB_LATEST_IMG_INDEX;
				    if (GLOB_IMG_ARRAY != NULL && GLOB_IMG_MUTEX_ARRAY != NULL && img_index >= 0
				        && (size_t)img_index < GLOB_IMG_BUFFER_FRAMES && GLOB_IMG_BUFFER_IMSIZE == (size_t)imsize){
					    pthread_mutex_lock(&GLOB_IMG_MUTEX_ARRAY[img_index]);
					    memcpy(mat.data, GLOB_IMG_ARRAY+(size_t)imsize*(size_t)img_index, (size_t)imsize*2);
					    pthread_mutex_unlock(&GLOB_IMG_MUTEX_ARRAY[img_index]);
					    have_frame = true;
				    }
				    pthread_mutex_unlock(&GLOB_LATEST_IMG_INDEX_LOCK);
			    }
			    if (!have_frame){
				    return "Camera starting: no frame yet!";
			    }

                mat.convertTo(mat, CV_8U, 1/256.0); // CONVERT TO 8 BIT
                
                // Compress and Convert data to vector
                std::vector<uchar> array;
                std::vector<int> param(2);
                param[0] = cv::IMWRITE_PNG_COMPRESSION;
                param[1] = compression;// COMPRESSION 0-9
                cv::imencode(".png", mat, array, param);
                
                
                /* USE IF NO COMPRESSION!
                if (mat.isContinuous()) {
                  // array.assign((float*)mat.datastart, (float*)mat.dataend); // <- has problems for sub-matrix like mat = big_mat.row(i)
                  array.assign((unsigned short*)mat.data, (unsigned short*)mat.data + mat.total()*mat.channels());
                } else {
                  for (int i = 0; i < mat.rows; ++i) {
                    array.insert(array.end(), mat.ptr<unsigned short>(i), mat.ptr<unsigned short>(i)+mat.cols*mat.channels());
                  }
                }
                */
                //Turn into a JSON array for sending
                json j;
                j["Image"]["rows"] = mat.rows;
                j["Image"]["cols"] = mat.cols;
                j["Image"]["channels"] = mat.channels();
                j["Image"]["data"] = array;

                std::string s = j.dump();

                //Attach to message
				ret_msg = s;
			}else{
				ret_msg = "Camera Busy!";
			}
		}else{
			ret_msg = "Camera not running!";
		}
	}else{
		ret_msg = "Camera Not Connected or Currently Connecting!";
	}

	return ret_msg;
}

