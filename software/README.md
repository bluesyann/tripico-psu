<p align="center">
  <img src="../docs/pictures/tripico_logo_software.png" width="110" alt="TriPico Software Logo"/>
</p>

<h1 align="center">Software Guide</h1>
<p align="center"><strong>Host PC Application (GUI + YAML Automation)</strong></p>

<p align="center">
  <img src="https://img.shields.io/badge/Language-Python-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python Badge"/>
  <img src="https://img.shields.io/badge/UI-Tkinter%20%2B%20Matplotlib-7C3AED?style=for-the-badge" alt="UI Badge"/>
  <img src="https://img.shields.io/badge/Automation-YAML%20Sweeps-0F766E?style=for-the-badge" alt="Automation Badge"/>
</p>

# 💻 Software (Host Computer)

> Interactive GUI and YAML automation runner that connects over serial to the Pico firmware.

This software provides two complementary modes for interacting with the hardware:

## Picture Insertion Block: Software Overview

```md
![Host software overview](../docs/pictures/sw_overview_gui_and_yaml.jpg)
```

**Two Operating Modes**:

- Interactive GUI mode via gui_app.py
- YAML automation mode via yaml_runner.py

## 📚 Files Overview

- gui_app.py
	- Desktop GUI for live monitoring and manual channel control
	- Connects over serial to the Pico firmware
	- Displays real-time voltage/current charts and channel states

- yaml_runner.py
	- CLI runner for scripted characterization workflows
	- Validates YAML inputs against validation_schema.yaml
	- Executes sweeps/static runs, writes CSV, optionally saves plots

- cli.py
	- Single entry point used by the packaged executable
	- Dispatches to the GUI (default) or to `run-yaml`

- tripico-psu_gui.py / tripico-psu_run_yaml.py
	- Thin backward-compatible wrappers around the two modules above

- app_paths.py
	- Resolves config, schema, examples and log locations
	- Works identically from source and from a frozen bundle

- serial_functions.py
	- Serial protocol helpers (send commands, parse incoming data)
	- Sweep engine and panel-state checks

- calib_functions.py
	- Loads and applies calibration offsets/gains from external files

- tripico-psu_config.yaml
	- Global host settings (channels, serial device pattern, GUI config, calibration path)

- validation_schema.yaml
	- YAML schema for characterization recipe validation

- examples/
	- Example characterization files for transistor and source testing

- tripico-psu.spec, build_appimage.sh, packaging/
	- PyInstaller spec and AppImage packaging assets

## 🐍 Python Environment Setup

## Picture Insertion Block: Dependency Install

```md
![Python environment and dependency install](../docs/pictures/sw_install_dependencies_terminal.jpg)
```

From this folder:

```bash
python -m venv venv
venv\\Scripts\\activate
pip install -r requirements.txt
```

On Linux/macOS:

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## 📦 Standalone Build (AppImage)

A single-file, dependency-free build for Debian and other Linux distributions
is produced with PyInstaller (`--onedir`) wrapped into an AppImage.

### Build prerequisites

```bash
sudo apt install python3-venv python3-tk python3-dev file wget
```

### Build

```bash
./build_appimage.sh
```

Output: `dist/TriPico_PSU-x86_64.AppImage`

### Run

```bash
chmod +x dist/TriPico_PSU-x86_64.AppImage

# GUI (default)
./dist/TriPico_PSU-x86_64.AppImage

# YAML characterization runner
./dist/TriPico_PSU-x86_64.AppImage run-yaml examples/npn_output_characteristics.yaml -device /dev/ttyACM0
```

### Notes

- **glibc is not bundled.** Build on the *oldest* Debian release you want to
	support; a binary built on Debian 13 will not run on Debian 12. To target an
	older base, build inside a container, e.g.
	`docker run --rm -v "$PWD/..":/src -w /src/software python:3.11-bookworm ./build_appimage.sh`.
- **Serial permissions are unchanged**: the user still needs to be in the
	`dialout` group to access `/dev/ttyACM*`.
- Expect roughly 200–300 MB because of pandas, numpy, scipy and matplotlib.

### Configuration lookup in the packaged app

`tripico-psu_config.yaml` is shipped inside the bundle, but an external copy
takes precedence. Search order:

