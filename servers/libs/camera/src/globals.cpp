#include <cmath>
#include <cstdlib> // Local fix 2026-12-08: malloc/free for GLOB_AllocImageBuffer
#include <string>
#include <pthread.h>
#include "globals.h"
#include <functional>

using namespace std;

//Flags
int GLOB_CAM_STATUS = 0;
int GLOB_RECONFIGURE = 0;
int GLOB_RUNNING = 0;
int GLOB_STOPPING = 0;

//Global Params
int GLOB_NUMFRAMES = 0;
int GLOB_COADD = 0;
int GLOB_IMSIZE = 0;
int GLOB_WIDTH = 0;
double GLOB_PIX_PER_RAD = 7.6/3.45*1000; //Pixels per radian, 7.6mm/3.45um = 2200 pixels/radian


// Bounds
int GLOB_WIDTH_MAX = 0;
int GLOB_WIDTH_MIN = 0;
int GLOB_HEIGHT_MAX = 0;
int GLOB_HEIGHT_MIN = 0;
int GLOB_GAIN_MAX = 0;
int GLOB_GAIN_MIN = 0;
int GLOB_EXPTIME_MAX = 0;
int GLOB_EXPTIME_MIN = 0;
double GLOB_BLACKLEVEL_MAX = 0;
double GLOB_BLACKLEVEL_MIN = 0;


//config_file
char* GLOB_CONFIGFILE = (char*)"./";

//Thread!!!!! POSSIBLY WRONG!!!!!! (Seems to work though?)
pthread_t GLOB_CAMTHREAD = 0;

//Locks
pthread_mutex_t GLOB_FLAG_LOCK = PTHREAD_MUTEX_INITIALIZER;
pthread_mutex_t GLOB_LATEST_FILE_LOCK = PTHREAD_MUTEX_INITIALIZER;
pthread_mutex_t GLOB_LATEST_IMG_INDEX_LOCK = PTHREAD_MUTEX_INITIALIZER;
pthread_mutex_t *GLOB_IMG_MUTEX_ARRAY = NULL; // Local fix 2026-12-08: explicitly NULL until allocated

// Array of images (i.e Image buffer)
unsigned short *GLOB_IMG_ARRAY = NULL; // Local fix 2026-12-08: explicitly NULL until allocated
size_t GLOB_IMG_BUFFER_FRAMES = 0; // Local fix 2026-12-08
size_t GLOB_IMG_BUFFER_IMSIZE = 0; // Local fix 2026-12-08

// Callback function
std::function<int(unsigned short*)> GLOB_CALLBACK;

// Latest file/image
string GLOB_LATEST_FILE = "NOFILESAVED";
int GLOB_LATEST_IMG_INDEX = -1; // Local fix 2026-12-08: -1 = no frame (see globals.h)

// Local fix 2026-12-08: see globals.h. The buffer is fully built before it is published, and
// withdrawn before it is freed, both under GLOB_LATEST_IMG_INDEX_LOCK.
bool GLOB_AllocImageBuffer(size_t imsize, size_t nframes){
    if (imsize == 0 || nframes == 0) return false;
    unsigned short *img = (unsigned short*)malloc(sizeof(unsigned short)*imsize*nframes);
    pthread_mutex_t *mutexes = (pthread_mutex_t *)malloc(sizeof(pthread_mutex_t)*nframes);
    if (img == NULL || mutexes == NULL){
        free(img);
        free(mutexes);
        return false;
    }
    for (size_t i = 0; i < nframes; i++){
        pthread_mutex_init(&mutexes[i], NULL);
    }
    pthread_mutex_lock(&GLOB_LATEST_IMG_INDEX_LOCK);
    GLOB_LATEST_IMG_INDEX = -1;
    GLOB_IMG_ARRAY = img;
    GLOB_IMG_MUTEX_ARRAY = mutexes;
    GLOB_IMG_BUFFER_FRAMES = nframes;
    GLOB_IMG_BUFFER_IMSIZE = imsize;
    pthread_mutex_unlock(&GLOB_LATEST_IMG_INDEX_LOCK);
    return true;
}

void GLOB_FreeImageBuffer(){
    pthread_mutex_lock(&GLOB_LATEST_IMG_INDEX_LOCK);
    unsigned short *img = GLOB_IMG_ARRAY;
    pthread_mutex_t *mutexes = GLOB_IMG_MUTEX_ARRAY;
    size_t nframes = GLOB_IMG_BUFFER_FRAMES;
    GLOB_IMG_ARRAY = NULL;
    GLOB_IMG_MUTEX_ARRAY = NULL;
    GLOB_IMG_BUFFER_FRAMES = 0;
    GLOB_IMG_BUFFER_IMSIZE = 0;
    GLOB_LATEST_IMG_INDEX = -1;
    pthread_mutex_unlock(&GLOB_LATEST_IMG_INDEX_LOCK);
    if (mutexes != NULL){
        for (size_t i = 0; i < nframes; i++){
            pthread_mutex_destroy(&mutexes[i]);
        }
    }
    free(img);
    free(mutexes);
}

// TARGET PARAMS
string GLOB_TARGET_NAME = "NO TARGET SET";
double GLOB_BASELINE = 0.0;
double GLOB_RA = 0.0;
double GLOB_DEC = 0.0;

// TYPE OF DATA
string GLOB_DATATYPE = "INTERFEROMETRIC";


//Global configuration struct instance
configuration GLOB_CONFIG_PARAMS;

extern const double kPi = 3.141592654; //Pi

//Sinc function
double sinc(double x){
    if (x == 0){
        return 1.0;
    } else{
    double result = sin(kPi*x)/(kPi*x);
    return result;
}
}

/* Function to pad out strings to print them nicely.
   INPUTS:
      str - string to pad
      num - total size of string to print
      padding_char - character to pad the end of the string
                     until it is of size num

   OUTPUT:
      Padded string
*/
std::string Label(std::string str, const size_t num, const char padding_char) {
    if(num > str.size()){
        str.insert(str.end(), num - str.size(), padding_char);
        }
        return str + ": ";
    }
