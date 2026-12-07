"""
Robot Control (RC) server state names, shared by the GUI and the FSM.

Names follow Olivia Anderson's ENGN4712 final report (2026). The numbers must match
the enums in servers/robot_controller/include/RobotStates.h. RC.status also
returns the names directly, as "gss_state" and "st_state".
"""

# RC GSS (Global Server State): the RC server's "loop_status"
RC_GSS_STATES = {
    1: "ROBOT_IDLE",
    2: "ROBOT_TRANSLATE",
    3: "ROBOT_RESONANCE",
    4: "ROBOT_TRACK",
    5: "ROBOT_DISCONNECT",
}

# RC ST (Star Tracker) state machine: the RC server's "st_status"
RC_ST_STATES = {
    0: "ST_IDLE",
    1: "ST_READY_TO_SLEW",
    2: "ST_SLEW_BLIND",
    3: "ST_SLEW_CLOSE",
    4: "ST_CENTROIDING",
    5: "ST_ERROR",
}


def state_name(table, number):
    """Name for a state number, or UNKNOWN(n) if it isn't in the table."""
    try:
        return table.get(int(number), f"UNKNOWN({number})")
    except (TypeError, ValueError):
        return f"UNKNOWN({number})"
