//TeensyLink.cpp (was SerialPort.cpp)
#include "TeensyLink.h"
#include <iostream>
#include <iomanip>
#include <chrono>

using namespace Comms;

int TeensyLink::max_packet_size_ = 128; 
void (*TeensyLink::while_waiting_)() = nullptr;

//Class constructor to sets up the serial connection to the teensy correctly
//We also zero all of the input registers
TeensyLink::TeensyLink(int device_id_target) : device_id_target_(device_id_target) {
    BuildIncomingTable();
    Search();
}

void TeensyLink::Wait(int microseconds) {
    if (while_waiting_ != nullptr) while_waiting_();
    usleep(microseconds);
}

// 2026-12-17. On 9 December Sinistra's board was asked for its ID once, right after the loop before had been
// cancelled in the middle of talking to it. What came back was left over from that, not the ID, so the board was
// passed over, the robot loop ran without any board, and the robot was levelled and turned on readings that were
// nonsense (roll exactly 90 degrees, step counts of 2 thousand million). So: throw away what is left over, ask
// several times, and if the board is not there leave no port open.
bool TeensyLink::Search() {
    if (teensy_ >= 0) {
        close(teensy_);
        teensy_ = -1;
    }
    for (device_file_index_ = 0; device_file_index_ < 16; ) {
        OpenPort();     // the next one that can be opened
        if (teensy_ < 0) break;
        const bool found = Identify();
        printf("Device ID: %u\n",device_id_);
        printf("Device Firmware Version: %u\n",device_firmware_v_);
        if (found) {
            last_data_s_ = std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
            return true;
        }
        if (close(teensy_) != 0) {
            printf("Error %i from close: %s\n", errno, strerror(errno));
        } else {
            printf("succeeded closing\n");
        }
        teensy_ = -1;
    }
    device_id_ = 0;
    device_firmware_v_ = 0;
    printf("WARNING: teensy could not be found\n");
    return false;
}

// Is the board on the open port the one we want?
bool TeensyLink::Identify() {
    unsigned char other = 0;
    for (int attempt = 0; attempt < 10; ++attempt) {
        tcflush(teensy_, TCIFLUSH);
        Wait(2000);     // replies that were still on their way
        for (int k = 0; k < 50 && ReadMessage() == 0; ++k) {}
        ClearRequestBuff();
        ClearWriteBuff();
        device_id_ = 0;
        device_firmware_v_ = 0;
        Request(ID);
        SendAllRequests();
        for (int k = 0; k < 10 && device_id_ == 0; ++k) {
            Wait(1000);
            ReadMessage();
        }
        if (device_id_ == device_id_target_) return true;
        if (device_id_ != 0) {
            if (device_id_ == other) return false; // the same other board twice
            other = device_id_;
        }
    }
    return false;
}

