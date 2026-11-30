import tkinter as tk
from tkinter import filedialog, ttk
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from pathlib import Path
import os
import shutil
import subprocess
import sys
import queue
import threading
from typing import Any
import app_paths
import serial_functions as serfn
import calib_functions as calfn
import yaml

import logging
from logging.handlers import RotatingFileHandler

level = logging.INFO
CONFIG_FILENAME = "tripico-psu_config.yaml"
YAML_PICKER_TITLE = "Select YAML characterization"

#: Global configuration, populated by `main()` before the GUI is built.
config: dict = {}
COLORS = {
    "app": "#e9eff1",
    "surface": "#f8fafb",
    "text": "#23343b",
    "muted": "#65767e",
    "border": "#cbd6da",
    "accent": "#087f80",
    "accent_active": "#066b6c",
    "soft": "#e1e9ec",
    "good_bg": "#dcefe9",
    "good_fg": "#17664f",
    "alert_bg": "#f8e6e2",
    "alert_fg": "#a83428",
    "neutral_bg": "#e6ecef",
}
OFFSET_CALIBRATION_FILES = tuple(
    f"offsets_i_noload_range{range_index}.csv" for range_index in range(5)
)
COEFFICIENT_CALIBRATION_FILES = (
    "coeffs_i_R0.0204k_range0.csv",
    "coeffs_i_R0.15k_range1.csv",
    "coeffs_i_R1.0k_range2.csv",
    "coeffs_i_R10.08k_range3.csv",
    "coeffs_i_R100.7k_range4.csv",
)


def configure_logging() -> None:
    """Attach rotating-file and stream handlers to the root logger."""
    file_handler = RotatingFileHandler(
        app_paths.log_file("tripico-psu_gui.log"),
        maxBytes=1 * 1024 * 1024,  # 1MB
        backupCount=1,
    )
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    )

    # Stream handler (for terminal output)
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(
        logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    )

    # Configure logging with both handlers
    logging.basicConfig(level=level, handlers=[file_handler, stream_handler], force=True)


