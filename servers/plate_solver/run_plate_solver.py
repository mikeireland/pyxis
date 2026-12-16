"""
Plate solves a given file (from the command line), and returns an AltAz attitude quaternion

Uses Tetra3 and astrometry.net programs to solve
"""
import os, sys
import time
import conversion
import tetra3 as t3
from astropy.io import fits
import subprocess as sp
import glob
import numpy as np
import pytomlpp
import glob
import zmq
import json, sep
from commander import commander
from lazy_pirate import LazyPirateClient
from enum import Enum

"""
Function that takes a list of star positions and creates a .axy file for Astrometry.net

INPUTS
filename: filename to write .axy file to
x = x coordinates of stars
y = y coordinates of stars
depth = number of stars to match to
scale_bounds = min/max of FOV of camera in degrees
"""

def writeANxy(filename, x, y, dim, depth=10, scale_bounds = (0.,0.), ref_pix = (None,None), est_pos_flag = 0, est_pos = (0,0,10)):

    if ref_pix == (None,None):
        ref_pix = (dim[0]//2+0.5,dim[1]//2+0.5)

    #Create FITS BINTABLE columns
    colX = fits.Column(name='X', format='1D', array=x)
    colY = fits.Column(name='Y', format='1D', array=y)
    cols = [colX, colY]

    #Create the BinTableHDU
    tbhdu = fits.BinTableHDU.from_columns(cols)
    prihdr = fits.Header()

    #Create keywords
    prihdr['AN_FILE'] = ('XYLS', 'Astrometry.net file type')
    prihdr['IMAGEW'] = (dim[0],'image width')
    prihdr['IMAGEH'] = (dim[1],'image height')
    prihdr['ANRUN'] = (True, 'Solve this field!')
    prihdr['ANVERUNI'] = (True, 'Uniformize field during verification')
    prihdr['ANVERDUP'] = (False, 'Deduplicate field during verification')
    prihdr['ANAPPL1'] = (scale_bounds[0]/dim[0]*3600,'scale: arcsec/pixel min')
    prihdr['ANAPPU1'] = (scale_bounds[1]/dim[0]*3600,'scale: arcsec/pixel max')
    prihdr['ANTWEAK'] = (True, 'Tweak: yes please!')
    prihdr['ANTWEAKO'] = (2, 'Tweak order')
    #prihdr['ANSOLVED'] = ('./%s.solved'%filename,'solved output file')
    #prihdr['ANMATCH']  = ('./%s.match'%filename, 'match output file')
    #prihdr['ANRDLS']   = ('./%s.rdls'%filename, 'ra-dec output file')
    prihdr['ANWCS']    = ('./%s.wcs'%filename, 'WCS header output filename')
    #prihdr['ANCORR']   = ('./%s.corr'%filename, 'Correspondences output filename')
    prihdr['ANDPL1']   = (1, 'no comment')
    prihdr['ANDPU1']   = (depth, 'no comment')
    prihdr['ANCRPIX1']   = (ref_pix[0], 'set the WCS x reference point to the given position')
    prihdr['ANCRPIX2']   = (ref_pix[1], 'set the WCS y reference point to the given position')
    if est_pos_flag:
        prihdr['ANERA']   = (est_pos[0], 'RA center estimate (deg)')
        prihdr['ANEDEC']   = (est_pos[1], 'Dec center estimate (deg)')
        prihdr['ANERAD']   = (est_pos[2], 'Search radius from estimated posn (deg)')
    extension = '.axy'
    prihdu = fits.PrimaryHDU(header=prihdr)

    #Write to file
    thdulist = fits.HDUList([prihdu, tbhdu])
    thdulist.writeto(filename+extension, overwrite=True)


"""
Main function to run an image
Takes a FITS image, extracts stars, solves the field and converts into Euler angles.

INPUTS:
    img_filename = filename of the FITS image to solve
    config - configuration file
    target - target Ra and Dec
    offset - offset to reference pixel

OUTPUTS:
    Error code (1 if successful)
    Euler angles in AltAz coordinate frame of the image
"""
def run_image(img_filename,config,target,offset):
    start_time = time.perf_counter()

    prefix = os.path.basename(img_filename).split('.', 1)[0]

    folder_prefix = config["output_folder"]+"/"+prefix

    # #Open FITS
    # hdul = fits.open(str(config["path_to_data"]+"/"+img_filename))
    # img = (hdul[0].data)[0]
    # #img = hdul[0].data
    
    img = fits.getdata(str(config["path_to_data"]+"/"+img_filename))[0].astype(np.float32)
    img -= np.median(img, axis=1, keepdims=True)
    #img = nd.median_filter(img, size=(5, 5))
    # fits.writeto(str(config["path_to_data"]+"/"+img_filename.replace(".fits", "_tmp.fits") ), img, overwrite=True)

    # #Get list of positions (extract centroids) via Tetra3
    # lst = t3.get_centroids_from_image(img,bg_sub_mode=config["Tetra3"]["bg_sub_mode"],
    #                                       sigma_mode=config["Tetra3"]["sigma_mode"],
    #                                       filtsize=config["Tetra3"]["filt_size"])

    #Edited by Qianhui: Get a list of positions via Source Extractor instead of Tetra3
    bkg = sep.Background(img)
    img_sub = img - bkg
    filter_list = config["SExtractor"]["filter_kernel"]
    
    lst = sep.extract(img_sub, 
                      thresh=config["SExtractor"]["thresh"], 
                      err=bkg.globalrms, 
                      minarea=config["SExtractor"]["minarea"], 
                      filter_kernel=np.array(filter_list), 
                      deblend_cont=config["SExtractor"]["deblend_cont"])
    print("Found %d sources"%len(lst))
    # sort the list of sources based on the flux
    flux = lst['flux']
    sort_indices = np.argsort(flux)[::-1] 
    lst = lst[sort_indices]
    
    # If no extraction, return error
    if len(lst) == 0:
        print("COULD NOT EXTRACT STARS")
        return (0,np.array([0,0,0]))

    #Write .axy file for astrometry.net
    writeANxy(folder_prefix, lst['x'], lst['y'], dim=img.T.shape,
              depth=config["Astrometry"]["depth"],
              scale_bounds=(config["Astrometry"]["FOV_min"],
                            config["Astrometry"]["FOV_max"]),
              ref_pix=(config["Astrometry"]["ref_pix_x"]+offset[0],
                       config["Astrometry"]["ref_pix_y"]+offset[1]),
              est_pos_flag=config["Astrometry"]["estimate_position"]["flag"],
              est_pos=(config["Astrometry"]["estimate_position"]["ra"],
                       config["Astrometry"]["estimate_position"]["dec"],
                       config["Astrometry"]["estimate_position"]["rad"]))

    #remove previous results if they exist
    if (os.path.exists("%s.wcs"%folder_prefix)):
        os.remove("%s.wcs"%folder_prefix)
    
    #Run astrometry.net
    os.system("./astrometry/solver/astrometry-engine %s.axy -c astrometry.cfg"%folder_prefix)

    #If failed solve, return error
    if not(os.path.exists("%s.wcs"%folder_prefix)):
        print("DID NOT SOLVE")
        config["Astrometry"]["estimate_position"]["flag"] = 0
        return (0,np.array([0,0,0]))

    #Extract astrometry.net WCS info and print to terminal
    print("\nRESULTS:")
    os.system("./astrometry/util/wcsinfo %s.wcs| grep -E -w 'ra_center|dec_center|crval0|crval1|orientation|pixscale|fieldw|fieldh'"%folder_prefix)

    #Extract RA, DEC and POSANGLE from astrometry.net output
    output = sp.getoutput("./astrometry/util/wcsinfo %s.wcs| grep -E -w 'crval0|crval1|orientation'"%folder_prefix)
    [RA,DEC,POS] = [float(s.split(" ")[1]) for s in output.splitlines()]
    print(RA,DEC)
    config["Astrometry"]["estimate_position"]["ra"] = RA
    config["Astrometry"]["estimate_position"]["dec"] = DEC
    config["Astrometry"]["estimate_position"]["flag"] = 1

    #Convert to angles
    angles = conversion.diffRaDec2AltAz(RA,DEC,POS,target[0],target[1])
    end_time = time.perf_counter()
    print(f"\nCompleted in {end_time - start_time:0.4f} seconds")

    print(f"Angles: Az={angles[0]}, Alt={angles[1]}, PosAng={angles[2]}")

    return (1,angles)

"""
Function to convert the tip/tilt pixel offsets into a star tracker pixel offset for the plate solver.
Inputs:
    index - 1 = Dextra, 2 = Sinistra
    current_radec - tuple of (ra, dec) of previous position. 
                    Note that the estimates start of with 0,0, and so we will only guess the offset once we solve
                    and know the current ra/dec (i.e elevation)
    offset - the corrective differential pixel displacement from the tip/tilt camera
Output:
    the differential pixel offset on the star tracker camera

"""
def tt_to_plate(index,current_radec,offset):

    #Ensure we have an estimate of the ra/dec first, or else the elevation will be wrong!
    if current_radec != (0,0):
        del_x,del_y = offset

        tt_to_beam = 3.35 #1px to arcseconds
        plate_scale = 14.2
        
        #Convert t/t pixel offsets to angles
        beam_angles = np.array([del_x,del_y])*tt_to_beam
        
        #get elevation (and azimuth)
        e,a = conversion.toAltAz_rad(current_radec[0],current_radec[1])
        
        #Coordinate transform FIX SIGNS HERE!!!!
        if index == 1:
            # Dextra matrix
            M = np.array([[np.cos(e)**2, 5], [np.cos(e)*np.sin(e) + 5*np.cos(e)**2, 1]])
        elif index == 2:
            # Sinistra matrix
            M = np.array([[np.cos(e)**2, 5], [np.cos(e)*np.sin(e) + 5*np.cos(e)**2, 1]])
        
        # Invert matrix
        inv_M = np.linalg.inv(M)
        plate_angles = inv_M @ beam_angles #Angles on the star tracker
        pixel_plate_angles = plate_angles/plate_scale #convert to pixel offset
        
        return pixel_plate_angles
    
    else:
        return (0,0) # Return no offset if we haven't solved yet!


class PlateSolverState(Enum):
    IDLE = 0
    RUNNING = 1
    DISCONNECTED = 2
    ERROR = 3

ps_state = {
    "state": PlateSolverState.IDLE,
    "description": "Server initialised to IDLE",
    "timestamp": time.strftime('%Y-%m-%dT%H:%M:%S')
}

socket_clients = {}
simulation_start_time = None

def commander_status():
    return {name: client.status() for name, client in socket_clients.items()}

# Local fix 2026-12-07 (night): counters so that the state machine / an operator can see from
# PS.status whether offsets are actually being produced.
ps_info = {
    "failed_in_a_row": 0,   # images in a row that could not be solved
    "solved": 0,            # images solved since the plate solver was last set RUNNING
    "last_solved": "",      # time of the last solved image
    "last_image": None,     # Local fix 2026-12-08: (name, mtime, size) of the last image worked on
}

def ps_status():
    global ps_state
    return {
        "state": ps_state["state"].value,
        "description": ps_state["description"],
        "timestamp": ps_state["timestamp"],
        "failed_in_a_row": ps_info["failed_in_a_row"],
        "solved": ps_info["solved"],
        "last_solved": ps_info["last_solved"],
        "sim_sky": bool(sim_sky is not None and sim_sky.active()),  # Local fix 2026-12-09 (evening)
        # Local fix 2026-12-16: ref_offset, ref_pix, star_pixel (where the target star was in the last
        # solved image) and star_pixel_t (Unix time of that image), see ref_offset.py
        **(ref_offset.status() if ref_offset is not None else {}),
        "time": time.time(),
    }

# Local fix 2026-12-16: moves the reference pixel while tracking, see ref_offset.py. Created in
# __main__ once the config is read; the offset is 0 at every start of the plate solver.
ref_offset = None

def ps_set_ref_offset(dx, dy, settle_s=0.0):
    """PS.set_ref_offset dx,dy[,settle_s]: keep the star (dx, dy) pixels from the configured reference pixel."""
    return ref_offset.set(dx, dy, settle_s)

def set_ps_state(state, description=""):
    global ps_state
    # Local fix 2026-12-07 (night): accept a PlateSolverState as well as a number.
    # int(PlateSolverState.ERROR) raises TypeError, so every state this program set itself
    # (DISCONNECTED, ERROR) silently became IDLE and the state machine never saw it.
    try:
        if isinstance(state, PlateSolverState):
            ps_state["state"] = state
        else:
            ps_state["state"] = PlateSolverState(int(state))
    except (TypeError, ValueError):
        ps_state["state"] = PlateSolverState.IDLE

    ps_state["timestamp"] = time.strftime('%Y-%m-%dT%H:%M:%S')
    ps_state["description"] = description
    ps_info["failed_in_a_row"] = 0
    if ps_state["state"] == PlateSolverState.RUNNING:
        ps_info["solved"] = 0
        ps_info["last_image"] = None
        comm_lost.clear()
        last_target["radec"] = None

def note_running(description):
    """
    Local fix 2026-12-07 (night): stay RUNNING but say what we are waiting for (no valid target,
    no image yet, image cannot be solved). These are not errors of the plate solver itself, and
    reporting ERROR makes the state machine reset everything (stop the robot, restart the camera),
    so we keep trying and only change the description. The timestamp changes with the text only.
    Does nothing if the plate solver has been stopped in the meantime.
    """
    if ps_state["state"] != PlateSolverState.RUNNING:
        return
    if ps_state["description"] != description:
        ps_state["description"] = description
        ps_state["timestamp"] = time.strftime('%Y-%m-%dT%H:%M:%S')

def loop_set_state(state, description):
    """
    Local fix 2026-12-07 (night): state change made by the main loop itself (DISCONNECTED, ERROR).
    One pass of the loop can take seconds (time-outs, solving). If the state machine has stopped
    the plate solver in the meantime, leave the state it set alone.
    """
    if ps_state["state"] == PlateSolverState.RUNNING:
        set_ps_state(state, description)

# 2026-12-17: one request without an answer (1 s) to the target, camera or robot server used to set
# DISCONNECTED, which stops the plate solver for good and made the state machine stop the robot as well.
# Now it stays RUNNING and asks again; DISCONNECTED only after comm_patience_s (config, default 20 s)
# without an answer. The robot goes on turning with the sky meanwhile (robot_driver of 16 December).
comm_lost = {}  # server -> time of the first request in a row without an answer

def comm_failed(server, description, config):
    t0 = comm_lost.setdefault(server, time.monotonic())
    waited = time.monotonic() - t0
    if waited > float(config.get("comm_patience_s", 20.0)):
        comm_lost.clear()
        loop_set_state(PlateSolverState.DISCONNECTED, description)
    else:
        note_running(description + "; asking again.")
        time.sleep(0.2)

def comm_ok(server):
    comm_lost.pop(server, None)

last_target = {"radec": None}  # last usable target since the plate solver was set RUNNING

def check_target(target, config):
    """
    Local fix 2026-12-07 (night): return "" if the target can be used, otherwise the reason.
    The target server starts with RA = 0, Dec = 0, and the plate solver used to send the robot
    the offset to that point (tens of degrees), which starts a blind slew.
    """
    ra, dec = target
    if ra == 0 and dec == 0:
        return "No target: the target server has RA = 0, Dec = 0. Set a target; not sending offsets to the robot."
    min_alt = float(config.get("min_target_altitude_deg", 0.0)) # optional key in the config file
    alt = np.degrees(conversion.toAltAz_rad(ra, dec)[0])
    if alt < min_alt:
        return "Target RA %.4f, Dec %.4f is at altitude %.0f deg, below the limit of %.0f deg. Not sending offsets to the robot." % (ra, dec, alt, min_alt)
    return ""

def simulate():
    global simulation_start_time
    simulation_start_time = time.monotonic()
    return "Plate solver angle simulation started."
        

# Local fix 2026-12-09 (evening): "solve the latest image now", for the GUI's star picker.
# PS.solve_now starts ONE solve of the camera's latest image in a background thread and answers
# at once (the commander answers commands in a single thread, and a solve takes seconds: doing it
# inside the command would make PS.status time out in the state machine). PS.solve_result gives
# the outcome, PS.solve_image a small picture of the image. Nothing is sent to the robot or the
# target server and the plate solver's own state is not changed; it works whether or not the
# tracking loop is running.
import threading
solve_now_lock = threading.Lock()
solve_now_job = {"id": 0, "running": False, "started": "", "result": None, "image": None}

def _solve_now_worker(job_id, max_wait, n_stars):
    out = {"solved": False, "requested": time.time()}
    picture = None
    try:
        if sim_sky is not None and sim_sky.active():
            # Local fix 2026-12-09 (evening): simulated sky - the stored stars around the simulated pointing
            res, picture = sim_sky.solve_result(int(n_stars))
            out.update(res)
            raise _SimDone()

        import solve_now as sn  # same folder; its own main() only runs when started as a script
        deadline = time.time() + max(0.0, float(max_wait))
        while True:
            path, reply = sn.latest_image(config)
            if path is not None:
                break
            if time.time() >= deadline:
                out["reason"] = "no image file: the camera's latest file name is '%s'" % reply
                out["camera_reply"] = reply
                break
            time.sleep(0.25)
        if path is not None:
            sn.wait_until_written(path)
            out.update(sn.solve(path, config, int(n_stars), "output_solve_now", write_axy=writeANxy))
            out["image_age_s"] = round(time.time() - out["image_time"], 1)
            try:
                picture = sn.thumbnail(path)
            except Exception as error:
                out["image_error"] = repr(error)
    except _SimDone:
        pass
    except Exception as error:
        out["reason"] = "error: %r" % (error,)
    out["finished"] = time.time()
    with solve_now_lock:
        if solve_now_job["id"] == job_id:
            solve_now_job["result"] = out
            solve_now_job["image"] = picture
            solve_now_job["running"] = False

class _SimDone(Exception):
    pass

# Local fix 2026-12-09 (evening): simulated sky for an indoor dry run, see sim_sky.py.
# Created in __main__ once the config is read; off at every start of the plate solver.
sim_sky = None

def _ask_own_robot(command, timeout_ms=1500):
    """One request to this robot's controller on a fresh socket (any thread). Reply text or None."""
    s = zmq.Context.instance().socket(zmq.REQ)
    s.setsockopt(zmq.LINGER, 0)
    s.RCVTIMEO = timeout_ms
    s.SNDTIMEO = timeout_ms
    try:
        s.connect("tcp://%s:%s" % (config["IP"], config["robot_control_port"]))
        s.send_string(command)
        return s.recv_string()
    except zmq.ZMQError:
        return None
    finally:
        s.close()

def ps_sim_sky(on=1, minutes=30.0, still=0):
    """PS.sim_sky 1[, minutes[, still]] switches the simulated sky on (still = 1: a sky that does not
    turn, so that the robot stays where it is indoors), PS.sim_sky 0 off."""
    if sim_sky is None:
        return {"ok": False, "message": "simulated sky not available"}
    if int(on):
        result = sim_sky.enable(minutes, still=bool(int(still)))
    else:
        sim_sky.disable("switched off with PS.sim_sky 0")
        result = {"ok": True, "message": sim_sky.note}
    result["status"] = sim_sky.status()
    return result

def ps_sim_status():
    if sim_sky is None:
        return {"on": False, "note": "simulated sky not available"}
    out = sim_sky.status()
    if out["on"]:
        p = sim_sky.pointing()
        if p is not None:
            out["pointing"] = {k: p[k] for k in ("alt", "az", "ra", "dec")}
    return out

def ps_solve_now(max_wait=10.0, n_stars=15):
    with solve_now_lock:
        if solve_now_job["running"]:
            return {"started": False, "busy": True, "id": solve_now_job["id"]}
        solve_now_job["id"] += 1
        solve_now_job["running"] = True
        solve_now_job["started"] = time.strftime('%Y-%m-%dT%H:%M:%S')
        solve_now_job["result"] = None
        solve_now_job["image"] = None
        job_id = solve_now_job["id"]
    threading.Thread(target=_solve_now_worker, args=(job_id, max_wait, n_stars), daemon=True).start()
    return {"started": True, "id": job_id}

def ps_solve_result():
    with solve_now_lock:
        return {"id": solve_now_job["id"], "running": solve_now_job["running"],
                "started": solve_now_job["started"], "result": solve_now_job["result"]}

def ps_solve_image():
    with solve_now_lock:
        return {"id": solve_now_job["id"], "image": solve_now_job["image"]}

def log_data(logfile_path, offset):
    with open(logfile_path, "a") as log_file:
        try:
            if len(offset) == 3:
                log_file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}, [data], PS, Offset to RC, {offset[0]}, {offset[1]}, {offset[2]}\n")
        except:
            log_file.flush()
        log_file.flush()

