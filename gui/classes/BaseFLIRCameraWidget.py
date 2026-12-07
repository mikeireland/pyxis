#!/usr/bin/env python
from __future__ import print_function, division
import time
import json
import numpy as np
import cv2
from RawWidget import RawWidget
from sliders import FloatSlider
from client_socket import ClientSocket # Local fix 2026-12-08: FSM socket with a timeout

try:
    from PyQt5.QtWidgets import QWidget, QPushButton, QHBoxLayout, \
        QVBoxLayout, QGridLayout, QLabel, QLineEdit
    from PyQt5.QtCore import QTimer, QPoint, Qt, QSize
    from PyQt5.QtGui import QPixmap, QImage, QPainter
except:
    print("Please install PyQt5.")
    raise UserWarning

import zmq

""" QT class for holding the camera feed """
class FeedLabel(QLabel):
    def __init__(self, img, point_ls, offset, owner=None):
        super(FeedLabel, self).__init__()
        self.pixmap = QPixmap(img)
        self.dims = QSize(100,100) # Local fix 2026-12-08: was a tuple; paintEvent calls .width()
        self.offset = offset
        self.point_ls = point_ls #List of points to draw over feed
        self.binning_flag = 0
        self.owner = owner

    def paintEvent(self, event):

        size = self.size()
        painter = QPainter(self)
        point = QPoint(0,0)
        scaledPix = self.pixmap.scaled(size, Qt.KeepAspectRatio, transformMode = Qt.FastTransformation)
        # start painting the label from left upper corner
        point.setX(int((size.width() - scaledPix.width())/2))
        point.setY(int((size.height() - scaledPix.height())/2))
        painter.drawPixmap(point, scaledPix)
        x = point.x()
        y = point.y()
        width = scaledPix.width()/self.dims.width()
        height = scaledPix.height()/self.dims.height()

        # Draw points if needed
        # if len(self.point_ls) > 0:
        #     for point in self.point_ls:
        #         px = point.x() - self.offset.x()
        #         py = point.y() - self.offset.y()
        #         if self.binning_flag:
        #             px /= 2
        #             py /= 2
                    
        #         y1 = y + height*py
        #         x1 = x + width*px

        #         painter.drawEllipse(QPoint(int(x1),int(y1)),3,3) #Point as a 3x3 circle

        # Draw dynamic points (alpha_t and expected_alpha_t)
        if self.owner:
            if getattr(self.owner, "alpha_t_point", None):
                point = self.owner.alpha_t_point
                px = point.x() - self.offset.x()
                py = point.y() - self.offset.y()
                if self.binning_flag:
                    px /= 2
                    py /= 2
                    
                y1 = y + height*py
                x1 = x + width*px
                painter.setBrush(Qt.red)
                painter.setPen(Qt.red)
                painter.drawEllipse(QPoint(int(x1),int(y1)),3,3)
            if getattr(self.owner, "expected_alpha_t_point", None):
                point = self.owner.expected_alpha_t_point
                px = point.x() - self.offset.x()
                py = point.y() - self.offset.y()
                if self.binning_flag:
                    px /= 2
                    py /= 2
                    
                y1 = y + height*py
                x1 = x + width*px
                painter.setBrush(Qt.red)
                painter.setPen(Qt.red)
                painter.drawLine(int(x1-2), int(y1-2), int(x1+2), int(y1+2))
                painter.drawLine(int(x1-2), int(y1+2), int(x1+2), int(y1-2))

    def changePixmap(self, img):
        self.dims = img.size()
        self.pixmap = QPixmap(img)
        self.repaint()