void TeensyLink::OpenPort() {
    char device_file_buffer [64] = {""};
    while((teensy_ < 0) && (device_file_index_ < 16)) {

        sprintf(device_file_buffer,"/dev/ttyACM%d",device_file_index_);
        teensy_ = open(device_file_buffer,O_RDWR);

        // Fix 2026-12-17: go on with the next one, instead of setting up a port that is not open
        if(teensy_ < 0) {
            if (errno != ENOENT) printf("Error %i from open %s: %s\n", errno, device_file_buffer, strerror(errno));
            device_file_index_ = device_file_index_ + 1;
            continue;
        }

        // Read in existing settings, and handle any error
        // NOTE: This is important! POSIX states that the struct passed to tcsetattr()
        // must have been initialized with a call to tcgetattr() overwise behaviour
        // is undefined
        struct termios tty;
        if(tcgetattr(teensy_, &tty) != 0) {
            printf("Error %i from tcgetattr: %s\n", errno, strerror(errno));
        }

        tty.c_cflag &= ~PARENB; //Clear parity bit
        tty.c_cflag &= ~CSTOPB; // Clear stop field, only one stop bit used in communication (most common)
        tty.c_cflag &= ~CSIZE; // Clear all the size bits
        tty.c_cflag |= CS8; // 8 bits per byte (most common)
        tty.c_cflag &= ~CRTSCTS; // Disable RTS/CTS hardware flow control (most common) (not sure about this one, it might be meant to be enabled)
        tty.c_cflag |= CREAD | CLOCAL; // Turn on READ & ignore ctrl lines (CLOCAL = 1)

        tty.c_lflag &= ~ICANON;
        tty.c_lflag &= ~ECHO; // Disable echo
        tty.c_lflag &= ~ECHOE; // Disable erasure
        tty.c_lflag &= ~ECHONL; // Disable new-line echo
        tty.c_lflag &= ~ISIG; // Disable interpretation of INTR, QUIT and SUSP

        tty.c_iflag &= ~(IXON | IXOFF | IXANY); // Turn off s/w flow ctrl
        tty.c_iflag &= ~(IGNBRK|BRKINT|PARMRK|ISTRIP|INLCR|IGNCR|ICRNL); // Disable any special handling of received bytes

        tty.c_oflag &= ~OPOST; // Prevent special interpretation of output bytes (e.g. newline chars)
        tty.c_oflag &= ~ONLCR; // Prevent conversion of newline to carriage return/line feed

        tty.c_cc[VTIME] = 0;    //Return as soon as any data is received.
        tty.c_cc[VMIN] = 0;

        cfsetispeed(&tty, 480*1000000); //Set the speeds to the maxmium USB2.0 speed
        cfsetospeed(&tty, 480*1000000);

        //Set the attributes for the port correctly
        if (tcsetattr(teensy_, TCSANOW, &tty) != 0) {
            printf("Error %i from tcsetattr: %s\n", errno, strerror(errno));
            }
        printf("Comms Opened\n");

        //Zeroing registers and buffers
        ClearReadBuff();
        ClearWriteBuff();
        memset(motor_velocity_in_, 0, sizeof(motor_velocity_in_));
        memset(actuator_velocity_in_, 0, sizeof(actuator_velocity_in_));
        memset(actuator_velocity_out_, 0, sizeof(actuator_velocity_out_));
        memset(motor_velocity_out_, 0, sizeof(motor_velocity_out_));
        memset(accelerometer_in_, 0, sizeof(accelerometer_in_));
        memset(runtime_in_, 0, sizeof(runtime_in_));

        device_file_index_ = device_file_index_ + 1;
    }
}

//Closes the communication with the teensy
void TeensyLink::ClosePort() {
    sleep(1);
    close(teensy_);
    printf("Comms Closed\n");
}

void TeensyLink::WriteMessage() {
    memcpy(last_pack_, write_buffer_, sizeof(write_buffer_));
    if (teensy_ >= 0) {
        // a failed write shows as missing replies (LastDataTime)
        ssize_t written = write(teensy_,write_buffer_,sizeof(write_buffer_));
        (void) written;
    }
    ClearWriteBuff();
}

// Fill in the table of incoming data replies: reply code, where its payload goes,
// and how many payload bytes follow the code.
void TeensyLink::BuildIncomingTable() {
    int n = 0;
    incoming_fields_[n++] = {RUNTIME, runtime_in_, 4, -1};
    for (int k = 0; k < kNumStepCounters; ++k) {
        incoming_fields_[n++] = {kStepWr[k], step_count_in_[k], 4, -1};
    }
    for (int k = 0; k < kNumAccelerometers; ++k) {
        // x, y, z, two bytes each, in the order of AccelBytes
        incoming_fields_[n++] = {kAccWr[k], accelerometer_in_[k].x, 6, k};
    }
    const unsigned char raw_motor[kNumMotors] = {Raw0Wr, Raw1Wr, Raw2Wr};
    for (int k = 0; k < kNumMotors; ++k) {
        incoming_fields_[n++] = {raw_motor[k], motor_velocity_in_[k], 2, -1};
    }
    const unsigned char raw_actuator[kNumActuators] = {Raw3Wr, Raw4Wr, Raw5Wr};
    for (int k = 0; k < kNumActuators; ++k) {
        incoming_fields_[n++] = {raw_actuator[k], actuator_velocity_in_[k], 2, -1};
    }
    incoming_fields_[n++] = {Raw6Wr, goniometer_velocity_in_, 2, -1};
    incoming_fields_[n++] = {GLimWr, gonio_limit_in_, 1, -1}; // Local fix 2026-12-08
}

const TeensyLink::IncomingField* TeensyLink::FindIncoming(unsigned char code) const {
    for (const IncomingField& f : incoming_fields_) {
        if (f.code == code) {
            return &f;
        }
    }
    return nullptr;
}

void TeensyLink::PrintBuffer(const char* label, const unsigned char* buffer) {
    std::cout << label;
    for (int k = 0; k < max_packet_size_; ++k) {
        std::cout << std::hex << std::setfill('0') << std::setw(2) << (int)buffer[k] << std::dec << ':';
    }
    std::cout << "\n";
}