def log_info(logfile_path, server, message = "No response"):
    with open(logfile_path, "a") as log_file:
        try:
           log_file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}, [info], PS, {server} response, {message}\n")
        except:
            log_file.flush()
        log_file.flush()

###############################################################################

if __name__ == "__main__":

    # Retrieve the filename from command line, checking for the number of arguments
    # Print errors to screen (as the configuration file is not yet identified)
    if len(sys.argv) == 2:
        config_file = sys.argv[1]
    elif len(sys.argv) == 1:
        config_file = "Sinistra_astrometry.toml"
        if os.path.exists(config_file):
            print("Using config "+config_file)
        else:
            print("Default config not found. Exiting")
            exit()
    else:
        print("Bad number of arguments")
        exit()

    # Load config file
    with open(config_file, "rb") as f:
        config = pytomlpp.load(f)

    IP = config["IP"]

    # Set up commander - TODO: Moved into main to access config file; could be wrong location
    plate_solver_commander = commander(config["platesolver_port"])
    plate_solver_commander.def_(
        "PS.tt_to_plate",
        tt_to_plate,
        "Convert tip/tilt pixel offsets to star-tracker pixel offsets.",
    )
    plate_solver_commander.def_(
        "PS.commander_status",
        commander_status,
        "Get target, camera, robot, and fibre-injection connection status.",
    )
    plate_solver_commander.def_(
        "PS.status",
        ps_status,
        "Get state and description of Plate Solver instance.",
    )
    plate_solver_commander.def_(
        "PS.set_ps_st",
        set_ps_state,
        "Set state of Plate Solver instance.",
    )
    plate_solver_commander.def_(
        "PS.simulate",
        simulate,
        "Send [0.1, 0.1, 0] for 10 seconds, then [0, 0, 0] for 10 seconds.",
    )
    # Local fix 2026-12-09 (evening): star picker commands, see ps_solve_now()
    plate_solver_commander.def_(
        "PS.solve_now",
        ps_solve_now,
        "Solve the camera's latest image once, in the background (args: max_wait s, n_stars). Answers at once.",
    )
    plate_solver_commander.def_(
        "PS.solve_result",
        ps_solve_result,
        "Result of the last PS.solve_now: pointing, brightest stars, or why it could not solve.",
    )
    plate_solver_commander.def_(
        "PS.solve_image",
        ps_solve_image,
        "Small 8-bit picture (base64) of the image of the last PS.solve_now.",
    )
    # Local fix 2026-12-09 (evening): simulated sky (indoor dry run), see sim_sky.py
    import sim_sky as sim_sky_module
    sim_sky = sim_sky_module.SimSky(config, _ask_own_robot)
    plate_solver_commander.def_(
        "PS.sim_sky",
        ps_sim_sky,
        "Simulated sky for an indoor dry run: PS.sim_sky 1[, minutes[, still]] on (default 30 min), PS.sim_sky 0 off.",
    )
    # Local fix 2026-12-16: search for the star on the fibre injection camera, see ref_offset.py
    import ref_offset as ref_offset_module
    ref_offset = ref_offset_module.RefOffset(config)
    plate_solver_commander.def_(
        "PS.set_ref_offset",
        ps_set_ref_offset,
        "Keep the star (dx, dy) pixels from the configured reference pixel; settle_s: time the caller needs to turn the robot.",
    )
    plate_solver_commander.def_(
        "PS.sim_status",
        ps_sim_status,
        "Is the simulated sky on, until when, and where it says the robot points.",
    )
    sim_was_on = False

    # Make output folder (updated to unique log files - TODO: Path to logs/ ?)
    output_dir = config["output_folder"]
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)

    log_file = config["log_file"]
    if os.path.isdir(log_file):
        raise IsADirectoryError(
            f"Log path is a directory, but must be a file: {log_file}. "
            "Rename or remove the directory created by the previous startup code.")
    log_parent_dir = os.path.dirname(log_file)
    if log_parent_dir:
        os.makedirs(log_parent_dir, exist_ok=True)

    context = zmq.Context()
    socket_clients.update({
        "target": LazyPirateClient(
            context, "tcp://"+config["target_IP"]+":"+config["target_port"]
        ),
        "camera": LazyPirateClient(
            context, "tcp://"+IP+":"+config["camera_port"]
        ),
        "robot": LazyPirateClient(
            context, "tcp://"+IP+":"+config["robot_control_port"]
        ),
    })
    if config["platesolver_index"] > 0:
        socket_clients["fibre_injection"] = LazyPirateClient(
            context, "tcp://"+config["NavisIP"]+":"+config["tiptilt_port"]
        )

    # Update log file before commencing main loop
    ps_state["description"] = "Ready to begin plate solving loop using config "+config_file
    
    # MAIN LOOP
    #print("Beginning plate solving loop")
    while(1):
        if simulation_start_time is not None:
            elapsed = time.monotonic() - simulation_start_time
            if elapsed < 10:
                angles = (0.1, 0.1, 0)
            elif elapsed < 20:
                angles = (0, 0, 0)
            else:
                simulation_start_time = None
                continue

            return_message = "RC.receive_ST_angles %s,%s,%s" % angles
            message = socket_clients["robot"].request(return_message)
            if message is None:
                set_ps_state(PlateSolverState.DISCONNECTED, "Could not communicate with robot during simulation")
            else:
                log_data(log_file, angles)
                log_info(log_file, "RC", message)
            time.sleep(0.1)
            continue

        if ps_state["state"] == PlateSolverState.RUNNING:            
            #Get target coordinates
            message = socket_clients["target"].request("TS.getCoordinates")
            # 2026-12-17: while tracking, a target server that does not answer, or that was restarted and lost
            # the target (0, 0), does not end it: go on with the last target. A new target is taken as before.
            target_note = ""
            if message is None:
                if last_target["radec"] is None:
                    comm_failed("target", "Could not communicate with target server", config)
                    continue
                target, target_note = last_target["radec"], " (the target server does not answer: still the last target)"
            else:
                comm_ok("target")
                log_info(log_file, "TS", message)
                #print("Received target server message: %s" % message )
                try:
                    result = json.loads(message)
                    target = (float(result["RA"]),float(result["DEC"]))
                except:
                    loop_set_state(PlateSolverState.ERROR, "Bad target format")
                    continue # Local fix 2026-12-07 (night): there is no target to work with
                if target == (0.0, 0.0) and last_target["radec"] is not None:
                    target, target_note = last_target["radec"], " (the target server has lost the target: still the last one, set it again)"

            # Local fix 2026-12-07 (night): no offsets for a target that is not set or below the
            # altitude limit. (Original TODO: "Invalid target check (elevation < 45 degrees)";
            # the limit is min_target_altitude_deg in the config file, 0 = horizon if not given.)
            reason = check_target(target, config)
            if reason:
                note_running(reason)
                time.sleep(0.5)
                continue
            last_target["radec"] = target

            # Local fix 2026-12-09 (evening): simulated sky (indoor dry run, see sim_sky.py).
            # The offsets come from the simulated pointing instead of a camera image.
            sim_now = sim_sky.active()
            if sim_was_on and not sim_now:
                # Switched off (or time up) while tracking: in the closed loop the robot would
                # keep turning on the last simulated offset until a real image is solved.
                sim_was_on = False
                steps = sim_sky.robot_steps()
                if steps is not None and steps[3] == 3:  # ST_SLEW_CLOSE
                    socket_clients["robot"].request("RC.receive_ST_angles 0,0,0")
                note_running("Simulated sky switched off: back to the camera. " + sim_sky.note)
            sim_was_on = sim_now
            if sim_now:
                offset = ref_offset.for_image(time.time())  # Local fix 2026-12-16
                if offset is None:
                    time.sleep(0.1)
                    continue
                angles, pointing = sim_sky.offsets(target, ref_offset=offset)
                if angles is None:
                    comm_failed("robot", "Could not communicate with robot (simulated sky)", config)
                    continue
                if ps_state["state"] != PlateSolverState.RUNNING:
                    continue
                return_message = "RC.receive_ST_angles %s,%s,%s" % (angles[0], angles[1], angles[2])
                message = socket_clients["robot"].request(return_message)
                if message is None:
                    comm_failed("robot", "Could not communicate with robot", config)
                    continue
                comm_ok("robot")
                log_data(log_file, angles)
                log_info(log_file, "RC", message)
                ps_info["failed_in_a_row"] = 0
                ps_info["solved"] += 1
                ps_info["last_solved"] = time.strftime('%Y-%m-%dT%H:%M:%S')
                ref_offset.solved(lambda x, y, p=pointing: sim_sky.unproject(x, y, p),
                                  sim_sky.project(target[0], target[1], pointing), pointing["t"],
                                  sim_sky.altitude(target, pointing["t"]))
                # (a fixed text: the state machine logs every change of the description)
                note_running("SIMULATED SKY: offsets from the simulated pointing, not from the camera (PS.sim_status)." + target_note)
                print("SIMULATED SKY: pointing alt %.4f az %.4f; offsets az %+.1f\" alt %+.1f\"" % (
                    pointing["alt"], pointing["az"], sim_sky_module.wrap180(np.degrees(angles[0])) * 3600,
                    np.degrees(angles[1]) * 3600))
                time.sleep(float(config.get("SimSky", {}).get("period_s", sim_sky_module.SIM_PERIOD)))
                continue

            # Retrieve tip/tilt offset adjustments if desired
            # Local fix 2026-12-08 (2nd review): only if switched on in the config. This request never
            # worked before (wrong command name), so tt_to_plate() has never been used: its matrix is a
            # placeholder ("FIX SIGNS HERE"), plate_scale 14.2 is the old camera's, and the FI server
            # reports a position even with no star. Set use_fi_tiptilt_offset = true once validated.
            if config["platesolver_index"] > 0 and config.get("use_fi_tiptilt_offset", False):
                if config["platesolver_index"] == 1:
                    # Local fix 2026-12-08: the command is registered as get_diff_position and the
                    # reply keys are x/y (FiberInjectionServer.cpp), so this request always failed.
                    tiptilt_command = "FI.get_diff_position 1"
                elif config["platesolver_index"] == 2:
                    tiptilt_command = "FI.get_diff_position 2"
                message = socket_clients["fibre_injection"].request(tiptilt_command)
                if message is None:
                    loop_set_state(PlateSolverState.DISCONNECTED, "Could not communicate with fibre injection server")
                    continue
                log_info(log_file, "FI", message)
                #print("Received fibre injection server message: %s" % message )
    
                try:
                    result = json.loads(message)
                    raw_offset = (result["x"],result["y"])
                    
                    offset = tt_to_plate(config["platesolver_index"],
                                        (config["Astrometry"]["estimate_position"]["ra"],
                                         config["Astrometry"]["estimate_position"]["dec"]),
                                         raw_offset)
                    
                except:
                    loop_set_state(PlateSolverState.ERROR, "Bad tip/tilt reply from the fibre injection server: %s" % message)
                    offset = (0,0)
            else:
                offset = (0,0)
            
            message = socket_clients["camera"].request(config["camera_port_name"]+".getlatestfilename")
            if message is None:
                camera = config["camera_port_name"]
                comm_failed("camera", f"Could not communicate with {camera} camera server", config)
                continue
            comm_ok("camera")
            log_info(log_file, config["camera_port_name"], message.strip('\"'))
            #print("Received camera message: %s" % message.strip('\"') )
    
            # WORK ON MESSAGE -> FILENAME
            filename = message.strip('\"') 
            
            if os.path.exists(str(config["path_to_data"]+"/"+filename)):
                # Local fix 2026-12-08: work on each image once. The camera saves a new image only
                # every ~2 s, and solving the same file again re-sent the same, by then out of date,
                # offsets to the robot (e.g. re-applying the pre-slew offset after a blind slew).
                # A file that is still being written changes size, so it is looked at again.
                try:
                    st = os.stat(str(config["path_to_data"]+"/"+filename))
                    image_key = (filename, st.st_mtime_ns, st.st_size)
                except OSError:
                    image_key = None
                if image_key is not None and image_key == ps_info["last_image"]:
                    # (2nd review: 0.5 s, not 0.1 s - every pass also asks the target server and the
                    # camera and writes two log lines; and say that there is no new image.)
                    if ps_info["failed_in_a_row"] == 0:
                        note_running(f"Waiting for a new image (last one: {filename}).")
                    time.sleep(0.5)
                    continue
                ps_info["last_image"] = image_key
                # Local fix 2026-12-16: the reference pixel may have been moved (PS.set_ref_offset). Use the
                # one that was valid when the image was taken; skip images taken while the robot was moved.
                t_image = image_key[1]/1e9 if image_key is not None else time.time()
                moved = ref_offset.for_image(t_image)
                if moved is None:
                    time.sleep(0.05)
                    continue
                offset = (offset[0] + moved[0], offset[1] + moved[1])
                # Local fix 2026-12-07 (night): keep the "cannot solve" text while images keep failing
                if ps_info["failed_in_a_row"] == 0:
                    note_running("Filename Exists. Running solver" + target_note)

                #run image
                # Local fix 2026-12-07 (night): an image that cannot be read (e.g. still being
                # written) counts as not solved instead of ending the plate solver.
                try:
                    flag,angles = run_image(filename,config,target,offset)
                except Exception as error:
                    print("run_image failed on %s: %r" % (filename, error))
                    flag,angles = 0,np.array([0,0,0])

                if flag>0:
                    # Local fix 2026-12-16: where is the target star in this image?
                    try:
                        prefix = os.path.basename(filename).split('.', 1)[0]
                        ref_offset.solved_wcs(config["output_folder"]+"/"+prefix+".wcs", target, t_image)
                    except Exception as error:
                        print("could not work out the pixel of the target: %r" % (error,))
                    ps_info["failed_in_a_row"] = 0
                    ps_info["solved"] += 1
                    ps_info["last_solved"] = time.strftime('%Y-%m-%dT%H:%M:%S')
                    note_running("Filename Exists. Running solver" + target_note)

                    # WORK ON ANGLES -> return_message
                    return_message = "RC.receive_ST_angles %s,%s,%s"%(angles[0],angles[1],angles[2]) #angles
    
                    # Local fix 2026-12-07 (night): no offsets to the robot if the plate solver
                    # was stopped while this image was being solved.
                    if ps_state["state"] != PlateSolverState.RUNNING:
                        continue
                    #Send reply to robot
                    print(return_message)
                    print("Delta Azimuth: {:.2f}, Delta Altitude: {:.2f}, Position Angle: {:.2f} in radians".format(angles[0], angles[1], angles[2]))
                    message = socket_clients["robot"].request(return_message)
                    if message is None:
                        comm_failed("robot", "Could not communicate with robot", config)
                    else:
                        comm_ok("robot")
                        log_data(log_file, angles)
                        log_info(log_file, "RC", message)
                else:
                    # Local fix 2026-12-07 (night): this used to ask for ERROR (and got IDLE, see
                    # set_ps_state), which stopped the plate solver until the state machine
                    # started it again - and it only does that in READY_TO_SLEW. An image that
                    # cannot be solved (no stars, clouds, smeared during a slew) is normal:
                    # keep going with the next image and say so in the status.
                    ps_info["failed_in_a_row"] += 1
                    note_running("Cannot solve the camera images (no stars found, or no match in the index files). Still trying.")
            else:
                # Local fix 2026-12-07 (night): after FST.switchPlateSolve the camera answers
                # CAMERA_NOT_SAVING until its first image is on disk (1.6 s or more, measured on
                # Navis), so this is normal at the start. Wait for the image instead of ERROR.
                note_running(f"Waiting for an image: the camera's latest file is '{filename}', which does not exist.")
                time.sleep(0.5)
        else:
            # Local fix 2026-12-08: not RUNNING - wait instead of spinning. The empty loop kept one
            # CPU core at 100 % all the time (measured on Navis: 98 % for the idle plate solver).
            time.sleep(0.1)
        