""" QT Class for the camera feed window """
class FeedWindow(QWidget):
    def __init__(self, name, contrast_min, contrast_max, point_ls=[], offset=QPoint(0,0), owner=None):
        super(FeedWindow, self).__init__()

        # Label
        self.resize(900, 500)
        self.setWindowTitle("%s Camera Feed"%name)
        hbox = QHBoxLayout()
        self.cam_feed = FeedLabel("assets/camtest1.png",point_ls,offset, owner=owner)
        self.binning_flag = 0

        mainvbox = QVBoxLayout()

        hbox.addWidget(self.cam_feed)
        hbox.addSpacing(50)

        vbox = QVBoxLayout()
        vbox.addStretch()
        hbox2 = QHBoxLayout()
        self.binning_button = QPushButton("Binning", self)
        self.binning_button.setCheckable(True)
        self.binning_button.setFixedWidth(200)
        self.binning_button.clicked.connect(self.set_binning)

        #Default feed window is to bin!
        self.binning_button.setChecked(True)
        self.set_binning()
        
        hbox2.addWidget(self.binning_button)
        vbox.addLayout(hbox2)
        vbox.addStretch()

        # Buttons to set the scaling
        hbox2 = QHBoxLayout()
        self.linear_button = QPushButton("Linear Scaling", self)
        self.linear_button.setCheckable(True)
        self.linear_button.setFixedWidth(200)
        self.linear_button.clicked.connect(self.set_linear_func)
        hbox2.addWidget(self.linear_button)
        vbox.addLayout(hbox2)
        vbox.addStretch()
        hbox2 = QHBoxLayout()
        self.asinh_button = QPushButton("Asinh Scaling", self)
        self.asinh_button.setCheckable(True)
        self.asinh_button.setFixedWidth(200)
        self.asinh_button.clicked.connect(self.set_asinh_func)
        hbox2.addWidget(self.asinh_button)
        vbox.addLayout(hbox2)
        vbox.addStretch()

        hbox.addLayout(vbox)

        mainvbox.addLayout(hbox)
        mainvbox.addSpacing(20)
        # Contrast slider
        self.contrast = FloatSlider("Contrast", contrast_min, contrast_max, 1.0, mainvbox)

        self.setLayout(mainvbox)
        self.image_func = self.linear_func

    def set_binning(self):
        if self.binning_button.isChecked():
            self.binning_flag = 1
            self.cam_feed.binning_flag = 1
        else:
            self.binning_flag = 0
            self.cam_feed.binning_flag = 0

    def set_linear_func(self):
        self.linear_button.setChecked(True)
        self.asinh_button.setChecked(False)
        self.image_func = self.linear_func

    def set_asinh_func(self):
        self.asinh_button.setChecked(True)
        self.linear_button.setChecked(False)
        self.image_func = self.asinh_func

    """Asinh function does not work!"""
    def asinh_func(self,image):
        #A = 16
        #B = 16
        #bias = np.percentile(image[0:3],30)
        #noise = 1.48*np.median(image[0:3]-bias)
        #scaled = np.arcsinh( A* (image - bias)/noise) + B
        A0 = 16
        scaled = A0*np.arcsinh(image/A0)
        return scaled.astype("uint8")

    def linear_func(self,image):
        return image


