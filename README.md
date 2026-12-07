# EtherCAT check

A Windows page for checking a Beckhoff EtherCAT bus from this PC. It lists the slaves in daisy-chain order, names each module from Beckhoff’s order number, and shows the live channels.

The page stays on this computer at [http://127.0.0.1:8765/](http://127.0.0.1:8765/).

## Two ways to look at a bus

**Direct.** Unplug the CX and plug this PC into the coupler. Scan lists the slaves. Start I/O check makes this PC the master and moves ordinary cards to OP. A slave that stays below SAFEOP is named in the status line and left out, so the modules that did reach SAFEOP can still be checked. Outputs stay at 0 until Arm outputs is on. Stop forces them back to 0 and releases the adapter.

Direct mode needs [Npcap](https://npcap.com/) installed in WinPcap-compatible mode. The app does not ship the driver. If it is missing, the page offers to download the official installer.

**Live (ADS).** The laptop stays on the plant network. The TwinCAT route to the CX must already exist on this PC. Output writes stay off unless TwinCAT is in Config and Free Run is already on. This page does not change that mode.

## What the page shows

The order number decides the function. EL, ED, EP, EPP, EQ, ER, EJ, ES, ELX, and ELM modules share that number, so a terminal and a box of the same type are read the same way.

- Digital inputs and outputs, including 16- and 32-channel cards and combined cards such as the EP2308 (4 inputs and 4 outputs)
- Analog values and signal-output setpoints
- Counter and encoder counts
- IO-Link port status
- TwinSAFE frames, without forcing safe outputs
- Couplers, including the ones with built-in I/O

Channel numbers follow the label on the hardware. Terminals such as the EL1008 and EL2008 count from 1. An EP2308 numbers its sockets 0–7: inputs on 0–3 and outputs on 4–7. An EP2339 or EP2349 counts from 0, and the input and the output of a socket share that number.

The Map tab draws the daisy chain across the width of the window and wraps onto the next row when the window is narrower. The Modules tab lists Beckhoff terminals and boxes, with search by type, housing, and function. Selecting a module shows its Beckhoff photo, the electrical schematic Beckhoff publishes, and the connection list when one exists. Those pictures are loaded from Beckhoff and are not stored in the program.

A fully checked module turns green. TwinSAFE cards are yellow. A real fault stays red. Print checklist opens that list in its own window.

## Run it

Python 3.12 is what this project is set up with.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe launcher.py
```

`launcher.py` opens a window, starts the page, and opens the browser. `run.py` starts the page without that window.

`launcher.py` and `run.py` switch to `.venv` when it exists, so either script can be started with the system Python.

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest
```

## Standalone program

```powershell
.\.venv\Scripts\python.exe build_exe.py
```

The result is `dist\EtherCAT-check.exe`. Settings stay beside that file. Npcap and the TwinCAT router are not inside the program.