#-------------
"""

    nx=1440
    ny=1080

    bytes_pix = 2
    filename = folder +'/'+ file_prefix + '.raw'
    outname = folder +'/'+ file_prefix + '.fits'

    #Run the main command a few times
    for i in range(1):
        tic = time.perf_counter()

        with open(filename, 'rb') as ff:
            ss = ff.read(nx*ny*bytes_pix)
            ff.close()
            im = np.frombuffer(ss, dtype=np.uint16).reshape((ny,nx))
        #im = (im-dmn.astype(np.int16)).astype(np.int16)

        fits.writeto(outname, im, overwrite=True)
        toc = time.perf_counter()

        q = run_image(outname,file_prefix,"output")

        tac = time.perf_counter()
        print(f"Read/Write in {toc - tic:0.4f} seconds")
        print(f"Solve in {tac - toc:0.4f} seconds")
        print(q)


Convert xy pixel values to r,theta from the centre of the image
r is in pixels
theta is in degrees

def xy_to_rt(coord,c=(720,540)):
    x,y = coord
    r = np.sqrt((x-c[0])**2+(y-c[1])**2)
    theta = np.degrees(np.arctan2(y,x))
    return (r,theta)

def match_error(folder_prefix,mag_only=1):
    import matplotlib.pyplot as plt

    corr_fits = fits.open(folder_prefix+'.corr')[1].data
    pict_px = []
    solved_px = []

    for i, obj in enumerate(corr_fits):
        px = (obj[4],obj[5])
        rt_px = xy_to_rt(px)

        match_px = (obj[0],obj[1])
        rt_match_px = xy_to_rt(match_px)

        pict_px.append(rt_match_px)
        solved_px.append(rt_px)

    pict_px = np.array(pict_px)
    solved_px = np.array(solved_px)

    if mag_only:
        deltas = np.abs(pict_px - solved_px)
    else:
        deltas = pict_px - solved_px

    plt.figure(1)
    plt.plot(pict_px[:,0],deltas[:,0]*14.22,"k.")
    plt.xlabel("Radii from centre [px]")
    plt.ylabel("Error in radial coordinate [arcsec]")

    plt.figure(2)
    plt.plot(pict_px[:,0],deltas[:,1]*3600,"k.")
    plt.xlabel("Radii from centre [px]")
    plt.ylabel("Error in theta coordinate [arcsec]")

    print("Median Values (r [arcsec], theta [arcsec])")
    print(np.median(deltas,axis=0)[0]*14.22, np.median(deltas,axis=0)[1]*3600)
    print("Mean Values (r [arcsec], theta [arcsec])")
    print(np.mean(deltas,axis=0)[0]*14.22, np.mean(deltas,axis=0)[1]*3600)
    print("Std Values (r [arcsec], theta [arcsec])")
    print(np.std(deltas,axis=0)[0]*14.22, np.std(deltas,axis=0)[1]*3600)
    plt.show()
    return
"""