""" Main camera GUI class for FLIR cameras """
class BaseFLIRCameraWidget(RawWidget):
    FSM_TIMEOUT = 5000 # ms; reply timeout for commands to the FSM (Local fix 2026-12-08)

    def __init__(self, config, IP='127.0.0.1', parent=None):

        super(BaseFLIRCameraWidget,self).__init__(config,IP,parent)

        # Local fix 2026-12-08: was a raw zmq REQ socket with no receive timeout, so Start Align
        # (CoarseMetCameraWidget) froze the GUI forever when the FSM was down, and after one
        # failure the REQ socket could not send again. ClientSocket has a timeout and rebuilds
        # the socket after an error. FSM_address ("tcp://IP:port") is set by gui_main.
        fsm_address = config.get("FSM_address", "tcp://127.0.0.1:4190")
        fsm_ip, fsm_port = fsm_address.split("://", 1)[-1].rsplit(":", 1)
        self.fsm_socket = ClientSocket(IP=fsm_ip, Port=fsm_port, TIMEOUT=self.FSM_TIMEOUT)

        self.feed_refresh_time = int(config["feed_refresh_time"]*1000)
        self.compression_param = config["compression_param"]
        contrast_min = config["contrast_limits"][0]
        contrast_max = config["contrast_limits"][1]

        self.USB_hub = config["USB_hub"]
        self.USB_port = config["USB_port"]

        self.alpha_t_point = None
        self.expected_alpha_t_point = None

        #Read in coarse metrology camera parameters
        if self.prefix == "CM":
            beta = float(config["beta"])  
            gamma = float(config["gamma"])  
            x0_x = float(config["x0"][0])
            x0_y = float(config["x0"][1])
            alpha_c_x = float(config["alpha_c"][0])
            alpha_c_y = float(config["alpha_c"][1])
            self.get_alignerr_cmd = f'%s.getAlignmentError {beta},{gamma},{{"x":{x0_x},"y":{x0_y}}},{{"x":{alpha_c_x},"y":{alpha_c_y}}}'%self.prefix
            

        # Set points to draw over camera feed
        target_list = config["annotated_point_list"]
        target_qpoint_list = []
        if len(target_list) > 0:
            for target in target_list:
                target_qpoint = QPoint(target[0],target[1])
                target_qpoint_list.append(target_qpoint)

        offset = QPoint(config["offset"][0],config["offset"][1])

        self.feed_window = FeedWindow(self.name, contrast_min, contrast_max, target_qpoint_list, offset, owner=self)

        hbox0 = QHBoxLayout()
        vbox0 = QVBoxLayout()

        # Grid of camera configurations
        config_grid = QGridLayout()
        config_grid.setColumnMinimumWidth(1,30)
        config_grid.setVerticalSpacing(10)

        # Width of ROI
        hbox = QHBoxLayout()
        lbl = QLabel('Width: ', self)
        self.width_edit = QLineEdit("")
        self.width_edit.setFixedWidth(120)
        hbox.addWidget(lbl)
        hbox.addSpacing(10)
        hbox.addWidget(self.width_edit)
        hbox.addSpacing(20)
        config_grid.addLayout(hbox,0,0)

        # X offset of ROI
        hbox = QHBoxLayout()
        lbl = QLabel('X Offset: ', self)
        self.xoffset_edit = QLineEdit("")
        self.xoffset_edit.setFixedWidth(120)
        hbox.addWidget(lbl)
        hbox.addSpacing(10)
        hbox.addWidget(self.xoffset_edit)
        hbox.addSpacing(20)
        config_grid.addLayout(hbox,1,0)

        # Exposure time
        hbox = QHBoxLayout()
        lbl = QLabel('Exposure Time: ', self)
        self.expT_edit = QLineEdit("")
        self.expT_edit.setFixedWidth(120)
        hbox.addWidget(lbl)
        hbox.addSpacing(10)
        hbox.addWidget(self.expT_edit)
        hbox.addSpacing(20)
        config_grid.addLayout(hbox,2,0)

        # Black level
        hbox = QHBoxLayout()
        lbl = QLabel('Black Level: ', self)
        self.BL_edit = QLineEdit("")
        self.BL_edit.setFixedWidth(120)
        hbox.addWidget(lbl)
        hbox.addSpacing(10)
        hbox.addWidget(self.BL_edit)
        hbox.addSpacing(20)
        config_grid.addLayout(hbox,2,1)

        # Height
        hbox = QHBoxLayout()
        lbl = QLabel('Height: ', self)
        self.height_edit = QLineEdit("")
        self.height_edit.setFixedWidth(120)
        hbox.addWidget(lbl)
        hbox.addSpacing(10)
        hbox.addWidget(self.height_edit)
        hbox.addSpacing(20)
        config_grid.addLayout(hbox,0,1)

        # Y offset
        hbox = QHBoxLayout()
        lbl = QLabel('Y Offset: ', self)
        self.yoffset_edit = QLineEdit("")
        self.yoffset_edit.setFixedWidth(120)
        hbox.addWidget(lbl)
        hbox.addSpacing(10)
        hbox.addWidget(self.yoffset_edit)
        hbox.addSpacing(20)
        config_grid.addLayout(hbox,1,1)

        # Gain
        hbox = QHBoxLayout()
        lbl = QLabel('Gain: ', self)
        self.gain_edit = QLineEdit("")
        self.gain_edit.setFixedWidth(120)
        hbox.addWidget(lbl)
        hbox.addSpacing(10)
        hbox.addWidget(self.gain_edit)
        hbox.addSpacing(20)
        config_grid.addLayout(hbox,2,2)

        # Buffer size
        hbox = QHBoxLayout()
        lbl = QLabel('Buffer size: ', self)
        self.buffersize_edit = QLineEdit("")
        self.buffersize_edit.setFixedWidth(120)
        hbox.addWidget(lbl)
        hbox.addSpacing(10)
        hbox.addWidget(self.buffersize_edit)
        hbox.addSpacing(20)
        config_grid.addLayout(hbox,0,2)

        # Number of frames to save per FITS
        hbox = QHBoxLayout()
        lbl = QLabel('Frames per save: ', self)
        self.numframes_edit = QLineEdit("1")
        self.numframes_edit.setFixedWidth(120)
        hbox.addWidget(lbl)
        hbox.addSpacing(10)
        hbox.addWidget(self.numframes_edit)
        hbox.addSpacing(20)
        config_grid.addLayout(hbox,1,2)

        vbox0.addLayout(config_grid)

        # Save directory line
        vbox0.addSpacing(20)
        hbox = QHBoxLayout()
        lbl = QLabel('Save Directory: ', self)
        self.save_dir_line_edit = QLineEdit("./")
        hbox.addWidget(lbl)
        hbox.addSpacing(10)
        hbox.addWidget(self.save_dir_line_edit)
        hbox.addSpacing(20)
        self.coadd_flag = 0
        self.coadd_button = QPushButton("Coadd Frames", self)
        self.coadd_button.setCheckable(True)
        self.coadd_button.clicked.connect(self.set_coadd)
        hbox.addWidget(self.coadd_button)
        vbox0.addLayout(hbox)

        hbox0.addLayout(vbox0)
        self.mainPanel.addLayout(hbox0)

        ############ SIDE PANEL ####################

        hbox = QHBoxLayout()
        hbox.addSpacing(50)
        self.Connect_button = QPushButton("Connect", self)
        self.Connect_button.setCheckable(True)
        self.Connect_button.setFixedWidth(200)
        self.Connect_button.clicked.connect(self.connect_camera)
        hbox.addWidget(self.Connect_button)
        hbox.addSpacing(50)
        self.sidePanel.addLayout(hbox)

        # Button to toggle the USB power
        hbox = QHBoxLayout()
        self.toggle_USB_button = QPushButton("Toggle USB Port", self)
        self.toggle_USB_button.setFixedWidth(200)
        self.toggle_USB_button.clicked.connect(self.toggle_USB)
        hbox.addWidget(self.toggle_USB_button)
        self.sidePanel.addLayout(hbox)

        hbox = QHBoxLayout()
        self.run_button = QPushButton("Start Camera", self)
        self.run_button.setCheckable(True)
        self.run_button.setFixedWidth(200)
        self.run_button.clicked.connect(self.run_camera)
        hbox.addWidget(self.run_button)
        self.sidePanel.addLayout(hbox)

        hbox = QHBoxLayout()
        self.Reconfigure_button = QPushButton("Reconfigure", self)
        self.Reconfigure_button.setFixedWidth(200)
        self.Reconfigure_button.clicked.connect(self.reconfigure_camera)
        hbox.addWidget(self.Reconfigure_button)
        self.sidePanel.addLayout(hbox)

        hbox = QHBoxLayout()
        self.Camera_button = QPushButton("Start Feed", self)
        self.Camera_button.setCheckable(True)
        self.Camera_button.setFixedWidth(200)
        self.Camera_button.clicked.connect(self.camera_feed)
        self.stop_on_close(self.feed_window, self.Camera_button, "Start Feed") # X on the feed window stops the feed
        hbox.addWidget(self.Camera_button)
        self.sidePanel.addLayout(hbox)

        self.feedtimer = QTimer()

    """ Activated when "Refresh" is hit: ask for status and update configuration parameters """
    def refresh_click(self):
        self.ask_for_status()
        self.get_params()

    """Ask for the status of the server """
    def ask_for_status(self):
        response = self.socket.send_command("%s.status"%self.prefix)
        if (self.socket.connected):
            # Extract the camstate from the response json
            try:
                response_json = json.loads(response)
            except json.JSONDecodeError:
                self.response_label.append("Error decoding JSON from: %s"%response)
                return
            camstate = response_json.get("camstate", "Unknown")
            if camstate == "Camera Not Connected!":
                self.Connect_button.setChecked(False)
                self.Connect_button.setText("Connect")
                self.run_button.setChecked(False)
                self.run_button.setText("Start Camera")
            elif camstate == "Camera Connecting":
                self.Connect_button.setChecked(True)
                self.Connect_button.setText("Disconnect")
                self.run_button.setChecked(False)
                self.run_button.setText("Start Camera")
            elif camstate == "Camera Reconfiguring":
                self.Connect_button.setChecked(True)
                self.Connect_button.setText("Disconnect")
                self.run_button.setChecked(False)
                self.run_button.setText("Start Camera")
            elif camstate == "Camera Stopping":
                self.Connect_button.setChecked(True)
                self.Connect_button.setText("Disconnect")
                self.run_button.setChecked(False)
                self.run_button.setText("Start Camera")
            elif camstate == "Camera Waiting":
                self.Connect_button.setChecked(True)
                self.Connect_button.setText("Disconnect")
                self.run_button.setChecked(False)
                self.run_button.setText("Start Camera")
            else:
                self.Connect_button.setChecked(True)
                self.Connect_button.setText("Disconnect")
                self.run_button.setChecked(True)
                self.run_button.setText("Stop Camera")

            self.status_light = "assets/green.svg"
            self.svgWidget.load(self.status_light)
            self.response_label.append(response)
            self.status_text = "Socket Connected"
            self.status_label.setText(self.status_text)
            # The parameter boxes start empty: fill them from the camera the first time it answers
            if self.params_missing():
                self.get_params(only_empty=True)

        else:
            self.response_label.append(response)
            self.status_light = "assets/red.svg"
            self.status_text = "Socket Not Connected"
            self.status_label.setText(self.status_text)
            self.svgWidget.load(self.status_light)

    """ The configuration boxes, in the order reconfigure_all needs them """
    def param_edits(self):
        return [self.width_edit, self.height_edit, self.xoffset_edit, self.yoffset_edit, self.expT_edit,
                self.gain_edit, self.BL_edit, self.buffersize_edit, self.save_dir_line_edit]

    """ True if any configuration box is empty """
    def params_missing(self):
        return any(not edit.text().strip() for edit in self.param_edits())

    """ Request and update all configuration parameters. Returns True if the boxes were filled.
        only_empty=True fills only empty boxes (Refresh overwrites all). """
    def get_params(self, only_empty=False):

        if (self.socket.connected):

            response = self.socket.send_command("%s.getparams"%self.prefix)

            try:
                response_dict = json.loads(response)
                keys = ["width", "height", "offsetX", "offsetY", "exptime", "gain", "blacklevel", "buffersize", "savedir"]
                values = [str(response_dict[k]) for k in keys]
                for edit, value in zip(self.param_edits(), values):
                    if not (only_empty and edit.text().strip()): # only_empty: keep what the user typed
                        edit.setText(value)
                return True
            except (ValueError, TypeError, KeyError):
                # e.g. a timeout message instead of JSON
                print("Could not read camera parameters: %s"%response)
        return False

    """ Connect the camera function"""
    def connect_camera(self):

        if self.Connect_button.isChecked():
            self.Connect_button.setText("Disconnect")
            print("Camera is now Connected")
            # self.send_to_server("%s.connect"%self.prefix)
            self.socket.send_command("%s.connect"%self.prefix, rcvtimeo=self.SLOW_TIMEOUT)
            time.sleep(2)
            self.get_params()

        elif self.run_button.isChecked():
            self.Connect_button.setChecked(True)
            print("Can't Disconnect; Camera Running")

        else:
            self.Connect_button.setText("Connect")
            print("Disconnecting Camera")
            # self.send_to_server("%s.disconnect"%self.prefix)
            self.socket.send_command("%s.disconnect"%self.prefix, rcvtimeo=self.SLOW_TIMEOUT)

    def toggle_USB(self):
        if self.Connect_button.isChecked():
            print("Disconnect Camera First!")
            self.response_label.append("Toggle USB Port not sent: disconnect the camera first.")
        else:
            # The server switches the port off and on and waits for the camera to come back (about 6 s)
            self.send_to_server('%s.resetUSBPort "%s", "%s"'%(self.prefix,self.USB_hub,self.USB_port), rcvtimeo=self.SLOW_TIMEOUT)
        return 

    """ Reconfigure the camera"""
    def reconfigure_camera(self):
        if self.Connect_button.isChecked():
            if self.run_button.isChecked():
                print("Camera currently running!")
                self.response_label.append("Camera currently running! Press Stop Camera before Reconfigure.")
            else:
                # Fill any box left empty with the camera's current value, so only the edited boxes change
                if self.params_missing():
                    self.get_params(only_empty=True)
                if self.params_missing():
                    self.response_label.append("Reconfigure not sent: some parameter boxes are empty and the camera did not answer. Press Refresh.")
                    return
                response_dict = {}
                try:
                    response_dict["width"] = int(self.width_edit.text())
                    response_dict["height"] = int(self.height_edit.text())
                    response_dict["offsetX"] = int(self.xoffset_edit.text())
                    response_dict["offsetY"] = int(self.yoffset_edit.text())
                    response_dict["exptime"] = float(self.expT_edit.text())
                    response_dict["gain"] = float(self.gain_edit.text())
                    response_dict["blacklevel"] = float(self.BL_edit.text())
                    response_dict["buffersize"] = int(self.buffersize_edit.text())
                except ValueError as error:
                    self.response_label.append("Reconfigure not sent: a parameter is not a number (%s)"%error)
                    return
                response_dict["savedir"] = self.save_dir_line_edit.text()
                print("Reconfiguring Camera")

                response_str = json.dumps(response_dict)
                self.send_to_server("%s.reconfigure_all %s"%(self.prefix,response_str), rcvtimeo=self.SLOW_TIMEOUT)

        else:
            print("CAMERA NOT CONNECTED")

        return

    """ Start the camera taking frames """
    def run_camera(self):

        if self.Connect_button.isChecked():
            if self.run_button.isChecked():
                self.run_button.setText("Stop Camera")
                print("Starting Camera")
                num_frames = str(self.numframes_edit.text())
                self.send_to_server("%s.start %s,%s"%(self.prefix,num_frames,self.coadd_flag))
            else:
                self.run_button.setText("Start Camera")
                print("Stopping Camera")
                self.send_to_server("%s.stop"%self.prefix, rcvtimeo=self.SLOW_TIMEOUT)

        else:
            self.run_button.setChecked(False)
            print("CAMERA NOT CONNECTED")

    """ Start the feed """
    def camera_feed(self):
        # Only one refresh loop: every click used to start another one (more and more frame requests)
        if getattr(self, "_feed_loop_running", False):
            return
        self._feed_loop_running = True
        time.sleep(1)
        self.auto_feed_updater()
        return

    """ Function to update feed at a given rate """
    def auto_feed_updater(self):
        self.refresh_camera_feed()
        self.feedtimer.singleShot(self.feed_refresh_time, self.auto_feed_updater)
        return

    """ Update the feed with a new frame"""
    def refresh_camera_feed(self):

        if self.Connect_button.isChecked():
            if self.run_button.isChecked():
                if self.Camera_button.isChecked():
                    # Refresh camera
                    self.feed_window.show()
                    self.Camera_button.setText("Stop Feed")

                    self.get_new_frame()

                else:
                    self.Camera_button.setText("Start Feed")
            else:
                self.Camera_button.setChecked(False)
                self.Camera_button.setText("Start Feed")
        else:
            self.Camera_button.setChecked(False)
            self.Camera_button.setText("Start Feed")

    """ Fetch the next frame for the feed """
    def get_new_frame(self):
        # Get image from camera server
        response = self.socket.send_command("%s.getlatestimage %s,%s"%(self.prefix,self.compression_param,self.feed_window.binning_flag))
        # Load the data
        try:
            data = json.loads(json.loads(response))
            compressed_data = np.array(data["Image"]["data"], dtype=np.uint8)
        except (ValueError, TypeError, KeyError):
            # Not an image (e.g. "Camera not running!" right after Stop, or a timeout message): skip this frame
            return
        # Decode the compressed data
        img_data = cv2.imdecode(compressed_data, cv2.IMREAD_UNCHANGED)
        # Turn to 8 bit image. Note that we need to explicitly cast the image data to a float in new numpy versions.
        # There is probably a simpler way to do this!
        if img_data is None:
            print("No image data received!")
            return
        
        try:
            img_data = np.clip(img_data.astype(np.float32)*self.feed_window.contrast.getValue(), 0, 255, img_data.astype(np.float32))
            img_data = img_data.astype(np.uint8)
            # Apply scaling transform
            img_data = self.feed_window.image_func(img_data)
            # Convert to QT and send to feed
            # Give Qt the row length: otherwise it assumes rows padded to 4 bytes, and odd widths
            # (e.g. 250 px when binned) come out sheared with garbage at the bottom.
            img_data = np.ascontiguousarray(img_data)
            qimg = QImage(img_data.data, data["Image"]["cols"], data["Image"]["rows"], img_data.strides[0], QImage.Format_Grayscale8)
            self.feed_window.cam_feed.changePixmap(qimg)
        except Exception as e:
            print(f"Error processing image into 8 bit: {e}")
            return

        # Update the alpha_t point from coarse metrology camera if it exists
        if self.prefix == "CM":
            try:
                response = self.socket.send_command(self.get_alignerr_cmd)
                result = json.loads(response)
                alpha_t_pix = result["alpha_t"]
                expected_alpha_t_pix = result["exp_alpha_t"] 

                # Convert to QPoint 
                width = int(self.width_edit.text())
                height = int(self.height_edit.text())
                # Local fix 2026-12-08: QPoint needs ints in PyQt5 5.15 (floats raised TypeError every frame)
                self.alpha_t_point = QPoint(int(round(width/2 + float(alpha_t_pix["x"]))), int(round(height/2 + float(alpha_t_pix["y"]))))
                self.expected_alpha_t_point = QPoint(int(round(width/2. + float(expected_alpha_t_pix["x"]))), int(round(height/2. + float(expected_alpha_t_pix["y"]))))
                # print(f"Alpha_t: {self.alpha_t_point}, Expected alpha_t: {self.expected_alpha_t_point}",
                #     time.strftime("%Y-%m-%d %H:%M:%S"))
                self.feed_window.cam_feed.repaint()
            except Exception as e:
                print(f"Cannot fetch alpha_t and expected alpha_t: {e}")
                self.alpha_t_point = None
                self.expected_alpha_t_point = None

    """ Are we coadding? """
    def set_coadd(self):
        if self.coadd_button.isChecked():
            self.coadd_flag = 1
        else:
            self.coadd_flag = 0
