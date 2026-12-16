// TeensyLink.h (was SerialPort.h)
// USB serial link to the robot's Teensy. The byte protocol is defined in Commands.h,
// which must match robot/firmware/Commands.h. All multi-byte values are big-endian.
#ifndef TEENSY_LINK_H_INCLUDE_GUARD
#define TEENSY_LINK_H_INCLUDE_GUARD

// C library headers
#include <stdio.h>
#include <string.h>

// Linux headers
#include <fcntl.h> // Contains file controls like O_RDWR
#include <errno.h> // Error integer and strerror() function
#include <termios.h> // Contains POSIX terminal control definitions
#include <unistd.h> // write(), read(), close()

//Macro headers
#include "Commands.h"
#include "ErrorCodes.h"

#include "Decode.h"

namespace Comms
{
    constexpr int kNumMotors = 3;         // Wheel motors
    constexpr int kNumActuators = 3;      // Levelling linear actuators
    constexpr int kNumAccelerometers = 6; // The protocol has 6; the robot reads 0-2
    constexpr int kNumStepCounters = 7;   // Motors 0-2, actuators 0-2, goniometer

    // Index of the goniometer in the step counters.
    constexpr int kGoniometerStepIndex = 6;

    // Command bytes for each numbered device, in index order.
    constexpr unsigned char kSetRawMotor[kNumMotors] = {SetRaw0, SetRaw1, SetRaw2};
    constexpr unsigned char kSetRawActuator[kNumActuators] = {SetRaw3, SetRaw4, SetRaw5};
    constexpr unsigned char kAccWr[kNumAccelerometers] = {Acc0Wr, Acc1Wr, Acc2Wr, Acc3Wr, Acc4Wr, Acc5Wr};
    constexpr unsigned char kStepWr[kNumStepCounters] = {Step0Wr, Step1Wr, Step2Wr, Step3Wr,
                                                         Step4Wr, Step5Wr, Step6Wr};

    // One accelerometer reading as received: x, y, z, two bytes each.
    struct AccelBytes
    {
        unsigned char x[2], y[2], z[2];
    };
    static_assert(sizeof(AccelBytes) == 6, "AccelBytes must be the 6 payload bytes in order");

    class TeensyLink
    {
        public:
            TeensyLink(int device_id_target);

            // 2026-12-17: look for the board (again) on all ports. Returns true if it was found;
            // otherwise no port is open (teensy_ < 0) and nothing is sent or received.
            bool Search();
            bool Connected() const { return teensy_ >= 0; }
            // steady_clock seconds when the last reading arrived from the board, 0 if none did
            double LastDataTime() const { return last_data_s_; }
            // Called while Search() waits (the robot loop's watchdog must not take it for a hang)
            static void (*while_waiting_)();

            static int max_packet_size_;
            int packet_size_;
            void OpenPort();
            void ClosePort();
            int ReadMessage();
            void WriteMessage();
            void SendAllRequests();
            void AddToPacket(unsigned char command);
            int Request(unsigned char command);

            int teensy_ = -1;

            // Outgoing velocities, set before requesting SetRaw0-6.
            unsigned char motor_velocity_out_[kNumMotors][2];       // SetRaw0-2
            unsigned char actuator_velocity_out_[kNumActuators][2]; // SetRaw3-5
            unsigned char goniometer_velocity_out_[2];              // SetRaw6

            // Incoming values, filled in by ReadMessage().
            unsigned char motor_velocity_in_[kNumMotors][2];        // Raw0Wr-Raw2Wr
            unsigned char actuator_velocity_in_[kNumActuators][2];  // Raw3Wr-Raw5Wr
            unsigned char goniometer_velocity_in_[2];               // Raw6Wr
            AccelBytes accelerometer_in_[kNumAccelerometers];       // Acc0Wr-Acc5Wr
            unsigned char runtime_in_[4];                           // RUNTIME
            unsigned char step_count_in_[kNumStepCounters][4] = {}; // Step0Wr-Step6Wr
            // GLimWr (firmware >= 3): 0 until a reply arrives, then 0x80 | raw bits.
            unsigned char gonio_limit_in_[1] = {0};

            // The device being talked to, from its ID reply. 0 until one arrives
            // (the robot's Teensy is 128).
            unsigned char device_id_ = 0;
            unsigned char device_firmware_v_ = 0;
            int device_file_index_ = 0;

        private:
            int device_id_target_;
            double last_data_s_ = 0.0;
            bool Identify();
            static void Wait(int microseconds);

            // Where the payload of each incoming data reply is stored.
            struct IncomingField
            {
                unsigned char code;
                unsigned char* dest;
                int length;
                int accelerometer; // Accelerometer index, or -1
            };
            static constexpr int kNumIncomingFields =
                1 + kNumStepCounters + kNumAccelerometers + kNumMotors + kNumActuators + 1 + 1;
            IncomingField incoming_fields_[kNumIncomingFields];
            void BuildIncomingTable();
            const IncomingField* FindIncoming(unsigned char code) const;
            const unsigned char* OutgoingData(unsigned char command) const;

            unsigned char write_buffer_ [128];
            unsigned char read_buffer_ [128];
            unsigned char last_pack_ [128];
            unsigned char request_buffer_ [1024];
            int request_buffer_first_empty_ = 0;

            void ClearReadBuff();
            void ClearWriteBuff();
            void ClearRequestBuff();
            void PrintBuffer(const char* label, const unsigned char* buffer);
    };
}

#endif