class RealTimeGUI:
    def __init__(self):
        """Initialize the GUI application windows, widgets, and channels.

        Loads configuration from `tripico-psu_config.yaml`, creates plot areas,
        channel controls, and initial state for asynchronous polling.
        """
        self.root = tk.Tk()
        self.root.title(config["gui"]["name"])
        self.root.geometry(f"{config['gui']['sizex']}x{config['gui']['sizey']}")
        self.root.minsize(900, 680)
        self.configure_styles()

        # Serial connection
        self.ser = None
        self.device_var: tk.StringVar | None = None
        self.connection_status: ttk.Label | None = None
        self.yaml_process: subprocess.Popen[str] | None = None
        self._yaml_picker_process: subprocess.Popen[bytes] | None = None
        self.yaml_run_file: Path | None = None
        self.yaml_stop_requested = False
        self.yaml_reader_thread: threading.Thread | None = None
        self.yaml_output_queue: queue.Queue[str] = queue.Queue()
        self.yaml_connection: tuple[str, int] | None = None
        self.connected_connection: tuple[str, int] | None = None
        self.reconnect_thread: threading.Thread | None = None
        self.reconnect_result_queue: queue.Queue[
            tuple[Any, dict, int | None, str | None]
        ] = queue.Queue()

        # Board state
        self.events = []  # Buffer to store events coming from the board
        self.range = None
        self.sampling_freq = config["gui"]["sampling_frequency"]
        self.graph_duration = config["gui"]["chart_duration"]

        # Channel definitions
        self.calibpath = Path(config["setup"].get("calibration_folder", ""))
        self.channel_names = config["setup"].get("channels", [])
        fg_channel_colors = config["gui"].get("foreground_channels_colors", {})
        bg_channel_colors = config["gui"].get("background_channels_colors", {})
        self.channels = []

        for name in self.channel_names:
            self.channels.append(
                {
                    "name": name,
                    "v_data": [],
                    "i_data": [],
                    "t_data": [],
                    "sp_data": [],
                    "setpoint": config["setup"].get("setpoint", 0),
                    "unit": config["setup"].get("unit", "v"),
                    "max_power": config["setup"].get("max_power", 1),
                    "i_offset": None,
                    "i_coef": 1.0,
                    # GUI elements
                    "fg_color": fg_channel_colors.get(name, "#000000"),
                    "bg_color": bg_channel_colors.get(name, "#FFFFFF"),
                    "setpoint_entry": None,
                    "unit_buttons": {},
                    "max_power_entry": None,
                    "ivp_monitor": None,
                    "status_box": None,
                }
            )

        self.setup_layout()
        # Running flag used to stop recurring callbacks on shutdown
        self._running = True
        # Bind window close (top-right cross) to graceful shutdown handler
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def configure_styles(self) -> None:
        self.style = ttk.Style(self.root)
        if "clam" in self.style.theme_names():
            self.style.theme_use("clam")

        self.root.configure(background=COLORS["app"])
        self.style.configure(".", font=("TkDefaultFont", 10), foreground=COLORS["text"])
        self.style.configure("TFrame", background=COLORS["app"])
        self.style.configure("App.TFrame", background=COLORS["app"])
        self.style.configure(
            "TLabelframe",
            background=COLORS["surface"],
            bordercolor=COLORS["border"],
            relief="solid",
            padding=8,
        )
        self.style.configure(
            "TLabelframe.Label",
            background=COLORS["surface"],
            foreground=COLORS["accent"],
            font=("TkDefaultFont", 10, "bold"),
        )
        self.style.configure(
            "TLabel", background=COLORS["surface"], foreground=COLORS["text"]
        )
        self.style.configure(
            "TButton",
            background=COLORS["soft"],
            foreground=COLORS["text"],
            padding=(10, 6),
            borderwidth=0,
            focusthickness=0,
        )
        self.style.map(
            "TButton",
            background=[("disabled", COLORS["app"]), ("active", "#d3dfe3")],
            foreground=[("disabled", COLORS["muted"])],
        )
        self.style.configure(
            "Accent.TButton",
            background=COLORS["accent"],
            foreground="#ffffff",
            font=("TkDefaultFont", 10, "bold"),
        )
        self.style.map(
            "Accent.TButton",
            background=[("disabled", "#9bbabc"), ("active", COLORS["accent_active"])],
            foreground=[("disabled", "#f5f8f8")],
        )
        self.style.configure(
            "TNotebook", background=COLORS["app"], borderwidth=0, tabmargins=(0, 0, 0, 0)
        )
        self.style.configure(
            "TNotebook.Tab",
            background=COLORS["soft"],
            foreground=COLORS["muted"],
            padding=(16, 9),
            borderwidth=0,
            font=("TkDefaultFont", 10, "bold"),
        )
        self.style.map(
            "TNotebook.Tab",
            background=[("selected", COLORS["surface"]), ("active", "#d3dfe3")],
            foreground=[("selected", COLORS["accent"])],
            padding=[("selected", (16, 9)), ("!selected", (16, 9))],
            borderwidth=[("selected", 0), ("!selected", 0)],
            font=[
                ("selected", ("TkDefaultFont", 10, "bold")),
                ("!selected", ("TkDefaultFont", 10, "bold")),
            ],
        )
        self.style.configure(
            "Treeview",
            background=COLORS["surface"],
            fieldbackground=COLORS["surface"],
            foreground=COLORS["text"],
            rowheight=25,
            borderwidth=0,
        )
        self.style.configure(
            "Treeview.Heading",
            background=COLORS["soft"],
            foreground=COLORS["text"],
            font=("TkDefaultFont", 9, "bold"),
        )
        self.style.configure(
            "StatusNeutral.TLabel",
            background=COLORS["neutral_bg"],
            foreground=COLORS["muted"],
            padding=(8, 5),
        )
        self.style.configure(
            "StatusGood.TLabel",
            background=COLORS["good_bg"],
            foreground=COLORS["good_fg"],
            padding=(8, 5),
            font=("TkDefaultFont", 10, "bold"),
        )
        self.style.configure(
            "StatusAlert.TLabel",
            background=COLORS["alert_bg"],
            foreground=COLORS["alert_fg"],
            padding=(8, 5),
            font=("TkDefaultFont", 10, "bold"),
        )

    def setup_layout(self) -> None:
        self.tabs = ttk.Notebook(self.root)
        self.tabs.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        self.setup_tab = ttk.Frame(self.tabs, style="App.TFrame", padding=10)
        self.power_tab = ttk.Frame(self.tabs, style="App.TFrame", padding=10)
        self.tabs.add(self.setup_tab, text="Setup")
        self.tabs.add(self.power_tab, text="Power Supply")

        setup_left = ttk.Frame(self.setup_tab, width=340, style="App.TFrame")
        setup_left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 10))
        setup_left.pack_propagate(False)

        connection_panel = ttk.LabelFrame(setup_left, text="Connection")
        connection_panel.pack(fill=tk.X, pady=(0, 8))
        self.create_connection_section(connection_panel)

        yaml_panel = ttk.LabelFrame(setup_left, text="YAML Characterization")
        yaml_panel.pack(fill=tk.X)
        self.create_yaml_section(yaml_panel)

        setup_right = ttk.Frame(self.setup_tab, style="App.TFrame")
        setup_right.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

        self.calibration_panel = ttk.LabelFrame(setup_right, text="Calibration")
        self.calibration_panel.pack(fill=tk.BOTH, expand=True)
        self.create_calibration_section(self.calibration_panel)

        self.yaml_output_frame = ttk.LabelFrame(setup_right, text="YAML Runner Output")
        self.yaml_output = tk.Text(
            self.yaml_output_frame,
            wrap=tk.WORD,
            font=("TkFixedFont", 10),
            background=COLORS["surface"],
            foreground=COLORS["text"],
            insertbackground=COLORS["accent"],
            selectbackground=COLORS["accent"],
            state=tk.DISABLED,
            borderwidth=0,
            padx=12,
            pady=10,
        )
        output_scrollbar = ttk.Scrollbar(
            self.yaml_output_frame, command=self.yaml_output.yview
        )
        self.yaml_output.configure(yscrollcommand=output_scrollbar.set)
        self.yaml_output.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(8, 0), pady=8)
        output_scrollbar.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 8), pady=8)

        power_left = ttk.Frame(self.power_tab, width=340, style="App.TFrame")
        power_left.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 10))
        power_left.pack_propagate(False)

        data_panel = ttk.LabelFrame(power_left, text="Data Collection")
        data_panel.pack(fill=tk.X, pady=(0, 8))
        self.create_data_collection_section(data_panel)

        control_panel = ttk.LabelFrame(power_left, text="Channel Controls")
        control_panel.pack(fill=tk.BOTH, expand=True)
        for ch in self.channels:
            self.create_channel_section(control_panel, ch)

        plot_frame = ttk.Frame(self.power_tab, style="App.TFrame")
        plot_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)

        self.fig = Figure(figsize=(10, 8), facecolor=COLORS["app"])
        self.fig.subplots_adjust(
            left=0.14, right=0.99, top=0.99, bottom=0.07, hspace=0.02
        )

        self.ax_voltage = self.fig.add_subplot(2, 1, 1)
        self.voltage_lines = {}
        for ch in self.channels:
            (self.voltage_lines[ch["name"]],) = self.ax_voltage.plot(
                [], [], color=ch["fg_color"], label=f"Ch {ch['name']}", lw=2
            )
        self.ax_voltage.set_ylabel("Voltage (V)")
        self.ax_voltage.set_facecolor(COLORS["surface"])
        self.ax_voltage.grid(True)
        self.ax_voltage.legend()
        self.ax_voltage.tick_params(axis="x", bottom=False, labelbottom=False)

        self.ax_current = self.fig.add_subplot(2, 1, 2, sharex=self.ax_voltage)
        self.current_lines = {}
        for ch in self.channels:
            (self.current_lines[ch["name"]],) = self.ax_current.plot(
                [], [], color=ch["fg_color"], label=f"Ch {ch['name']}", lw=2
            )
        self.ax_current.set_xlabel("Time (s)")
        self.ax_current.set_ylabel("Current (mA)")
        self.ax_current.set_facecolor(COLORS["surface"])
        self.ax_current.grid(True)
        self.ax_current.legend()

        self.canvas = FigureCanvasTkAgg(self.fig, master=plot_frame)
        self.plot_canvas_widget = self.canvas.get_tk_widget()
        self.plot_canvas_widget.pack(fill=tk.BOTH, expand=True)

    def create_channel_section(self, parent: tk.Misc, ch: dict) -> None:
        style_prefix = f"Channel{ch['name']}"
        channel_bg = ch["bg_color"]
        self.style.configure(
            f"{style_prefix}.TLabelframe",
            background=channel_bg,
            bordercolor=COLORS["border"],
            relief="solid",
            padding=8,
        )
        self.style.configure(
            f"{style_prefix}.TLabelframe.Label",
            background=channel_bg,
            foreground=ch["fg_color"],
            font=("TkDefaultFont", 10, "bold"),
        )
        self.style.configure(f"{style_prefix}.TFrame", background=channel_bg)
        self.style.configure(
            f"{style_prefix}.TLabel",
            background=channel_bg,
            foreground=COLORS["text"],
        )
        self.style.configure(
            f"{style_prefix}.Monitor.TLabel",
            background=channel_bg,
            foreground=ch["fg_color"],
            font=("TkDefaultFont", 11, "bold"),
        )
        self.style.configure(
            f"{style_prefix}.Active.TButton",
            background=ch["fg_color"],
            foreground="#ffffff",
            padding=(8, 4),
        )
        self.style.configure(
            f"{style_prefix}.Inactive.TButton",
            background=COLORS["soft"],
            foreground=COLORS["text"],
            padding=(8, 4),
        )
        ch["style_prefix"] = style_prefix

        # Line 1: channel title
        ch_frame = ttk.LabelFrame(
            parent,
            text=f"Channel {ch['name']}",
            style=f"{style_prefix}.TLabelframe",
        )
        ch_frame.pack(fill=tk.X, padx=5, pady=4)

        # Line 2: Voltage-Current-Power monitor
        ch["ivp_monitor"] = ttk.Label(
            ch_frame,
            text="nd mA @ nd V  [ nd W ]",
            style=f"{style_prefix}.Monitor.TLabel",
        )
        ch["ivp_monitor"].pack(fill=tk.X, pady=(2, 5))

        # Line 3: Setpoint | V/mA toggles
        row1 = ttk.Frame(ch_frame, style=f"{style_prefix}.TFrame")
        row1.pack(fill=tk.X, pady=(2, 4))
        row1.grid_columnconfigure(0, weight=1)
        row1.grid_columnconfigure(1, weight=1)

        setpoint_frame = ttk.Frame(row1, style=f"{style_prefix}.TFrame")
        setpoint_frame.grid(row=0, column=0, sticky="w", padx=(5, 5))

        ch["setpoint_entry"] = ttk.Entry(
            setpoint_frame, width=10, justify=tk.CENTER
        )
        ch["setpoint_entry"].insert(0, "0.0")
        ch["setpoint_entry"].pack(anchor=tk.W, pady=(0, 5))

        toggle_frame = ttk.Frame(row1, style=f"{style_prefix}.TFrame")
        toggle_frame.grid(row=0, column=1, sticky="e", padx=(5, 5))

        ch["unit_buttons"] = {}
        ch["unit_buttons"]["V"] = ttk.Button(
            toggle_frame,
            text="V",
            width=6,
            style=f"{style_prefix}.Active.TButton",
            command=lambda c=ch: self.toggle_unit(c, "V"),
        )
        ch["unit_buttons"]["V"].pack(side=tk.LEFT, padx=(0, 3))

        ch["unit_buttons"]["mA"] = ttk.Button(
            toggle_frame,
            text="mA",
            width=6,
            style=f"{style_prefix}.Inactive.TButton",
            command=lambda c=ch: self.toggle_unit(c, "mA"),
        )
        ch["unit_buttons"]["mA"].pack(side=tk.LEFT)

        # Line 3: Max power
        row2 = ttk.Frame(ch_frame, style=f"{style_prefix}.TFrame")
        row2.pack(fill=tk.X, pady=(2, 4))
        row2.grid_columnconfigure(0, weight=1)
        row2.grid_columnconfigure(1, weight=1)

        power_frame = ttk.Frame(row2, style=f"{style_prefix}.TFrame")
        power_frame.grid(row=0, column=0, sticky="w", padx=(5, 5))
        ttk.Label(
            power_frame,
            text="Max Power:",
            style=f"{style_prefix}.TLabel",
        ).pack(anchor=tk.W, pady=(5, 2))

        entry_frame = ttk.Frame(row2, style=f"{style_prefix}.TFrame")
        entry_frame.grid(row=0, column=1, sticky="e", padx=(5, 5))
        ch["max_power_entry"] = ttk.Entry(
            entry_frame, width=8, justify=tk.CENTER
        )
        ch["max_power_entry"].insert(0, "1.0")
        ch["max_power_entry"].pack(side=tk.LEFT, padx=(0, 3))
        ttk.Label(
            entry_frame, text="W", style=f"{style_prefix}.TLabel"
        ).pack(side=tk.LEFT)

        update_btn = ttk.Button(
            ch_frame,
            text="Update",
            command=lambda c=ch: self.update_channel(c),
            style="Accent.TButton",
            width=8,
        )
        update_btn.pack(fill=tk.X, pady=(5, 0))

        ch["status_box"] = ttk.Label(
            ch_frame,
            text="Undefined",
            style="StatusNeutral.TLabel",
        )
        ch["status_box"].pack(fill=tk.X, pady=(5, 2))

    def toggle_unit(self, ch: dict, unit: str) -> None:
        ch["unit"] = unit
        for u, btn in ch["unit_buttons"].items():
            state = "Active" if u == unit else "Inactive"
            btn.configure(style=f"{ch['style_prefix']}.{state}.TButton")

    def set_channel_status(self, ch: dict, message: str, tone: str) -> None:
        style = {
            "good": "StatusGood.TLabel",
            "alert": "StatusAlert.TLabel",
            "neutral": "StatusNeutral.TLabel",
        }.get(tone, "StatusNeutral.TLabel")
        ch["status_box"].configure(text=message, style=style)

    def update_channel(self, ch: dict) -> None:
        try:
            ch["setpoint"] = float(ch["setpoint_entry"].get())
            ch["max_power"] = float(ch["max_power_entry"].get())
            logging.info(
                "Channel %s updated: %s %s, Max Power: %s W",
                ch["name"],
                ch["setpoint"],
                ch.get("unit"),
                ch["max_power"],
            )

            regulation = "v"
            if ch.get("unit") == "mA":
                regulation = "i"

            if self.ser is not None:
                cmd = f"{ch['name']} {regulation}"
                serfn.safe_write(self.ser, cmd)

                cmd = f"{ch['name']} {ch['setpoint']}"
                serfn.safe_write(self.ser, cmd)

                cmd = f"{ch['name']} {ch['max_power']}w"
                serfn.safe_write(self.ser, cmd)

        except ValueError:
            logging.error("Invalid numeric values for Channel %s", ch.get("name", "?"))

    def update_events(self) -> None:
        """
        This function watches the content of the event_list and
        eventually update GUI textboxes or trigger relays in case of overload
        """
        for event in self.events:
            logging.info(f"Event recieved: {event}")
            ep = event.split(" ")
            if "PushPullConnected" in event and len(ep) == 4:
                try:
                    n = self.channel_names.index(ep[1])
                    if ep[3] == "True":
                        self.root.after(
                            0,
                            self.set_channel_status,
                            self.channels[n],
                            "Push-pull output connected",
                            "good",
                        )
                    else:
                        self.root.after(
                            0,
                            self.set_channel_status,
                            self.channels[n],
                            "Push-pull output disconnected",
                            "neutral",
                        )
                except Exception as e:
                    logging.error("Error parsing switch state: %s", e)
            elif "Range" in event and len(ep) == 3:
                try:
                    self.range = int(ep[1])
                    # Update the calibrations for the new range
                    self.reload_channel_calibration()
                except Exception as e:
                    logging.error(f"Error parsing range: {e}")
            elif "State" in event and len(ep) >= 3:
                try:
                    n = self.channel_names.index(ep[1])
                    message = " ".join(ep[2:])
                    tone = "alert" if "Saturation" in message else "good"
                    self.root.after(
                        0, self.set_channel_status, self.channels[n], message, tone
                    )
                except Exception as e:
                    logging.error(f"Error parsing state: {e}")
            elif "Alert " in event:
                try:
                    n = self.channel_names.index(ep[1])
                    message = " ".join(ep[3:])
                    self.root.after(
                        0,
                        self.set_channel_status,
                        self.channels[n],
                        message,
                        "alert",
                    )
                except Exception as e:
                    logging.error(f"Error parsing alert: {e}")

        self.events.clear()
        if self._running:
            self.root.after(100, self.update_events)

    def update_plot(self) -> None:
        try:
            # Update the sampling frequency from the GUI if is it has changed
            f = float(self.sampling_var.get())
            if f != self.sampling_freq:
                if f >= 1 and f <= 20:
                    logging.info(
                        f"Updating sampling frequency from {self.sampling_freq} to {f} Hz"
                    )
                    if self.ser is not None:
                        serfn.safe_write(self.ser, f"set sampling {f}")
                        self.sampling_freq = f

            # Update the graph duration from the GUI if it has changed
            d = float(self.time_var.get())
            if d != self.graph_duration:
                if d >= 5 and d <= 1000:
                    logging.info(
                        f"Updating graph duration from {self.graph_duration} to {d} s"
                    )
                    self.graph_duration = d

            # Remove oldest points from the dataset
            max_points = int(self.graph_duration * self.sampling_freq)
            logging.debug("Removing oldest points")
            for ch in self.channels:
                if len(ch["v_data"]) > max_points:
                    ch["v_data"] = ch["v_data"][-max_points:]
                if len(ch["i_data"]) > max_points:
                    ch["i_data"] = ch["i_data"][-max_points:]
                if len(ch["t_data"]) > max_points:
                    ch["t_data"] = ch["t_data"][-max_points:]

            # Update the plots
            for ch in self.channels:
                if len(ch["t_data"]) > 0:
                    t_relative = [x - ch["t_data"][-1] for x in ch["t_data"]]
                    self.voltage_lines[ch["name"]].set_data(t_relative, ch["v_data"])
                    self.current_lines[ch["name"]].set_data(t_relative, ch["i_data"])

            # Set voltage plot style
            self.ax_voltage.relim()
            self.ax_voltage.autoscale_view()
            self.ax_voltage.set_xlim(-self.graph_duration, 0)

            # Set current plot style
            self.ax_current.relim()
            self.ax_current.autoscale_view()
            self.ax_current.set_xlim(-self.graph_duration, 0)

            self.canvas.draw()
        except Exception as e:
            logging.error(f"Error while updating the charts: {e}")

        if self._running:
            self.root.after(int(1000 / self.sampling_freq), self.update_plot)

    def read_serial(self):
        """Poll serial data periodically and buffer incoming events."""
        if not self._running:
            return
        if self.ser is None:
            logging.debug("Serial connection not set")
            if self._running:
                self.root.after(1000, self.read_serial)
        else:
            try:
                serfn.read_serial_values(self.ser, self.events, self.channels)
            except Exception as e:
                logging.error(f"Error while reading serial: {e}")
            if self._running:
                self.root.after(1, self.read_serial)

    def on_close(self) -> None:
        """Gracefully stop recurring callbacks, close serial port and destroy the Tk window."""
        logging.info("Shutting down GUI gracefully...")
        # Prevent further callbacks
        self._running = False
        if self._yaml_picker_process is not None:
            try:
                self._yaml_picker_process.terminate()
            except OSError as e:
                logging.warning("Could not close the system file picker: %s", e)
        # Try to close serial port if open
        try:
            if self.ser is not None:
                # Set channels to voltage regulation - setpoing 0
                setup_cfg = config.get("setup", {})
                for ch in self.channels:
                    cmd = f"{ch['name']} {setup_cfg.get('unit', 'v')}"
                    serfn.safe_write(self.ser, cmd)
                    cmd = f"{ch['name']} {setup_cfg.get('setpoint', 0)}"
                    serfn.safe_write(self.ser, cmd)
                serfn.close_serial_link(self.ser)
        except Exception:
            pass
        self.ser = None
        self.connected_connection = None
        try:
            self.root.destroy()
        except Exception:
            pass

    def get_user_panel(self) -> None:
        """
        To run once on startup to get switches states
        Subsequent events will be parsed by update_events function
        """
        if self.ser is not None:
            board_state = serfn.get_current_config(self.ser)
            if not board_state["communicating"]:
                # Close the connection of no answer from the pico
                serfn.close_serial_link(self.ser)
                self.ser = None
                self.connected_connection = None
            else:
                # Set the ammeter range and load the calibration
                self.range = int(board_state["ammeter_range"])
                self.reload_channel_calibration()
                for ch in self.channels:
                    state_key = f"{ch['name']}_pushpull_connected"
                    logging.debug(
                        f"Checking channel {ch['name']} state: switch on {board_state.get(state_key)}"
                    )
                    if board_state.get(state_key) == "True":
                        self.root.after(
                            0,
                            self.set_channel_status,
                            ch,
                            "Regulating",
                            "good",
                        )
                    else:
                        self.root.after(
                            0,
                            self.set_channel_status,
                            ch,
                            "Push-pull output disconnected",
                            "neutral",
                        )

    def update_ivp_monitor(self) -> None:
        for ch in self.channels:
            i, v = None, None
            if len(ch["v_data"]) > 0:
                v = ch["v_data"][-1]
            if len(ch["i_data"]) > 0:
                i = ch["i_data"][-1]
            if i is not None and v is not None:
                punit = "mW"
                p = i * v  # milliwatts since I is in mA
                if p > 100:
                    punit = "W"
                    p *= 1e-3
                ch["ivp_monitor"].config(
                    text=f"{i:.3f} mA @ {v:.2f} V  [ {p:.3f} {punit} ]"
                )
        if self._running:
            self.root.after(50, self.update_ivp_monitor)

    def create_connection_section(self, parent: tk.Misc) -> None:
        """Create the connection panel with device selection and status widgets.

        Args:
            parent: tk.Frame: parent frame to attach controls.
        """
        # Ligne 1: Device (gauche) | Baudrate (droite) - HORIZONTAUX
        main_row = ttk.Frame(parent)
        main_row.pack(fill=tk.X, pady=(2, 8))
        main_row.grid_columnconfigure(0, weight=1)
        main_row.grid_columnconfigure(1, weight=1)

        # GAUCHE: Device + Dropdown
        device_frame = ttk.Frame(main_row)
        device_frame.grid(row=0, column=0, sticky="w", padx=(10, 5), pady=2)

        ttk.Label(device_frame, text="Serial device").pack(anchor=tk.W)
        import glob

        self.device_ports = [
            p for p in glob.glob(config["setup"]["device"]) if "Bluetooth" not in p
        ]
        self.device_ports = self.device_ports or ["No device found"]

        self.device_var = tk.StringVar(value=self.device_ports[0])
        self.device_dropdown = ttk.Combobox(
            device_frame,
            textvariable=self.device_var,
            values=self.device_ports,
            width=18,
            state="readonly",
        )
        self.device_dropdown.pack(anchor=tk.W, pady=(0, 3))

        # DROITE: Baudrate + Textbox
        baud_frame = ttk.Frame(main_row)
        baud_frame.grid(row=0, column=1, sticky="e", padx=(5, 10), pady=2)

        ttk.Label(baud_frame, text="Baud rate").pack(anchor=tk.E)
        self.baud_var = tk.StringVar(value="115200")
        baud_entry = ttk.Entry(
            baud_frame,
            textvariable=self.baud_var,
            width=12,
            justify=tk.CENTER,
        )
        baud_entry.pack(anchor=tk.E, pady=(0, 3))

        # Ligne 2: Connect button pleine largeur
        self.connect_button = ttk.Button(
            parent,
            text="Connect",
            command=self.connect_pico,
            style="Accent.TButton",
        )
        self.connect_button.pack(fill=tk.X, padx=10, pady=(2, 8))

        # Line 3: Status connection
        self.connection_status = ttk.Label(
            parent,
            text="Disconnected",
            style="StatusAlert.TLabel",
        )
        self.connection_status.pack(fill=tk.X, padx=10, pady=(0, 5))

    def create_data_collection_section(self, parent: tk.Misc) -> None:
        row = ttk.Frame(parent)
        row.pack(fill=tk.X, pady=(2, 4))
        row.grid_columnconfigure(0, weight=1)
        row.grid_columnconfigure(1, weight=1)

        sampling_frame = ttk.Frame(row)
        sampling_frame.grid(row=0, column=0, sticky="w", padx=(10, 5), pady=2)
        ttk.Label(sampling_frame, text="Sampling (Hz)").pack(anchor=tk.W)
        self.sampling_var = tk.StringVar(value=str(self.sampling_freq))
        sampling_entry = ttk.Entry(
            sampling_frame,
            textvariable=self.sampling_var,
            width=12,
            justify=tk.CENTER,
        )
        sampling_entry.pack(anchor=tk.W, pady=(0, 3))

        time_frame = ttk.Frame(row)
        time_frame.grid(row=0, column=1, sticky="e", padx=(5, 10), pady=2)
        ttk.Label(time_frame, text="Chart window (s)").pack(anchor=tk.W)
        self.time_var = tk.StringVar(value=str(self.graph_duration))
        time_entry = ttk.Entry(
            time_frame,
            textvariable=self.time_var,
            width=12,
            justify=tk.CENTER,
        )
        time_entry.pack(anchor=tk.W, pady=(0, 3))

    def require_live_connection(self) -> tuple[str, int] | None:
        """Return the connected port and baud, or block when no live link exists."""
        if self.ser is None:
            self.connected_connection = None
            if self.connection_status is not None:
                self.connection_status.config(
                    text="Disconnected", style="StatusAlert.TLabel"
                )
            self.yaml_status.config(
                text="Connect to the Pico before running a YAML file",
                style="StatusAlert.TLabel",
            )
            return None

        try:
            is_open = getattr(self.ser, "is_open", True)
        except Exception:
            is_open = False
        if not is_open:
            self.ser = None
            self.connected_connection = None
            if self.connection_status is not None:
                self.connection_status.config(
                    text="Disconnected", style="StatusAlert.TLabel"
                )
            self.yaml_status.config(
                text="Connect to the Pico before running a YAML file",
                style="StatusAlert.TLabel",
            )
            return None

        if self.device_var is None:
            self.yaml_status.config(
                text="Connection controls are not initialized",
                style="StatusAlert.TLabel",
            )
            return None

        try:
            baud = int(self.baud_var.get())
        except ValueError:
            self.yaml_status.config(
                text="Enter a valid baud rate", style="StatusAlert.TLabel"
            )
            return None

        panel_connection = (self.device_var.get(), baud)
        if self.connected_connection is None:
            self.connected_connection = panel_connection

        if panel_connection != self.connected_connection:
            self.yaml_status.config(
                text="Connection settings changed; reconnect before running",
                style="StatusAlert.TLabel",
            )
            return None

        return panel_connection

    def connect_pico(self):
        """Open serial connection and set initial panel state from Pico."""
        if self.yaml_process is not None:
            return

        device_var = self.device_var
        connection_status = self.connection_status
        if not isinstance(device_var, tk.StringVar) or connection_status is None:
            self.yaml_status.config(
                text="Connection controls are not initialized",
                style="StatusAlert.TLabel",
            )
            return

        if self.ser is not None:
            connection_status.config(
                text="Already connected", style="StatusGood.TLabel"
            )
            return

        try:
            port = device_var.get()
            baud = int(self.baud_var.get())

            self.ser = serfn.setup_serial_link(port, baud)
            self.connected_connection = None
            self.get_user_panel()
            if self.ser is None:
                connection_status.config(
                    text=f"No reply from {port}", style="StatusAlert.TLabel"
                )
            else:
                self.connected_connection = (port, baud)
                connection_status.config(
                    text=f"Connected: {port} @ {baud}", style="StatusGood.TLabel"
                )
                logging.info(f"Connected to {port} @ {baud}")

                # Set the sampling frequency to 10 Hz
                serfn.safe_write(self.ser, f"set sampling {self.sampling_freq}")

                # Initialize channels
                for ch in self.channels:
                    self.update_channel(ch)

        except Exception as e:
            connection_status.config(
                text=f"Connection failed: {str(e)}", style="StatusAlert.TLabel"
            )
            logging.error(f"Connection error: {e}")
            self.ser = None
            self.connected_connection = None

    def create_yaml_section(self, parent: tk.Misc) -> None:
        self.run_yaml_button = ttk.Button(
            parent,
            text="Run YAML sweep...",
            command=self.select_and_run_yaml,
            style="Accent.TButton",
        )
        self.run_yaml_button.pack(fill=tk.X, padx=10, pady=(8, 4))

        self.stop_yaml_button = ttk.Button(
            parent,
            text="Stop YAML run",
            command=self.stop_yaml_run,
            state=tk.DISABLED,
        )
        self.stop_yaml_button.pack(fill=tk.X, padx=10, pady=4)

        self.show_yaml_output_button = ttk.Button(
            parent,
            text="Show YAML log",
            command=self.show_yaml_output,
            state=tk.DISABLED,
        )
        self.show_yaml_output_button.pack(fill=tk.X, padx=10, pady=4)

        self.show_calibration_button = ttk.Button(
            parent,
            text="Show calibration",
            command=self.show_calibration,
        )
        self.show_calibration_button.pack(fill=tk.X, padx=10, pady=4)

        self.yaml_status = ttk.Label(
            parent,
            text="No YAML run",
            anchor=tk.W,
            style="StatusNeutral.TLabel",
        )
        self.yaml_status.pack(fill=tk.X, padx=2, pady=(0, 5))

    def create_calibration_section(self, parent: tk.Misc) -> None:
        folder_row = ttk.Frame(parent)
        folder_row.pack(fill=tk.X, padx=10, pady=(10, 8))
        ttk.Label(folder_row, text="Calibration folder").pack(anchor=tk.W)

        folder_controls = ttk.Frame(folder_row)
        folder_controls.pack(fill=tk.X, pady=(3, 0))
        self.calibration_folder_var = tk.StringVar(value=str(self.calibpath))
        self.calibration_folder_entry = ttk.Entry(
            folder_controls,
            textvariable=self.calibration_folder_var,
        )
        self.calibration_folder_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.calibration_folder_entry.bind(
            "<Return>", lambda _event: self.apply_calibration_folder()
        )
        self.calibration_folder_entry.bind(
            "<FocusOut>", lambda _event: self.apply_calibration_folder()
        )
        ttk.Button(
            folder_controls,
            text="Browse...",
            command=self.browse_calibration_folder,
        ).pack(side=tk.LEFT, padx=(6, 0))

        self.calibration_tree = ttk.Treeview(
            parent,
            columns=("calibration", "file", "status"),
            show="headings",
            height=10,
        )
        self.calibration_tree.heading("calibration", text="Calibration")
        self.calibration_tree.heading("file", text="File")
        self.calibration_tree.heading("status", text="Status")
        self.calibration_tree.column("calibration", width=155, stretch=False)
        self.calibration_tree.column("file", width=300, stretch=True)
        self.calibration_tree.column("status", width=90, stretch=False, anchor=tk.CENTER)
        self.calibration_tree.tag_configure(
            "found", foreground=COLORS["good_fg"]
        )
        self.calibration_tree.tag_configure(
            "missing", foreground=COLORS["alert_fg"]
        )
        self.calibration_tree.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 8))

        for range_index in range(5):
            offset_file = OFFSET_CALIBRATION_FILES[range_index]
            coefficient_file = COEFFICIENT_CALIBRATION_FILES[range_index]
            self.calibration_tree.insert(
                "",
                tk.END,
                iid=f"offset-{range_index}",
                values=(f"Offset · range {range_index}", offset_file, "✗ Missing"),
                tags=("missing",),
            )
            self.calibration_tree.insert(
                "",
                tk.END,
                iid=f"coefficient-{range_index}",
                values=(f"Coefficient · range {range_index}", coefficient_file, "✗ Missing"),
                tags=("missing",),
            )

        button_row = ttk.Frame(parent)
        button_row.pack(fill=tk.X, padx=10, pady=(0, 10))
        ttk.Button(
            button_row,
            text="Run offset calibration",
            style="Accent.TButton",
            command=lambda: self.run_calibration("offsets_i_noload.yaml"),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        ttk.Button(
            button_row,
            text="Run coefficient calibration",
            style="Accent.TButton",
            command=lambda: self.run_calibration("coeffs_i_loaded.yaml"),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 0))

        self.refresh_calibration_files()

    def apply_calibration_folder(self) -> None:
        folder = self.calibration_folder_var.get().strip()
        new_path = Path(folder).expanduser().resolve() if folder else Path()
        path_changed = new_path != self.calibpath
        self.calibpath = new_path
        self.refresh_calibration_files()
        if path_changed:
            self.reload_channel_calibration()

    def reload_channel_calibration(self) -> None:
        """Reload calibration data into the live channels for the current range."""
        if self.range is None:
            logging.debug("No ammeter range known yet; skipping calibration reload")
            return

        try:
            calfn.load_calibration_files(self.range, self.channels, self.calibpath)
            logging.info(
                "ℹ️ Reloaded calibration for range %s from %s",
                self.range,
                self.calibpath,
            )
        except Exception as e:
            logging.error(
                f"Error getting the calibration for range {self.range}: {e}"
            )

    def browse_calibration_folder(self) -> None:
        initial_dir = self.calibpath if self.calibpath.is_dir() else Path.home()
        folder = filedialog.askdirectory(
            parent=self.root,
            title="Select calibration folder",
            initialdir=initial_dir,
            mustexist=True,
        )
        if folder:
            self.calibration_folder_var.set(folder)
            self.apply_calibration_folder()

    def refresh_calibration_files(self) -> None:
        if not hasattr(self, "calibration_tree"):
            return

        folder_is_set = bool(self.calibration_folder_var.get().strip())
        for range_index in range(5):
            files = (
                ("offset", OFFSET_CALIBRATION_FILES[range_index]),
                ("coefficient", COEFFICIENT_CALIBRATION_FILES[range_index]),
            )
            for kind, filename in files:
                found = folder_is_set and (self.calibpath / filename).is_file()
                self.calibration_tree.item(
                    f"{kind}-{range_index}",
                    values=(
                        f"{kind.title()} · range {range_index}",
                        filename,
                        "✓ Found" if found else "✗ Missing",
                    ),
                    tags=("found" if found else "missing",),
                )

    def run_calibration(self, recipe_name: str) -> None:
        if self._yaml_picker_process is not None:
            return
        if self.require_live_connection() is None:
            return

        folder_text = self.calibration_folder_var.get().strip()
        self.calibpath = Path(folder_text).expanduser().resolve() if folder_text else Path()
        try:
            self.calibpath.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.yaml_status.config(
                text=f"Cannot use calibration folder: {e}",
                style="StatusAlert.TLabel",
            )
            return

        self.calibration_folder_var.set(str(self.calibpath))
        self.refresh_calibration_files()
        recipe = app_paths.examples_dir() / recipe_name
        self.select_and_run_yaml(recipe, output_dir=self.calibpath)

    def select_yaml_file(self) -> None:
        initial_dir = app_paths.examples_dir()
        zenity = shutil.which("zenity") if sys.platform.startswith("linux") else None
        if zenity:
            env = os.environ.copy()
            if app_paths.is_frozen():
                original_library_path = env.pop("LD_LIBRARY_PATH_ORIG", None)
                if original_library_path is None:
                    env.pop("LD_LIBRARY_PATH", None)
                else:
                    env["LD_LIBRARY_PATH"] = original_library_path
            try:
                self._yaml_picker_process = subprocess.Popen(
                    [
                        zenity,
                        "--file-selection",
                        "--modal",
                        f"--title={YAML_PICKER_TITLE}",
                        f"--filename={initial_dir}/",
                        "--file-filter=YAML files | *.yaml *.yml",
                        "--file-filter=All files | *",
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=env,
                )
            except OSError as e:
                logging.warning("Could not open the system file picker: %s", e)
            else:
                self.run_yaml_button.config(state=tk.DISABLED)
                self.root.after(100, self.poll_yaml_picker)
                return

        self.select_yaml_file_with_tk(initial_dir)

    def select_yaml_file_with_tk(self, initial_dir: Path) -> None:
        selected_file = filedialog.askopenfilename(
            parent=self.root,
            title=YAML_PICKER_TITLE,
            initialdir=initial_dir,
            filetypes=(("YAML files", "*.yaml *.yml"), ("All files", "*")),
        )
        if selected_file:
            self.select_and_run_yaml(Path(selected_file))

    def poll_yaml_picker(self) -> None:
        process = self._yaml_picker_process
        if process is None:
            return
        if process.poll() is None:
            self.root.after(100, self.poll_yaml_picker)
            return

        stdout, stderr = process.communicate()
        self._yaml_picker_process = None
        self.run_yaml_button.config(state=tk.NORMAL)
        if process.returncode == 0:
            selected_file = stdout.removesuffix(b"\n")
            if selected_file:
                self.select_and_run_yaml(Path(os.fsdecode(selected_file)))
            return
        if process.returncode == 1 and not stdout:
            if stderr:
                logging.warning("System file picker reported: %s", os.fsdecode(stderr).strip())
            return
        logging.warning("System file picker failed: %s", os.fsdecode(stderr).strip())
        self.select_yaml_file_with_tk(app_paths.examples_dir())

    def select_and_run_yaml(
        self, yaml_file: Path | None = None, output_dir: Path | None = None
    ) -> None:
        if self.yaml_process is not None or self._yaml_picker_process is not None:
            return

        connection = self.require_live_connection()
        if connection is None:
            return
        port, baud = connection

        if yaml_file is None:
            self.select_yaml_file()
            return

        yaml_file = yaml_file.resolve()
        if not yaml_file.is_file():
            self.yaml_status.config(
                text=f"YAML recipe not found: {yaml_file}",
                style="StatusAlert.TLabel",
            )
            return

        device_var = self.device_var
        connection_status = self.connection_status
        if not isinstance(device_var, tk.StringVar) or connection_status is None:
            logging.error("Connection controls are not initialized")
            return

        try:
            baud = int(self.baud_var.get())
        except ValueError:
            self.yaml_status.config(
                text="Enter a valid baud rate", style="StatusAlert.TLabel"
            )
            return

        if self.ser is not None:
            serfn.close_serial_link(self.ser)
            self.ser = None
        self.connected_connection = None
        connection_status.config(
            text="Disconnected for YAML run", style="StatusNeutral.TLabel"
        )

        # The bundle directory is read-only, so run from a writable folder.
        working_dir = output_dir if output_dir is not None else yaml_file.parent

        if app_paths.is_frozen():
            # Re-execute this very binary in runner mode; `sys.executable` is
            # the bundled application, not a Python interpreter.
            command = [sys.executable, "run-yaml"]
        else:
            command = [sys.executable, str(app_paths.app_dir() / "yaml_runner.py")]
        command += [
            str(yaml_file),
            "-device",
            port,
            "-baud",
            str(baud),
            "--no-prompt",
            "--calibration-dir",
            str(self.calibpath),
        ]
        if output_dir is not None:
            command.extend(("--output-dir", str(output_dir)))

        try:
            self.yaml_process = subprocess.Popen(
                command,
                cwd=working_dir,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
        except OSError as e:
            self.yaml_status.config(
                text=f"Could not start YAML runner: {e}",
                style="StatusAlert.TLabel",
            )
            connection_status.config(
                text="Disconnected; reconnect to resume",
                style="StatusAlert.TLabel",
            )
            return

        self.yaml_run_file = yaml_file
        self.yaml_connection = (port, baud)
        self.yaml_stop_requested = False
        self.yaml_reader_thread = threading.Thread(
            target=self.read_yaml_output,
            args=(self.yaml_process,),
            daemon=True,
        )
        self.yaml_reader_thread.start()
        self.show_yaml_output()
        self.show_yaml_output_button.config(state=tk.NORMAL)
        self.yaml_output.config(state=tk.NORMAL)
        self.yaml_output.delete("1.0", tk.END)
        self.yaml_output.config(state=tk.DISABLED)
        self.tabs.select(self.setup_tab)
        self.tabs.tab(self.power_tab, state="disabled")
        self.run_yaml_button.config(state=tk.DISABLED)
        self.stop_yaml_button.config(state=tk.NORMAL)
        self.show_calibration_button.config(state=tk.DISABLED)
        self.connect_button.config(state=tk.DISABLED)
        self.yaml_status.config(
            text=f"Running {yaml_file.name}...", style="StatusGood.TLabel"
        )
        self.root.after(100, self.poll_yaml_run)

    def show_yaml_output(self) -> None:
        self.calibration_panel.pack_forget()
        self.yaml_output_frame.pack(fill=tk.BOTH, expand=True)

    def show_calibration(self) -> None:
        self.yaml_output_frame.pack_forget()
        self.calibration_panel.pack(fill=tk.BOTH, expand=True)

    def read_yaml_output(self, process: subprocess.Popen[str]) -> None:
        if process.stdout is None:
            return

        for line in process.stdout:
            self.yaml_output_queue.put(line)

    def drain_yaml_output(self) -> None:
        lines = []
        while True:
            try:
                lines.append(self.yaml_output_queue.get_nowait())
            except queue.Empty:
                break

        if lines:
            self.yaml_output.config(state=tk.NORMAL)
            self.yaml_output.insert(tk.END, "".join(lines))
            self.yaml_output.see(tk.END)
            self.yaml_output.config(state=tk.DISABLED)

    def poll_yaml_run(self) -> None:
        process = self.yaml_process
        if process is None:
            return

        self.drain_yaml_output()
        return_code = process.poll()
        reader_is_alive = (
            self.yaml_reader_thread is not None
            and self.yaml_reader_thread.is_alive()
        )
        if return_code is None or reader_is_alive:
            self.root.after(100, self.poll_yaml_run)
            return

        self.drain_yaml_output()
        run_file = self.yaml_run_file
        was_stopped = self.yaml_stop_requested
        self.yaml_process = None
        self.yaml_run_file = None
        self.yaml_stop_requested = False
        self.yaml_reader_thread = None
        self.tabs.tab(self.power_tab, state="normal")
        self.stop_yaml_button.config(state=tk.DISABLED)
        if was_stopped or return_code == 0:
            self.show_calibration()
        self.refresh_calibration_files()
        # Pick up any calibration file the run has just written
        self.reload_channel_calibration()

        if was_stopped:
            self.yaml_status.config(
                text="YAML run stopped", style="StatusNeutral.TLabel"
            )
        elif return_code == 0:
            self.yaml_status.config(
                text=f"Completed {run_file.name if run_file else 'YAML run'}",
                style="StatusGood.TLabel",
            )
        else:
            self.yaml_status.config(
                text=f"YAML run failed (exit code {return_code})",
                style="StatusAlert.TLabel",
            )

        self.reconnect_after_yaml()

    def reconnect_after_yaml(self) -> None:
        connection = self.yaml_connection
        if connection is None or self.connection_status is None:
            self.run_yaml_button.config(state=tk.NORMAL)
            self.connect_button.config(state=tk.NORMAL)
            return

        port, baud = connection
        self.connection_status.config(
            text=f"Reconnecting to {port}...", style="StatusNeutral.TLabel"
        )
        self.connect_button.config(state=tk.DISABLED)
        self.reconnect_result_queue = queue.Queue()
        self.reconnect_thread = threading.Thread(
            target=self.reconnect_worker,
            args=(port, baud),
            daemon=True,
        )
        self.reconnect_thread.start()
        self.root.after(100, self.poll_reconnect)

    def reconnect_worker(self, port: str, baud: int) -> None:
        ser = None
        try:
            ser = serfn.setup_serial_link(port, baud)
            if ser is None:
                self.reconnect_result_queue.put(
                    (None, {}, None, f"Could not open {port}")
                )
                return

            board_state = serfn.get_current_config(ser)
            if not board_state.get("communicating"):
                serfn.close_serial_link(ser)
                self.reconnect_result_queue.put(
                    (None, board_state, None, f"No reply from {port}")
                )
                return

            range_index = int(board_state["ammeter_range"])
            try:
                calfn.load_calibration_files(range_index, self.channels, self.calibpath)
            except Exception as e:
                logging.error(
                    "Error loading calibration for range %s: %s", range_index, e
                )

            if not self._running:
                serfn.close_serial_link(ser)
                return

            self.reconnect_result_queue.put((ser, board_state, range_index, None))
        except Exception as e:
            if ser is not None:
                serfn.close_serial_link(ser)
            self.reconnect_result_queue.put((None, {}, None, str(e)))

    def poll_reconnect(self) -> None:
        connection = self.yaml_connection
        try:
            ser, board_state, range_index, error = (
                self.reconnect_result_queue.get_nowait()
            )
        except queue.Empty:
            if self.reconnect_thread is not None and self.reconnect_thread.is_alive():
                self.root.after(100, self.poll_reconnect)
                return
            ser, board_state, range_index, error = (
                None,
                {},
                None,
                "Reconnect ended without a result",
            )

        self.reconnect_thread = None
        self.yaml_connection = None
        self.connect_button.config(state=tk.NORMAL)
        self.run_yaml_button.config(state=tk.NORMAL)

        if ser is None or error is not None or range_index is None:
            self.ser = None
            if self.connection_status is not None:
                self.connection_status.config(
                    text=f"Reconnect failed: {error or 'unknown error'}",
                    style="StatusAlert.TLabel",
                )
            return

        self.ser = ser
        self.connected_connection = connection
        self.range = range_index
        self.events.clear()
        for ch in self.channels:
            for key in ("v_data", "i_data", "t_data", "sp_data"):
                ch[key].clear()
            state_key = f"{ch['name']}_pushpull_connected"
            if board_state.get(state_key) == "True":
                self.set_channel_status(ch, "Regulating", "good")
            else:
                self.set_channel_status(ch, "Push-pull output disconnected", "neutral")

        serfn.safe_write(self.ser, f"set sampling {self.sampling_freq}")
        for ch in self.channels:
            self.update_channel(ch)

        if self.connection_status is not None:
            port, baud = connection if connection is not None else ("serial port", 0)
            self.connection_status.config(
                text=f"Connected: {port} @ {baud}",
                style="StatusGood.TLabel",
            )

    def stop_yaml_run(self) -> None:
        process = self.yaml_process
        if process is None or process.poll() is not None:
            return

        self.yaml_stop_requested = True
        self.yaml_status.config(
            text="Stopping YAML run...", style="StatusNeutral.TLabel"
        )
        self.stop_yaml_button.config(state=tk.DISABLED)
        process.terminate()

    def run(self):
        """Start GUI polling loops and enter the Tkinter main event loop."""
        self.read_serial()
        self.update_events()
        self.update_ivp_monitor()
        self.update_plot()
        self.root.mainloop()


def main(argv: list[str] | None = None) -> int:
    """Load the global configuration and start the GUI.

    Arguments:
        - argv: list[str] | None: unused, accepted for entry-point symmetry.

    Returns:
        - int: process exit code.
    """
    global config

    configure_logging()
    config_path = app_paths.find_config(CONFIG_FILENAME)
    try:
        # Read global configuration file
        loaded = yaml.safe_load(config_path.read_text())
        if loaded is None:
            logging.error(f"Cant open configuration yaml file {config_path}")
            return 1
        config = loaded
        app = RealTimeGUI()
        app.run()
        return 0
    except Exception as e:
        logging.error(f"Error while opening {config_path}: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