// Read one packet from the Teensy and store each reply in it.
// Returns 1 if nothing was read, 0 otherwise.
int TeensyLink::ReadMessage() {
    ClearReadBuff();
    if (teensy_ < 0 || read(teensy_,&read_buffer_,sizeof(read_buffer_)) <= 0) {
        return 1;
    }
    if (!read_buffer_[0]){
        return 1;
    }

    const int n = sizeof(read_buffer_);
    int i = 0;
    while (i < n) {
        const unsigned char code = read_buffer_[i];

        // Data replies: copy the payload to where it belongs.
        if (const IncomingField* f = FindIncoming(code)) {
            if (i + f->length >= n) {
                printf("Reply %#X cut off at the end of the packet\n", code);
                break;
            }
            memcpy(f->dest, &read_buffer_[i+1], f->length);
            last_data_s_ = std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
            // Error check for the three levelling accelerometers: print the packet
            // if an x reading is below -4 m/s^2.
            if (f->accelerometer >= 0 && f->accelerometer < 3) {
                const AccelBytes& a = accelerometer_in_[f->accelerometer];
                if (AccelerationBytesToPhysicalDouble(a.x[0], a.x[1]) < -4) {
                    char label[16];
                    snprintf(label, sizeof(label), "receive%d:", f->accelerometer);
                    PrintBuffer(label, read_buffer_);
                }
            }
            i += 1 + f->length;
            continue;
        }

        switch (code) {
            case ID:
                if (i + 2 >= n) {
                    printf("Reply %#X cut off at the end of the packet\n", code);
                    i = n;
                    break;
                }
                device_id_ = read_buffer_[i+1];
                device_firmware_v_ = read_buffer_[i+2];
                i += 3;
                break;
            case 0x00:
                i += 1;
                break;
            case UnrecVal:
                printf("Unrecognised Command\n");
                i += 1;
                break;
            case SchedFull:
                printf("Schedule Full\n");
                i += 1;
                break;
            case PackFail:
                printf("Packet Start Not Present\n");
                PrintBuffer("sent:", last_pack_);
                PrintBuffer("receive:", read_buffer_);
                i += 1;
                break;
            default:
                printf("Unknown Code  ");
                printf("%#X\n", code);
                i += 1;
                break;
        }
    }
    return 0;
}


void TeensyLink::ClearReadBuff() {
    for(int i = 0; i < max_packet_size_; ++i){
        read_buffer_[i] = 0x00;
    }
}

void TeensyLink::ClearWriteBuff() {
    for(int i = 0; i < max_packet_size_; ++i){
        write_buffer_[i] = 0x00;
    }
    packet_size_ = 0;
}

void TeensyLink::ClearRequestBuff() {
    for(int i = 0; i < 1024; ++i){
        request_buffer_[i] = 0x00;
    }
    request_buffer_first_empty_ = 0;
}

// The two data bytes sent with a SetRaw command, or nullptr for commands sent
// with two NULL bytes.
const unsigned char* TeensyLink::OutgoingData(unsigned char command) const {
    for (int k = 0; k < kNumMotors; ++k) {
        if (command == kSetRawMotor[k]) return motor_velocity_out_[k];
    }
    for (int k = 0; k < kNumActuators; ++k) {
        if (command == kSetRawActuator[k]) return actuator_velocity_out_[k];
    }
    if (command == SetRaw6) return goniometer_velocity_out_;
    return nullptr;
}

//Write a command to a packet
//Creating a packet if one does not already exist
void TeensyLink::AddToPacket(unsigned char command) {
    if(packet_size_ == 0) {
        write_buffer_[0] = 0xFF; //We open all packets with a 0xFF
        packet_size_ = 1;
    }
    //We write the command and then follow it with its two data bytes (or two NULL bytes)
    const unsigned char* data = OutgoingData(command);
    write_buffer_[packet_size_] = command;
    write_buffer_[packet_size_+1] = data ? data[0] : 0x00;
    write_buffer_[packet_size_+2] = data ? data[1] : 0x00;
    packet_size_ = packet_size_ + 3;
}


//Write the requested command into the request buffer 
int TeensyLink::Request(unsigned char command) {
    if(request_buffer_first_empty_ >= 1024) {
        std::cout << "Request buffer full\n";
        return -1;
    }
    else {
        request_buffer_[request_buffer_first_empty_] = command;
        request_buffer_first_empty_ += 1;
        return 0;
    }
}

void TeensyLink::SendAllRequests() {
    for(int i = 0; i < request_buffer_first_empty_; ++i) {
        AddToPacket(request_buffer_[i]);
    }
    WriteMessage();
    ClearRequestBuff();
}