1. `$TRIPICO_PSU_CONFIG` (explicit path)
2. `./tripico-psu_config.yaml` in the current working directory
3. `~/.config/tripico-psu/tripico-psu_config.yaml`
4. Next to the AppImage
5. The bundled default

Logs are written to `~/.local/state/tripico-psu/` when running the packaged
application (the bundle itself is read-only), and to the working directory when
running from source.

## ⚙️ Configuration

## Picture Insertion Block: Config File Example

```md
![tripico-psu_config.yaml annotated example](../docs/pictures/sw_config_yaml_example.jpg)
```

Edit tripico-psu_config.yaml before running:

- setup.channels: active channels (typically a, b, c)
- setup.device: serial device glob
	- Linux example: /dev/ttyACM*
	- Windows example: COM3
- setup.calibration_folder: path to calibration files
- gui.*: GUI size/colors/sampling/time-window defaults

## 🖥️ Run The GUI (Interactive Mode)

## Picture Insertion Block: GUI Main Window

You can use one of the existing screenshots first, then replace with your own later.

```md
![GUI screenshot](../docs/pictures/gui.png)
```

```bash
python gui_app.py
```

Workflow:

1. Select serial port and baudrate.
2. Click Connect.
3. Per channel, set value/unit/max power and click Update.
4. Watch live charts and status fields.
5. On the **Setup** tab, click **Run YAML sweep...** and select a recipe. On Linux, the GUI uses the system file picker through `zenity` when available; otherwise it falls back to the Tk file chooser. The GUI releases its serial connection while the runner is active, shows its log output, then reconnects automatically when the run ends. The log remains visible after a failed run; use **Show YAML log** and **Show calibration** to switch views. The next run clears the previous log. Use **Stop YAML run** to request cancellation.
6. In **Calibration**, choose the calibration folder, check the ten offset/coefficient files, and run either calibration recipe. Offset calibration disables existing corrections; coefficient calibration applies offset files but skips previous coefficient files. New calibration data is saved in the selected folder.
7. Use the **Power Supply** tab for channel controls, sampling rate, chart window, and live graphs.

Expected channel status messages include:

- PID Regulation
- Saturation High / Saturation Low
- Alert and push-pull connection state changes

## Picture Insertion Block: GUI Status States

```md
![GUI channel states example](../docs/pictures/sw_gui_channel_states.jpg)
```

## 📈 Run YAML Characterization (Automation Mode)

## Picture Insertion Block: YAML Runner In Terminal

```md
![YAML run from terminal](../docs/pictures/sw_yaml_run_terminal.jpg)
```

```bash
python yaml_runner.py examples/npn_output_characteristics.yaml -device /dev/ttyACM0 -baud 115200
```

Useful options:

- -d / --debug: verbose logging
- --no-prompt: do not wait for Enter between characterizations
- --calibration-dir PATH: override the calibration folder used to load corrections
- --output-dir PATH: save characterization data and plots in a chosen directory instead of beside the recipe

The runner will:

1. Load tripico-psu_config.yaml.
2. Validate the input YAML against validation_schema.yaml.
3. Ensure panel/range state is ready.
4. Initialize channels on the Pico.
5. Run sweep/static sequence.
6. Save output CSV when datafile is defined.

## YAML Recipe Structure (Quick Reference)

## Picture Insertion Block: YAML Recipe Annotated

```md
![Annotated characterization YAML](../docs/pictures/sw_yaml_recipe_annotated.jpg)
```

Main keys:

- comment
- caracs: list of characterizations

Per characterization:

- name
- init:
	- range
	- voffset
	- sampling
	- channels: Name, control, initvalue, max_power
- either static or sweep
- optional plots
- optional datafile

Nested sweeps are supported with sweep.sweep for curve tracing.

## Serial Link Expectations

## Picture Insertion Block: Parsed Data And Events

```md
![Data and event parsing overview](../docs/pictures/sw_serial_data_and_events.jpg)
```

- Default baudrate: 115200
- The host expects periodic samples in one line containing timestamp + all channels
- Events (range changes, alerts, state changes) are parsed separately

## Notes

- The software is tightly coupled to firmware command names and channel fields.
- If you rename YAML keys or channel dictionary fields, update GUI/runner/serial helpers together.