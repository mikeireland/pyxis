/*
Although this is the "main" file, the server functions and initiation of the 
robot controller are defined in the robotControllerServerFuncs.cpp file.
*/

#include <commander/commander.h>
#include <string>
#include <fstream>
#include <iostream>
#include <cstring>  // strcpy
#include <unistd.h> // access
#include "Globals.h"

namespace co = commander;
using namespace std;

// Main server function. Accepts one parameter: the path to the robot config file.
int main(int argc, char* argv[]) {

    // Print application build information
    cout << "Application build date: " << __DATE__ << " " << __TIME__ << endl << endl;

    string config_file;

    // Check if config file path is passed as argument
    if (argc > 2) {
        cout << "Too many arguments!" << endl;
        exit(1);
    } else if (argc < 2){
        // Load default config if nothing is passed
        cout << "No CONFIG file loaded" << endl;
        cout << "Will attempt to load default CONFIG" << endl;
        //config_file = string("config/defaultQHYLocalConfig.toml");
        config_file = string("config/defaultLocalConfig.toml");
    } else {
        // Assign config file value as string
        config_file = string(argv[1]);
    }

    // Check whether config file is readable/exists
    if (access(config_file.c_str(), R_OK) == -1) {
        cerr << "Config file is not readable" << endl;
        exit(0);
    }

    // Load the settings (levelling gains and targets, accelerometer offsets, server address)
    g_config = LoadRobotConfig(config_file);
    if (g_config.el_dir != 0) { // Local fix 2026-12-16
        g_el_dir = g_config.el_dir;
        g_el_dir_set = true;
        g_el_dir_from = "config";
        cout << "Elevation direction " << g_el_dir << " from the config file" << endl;
    }
    string port = g_config.port;
    string IP = g_config.ip;

    // Turn into a TCPString
    string TCPString = "tcp://" + IP + ":" + port;
    char TCPCharArr[TCPString.length() + 1];
    strcpy(TCPCharArr, TCPString.c_str());
    
    if (g_config.mode == "Interactive") {
    	argc = 1;
    	char* argv_new[1];

    	co::Server s(argc, argv_new);
    
    	s.run();
    } else {

        // Argc/Argv to turn into the required server input
        argc = 3;
        char* argv_new[3];
        argv_new[1] = (char*)"--socket";
        argv_new[2] = TCPCharArr;

        // Start server!
        co::Server s(argc, argv_new);

        s.run();
    }
}
