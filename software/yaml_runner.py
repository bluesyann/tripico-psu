from pathlib import Path
import yaml
from jsonschema import validate, ValidationError
import pandas as pd
import asyncio

import matplotlib.pyplot as plt

plt.ion()  # Enable interactive mode

import argparse
import logging
import os
import signal
import threading
from logging.handlers import RotatingFileHandler
from types import FrameType
from typing import cast

import app_paths
import serial_functions as serfn
import calib_functions as calfn

PLOT_INTERVAL = 1.0  # seconds

CONFIG_FILENAME = "tripico-psu_config.yaml"
SCHEMA_FILENAME = "validation_schema.yaml"


def is_valid_file(parser, arg):
    """Argparse type helper to validate that the provided path exists.

    Arguments:
        - parser: argparse.ArgumentParser: used to report errors.
        - arg: str: path argument from CLI.

    Returns:
        - Path: validated path object.
    """
    if not os.path.isfile(arg):
        parser.error(f"The file {arg} does not exist!")
    else:
        return Path(arg)


def build_parser() -> argparse.ArgumentParser:
    """Create the command line parser for the characterization runner."""
    parser = argparse.ArgumentParser(
        prog="tripico-psu run-yaml",
        description="Run voltage sweeps or monitor the multichannel Voltage/Current sensing inteface.",
    )
    parser.add_argument(
        "file",
        type=lambda x: is_valid_file(parser, x),
        help="YAML file describing the process.",
    )
    parser.add_argument(
        "-device",
        type=str,
        default="/dev/ttyACM0",
        help="Path to the Raspberry Pico device.",
    )
    parser.add_argument(
        "-baud", type=int, default=115200, help="Baud rate for serial communication."
    )
    parser.add_argument(
        "--calibration-dir",
        type=Path,
        default=None,
        help="Override the calibration folder from the global configuration.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Directory for characterization data and plots (defaults to the YAML file's folder).",
    )
    parser.add_argument(
        "-d", "--debug", action="store_true", help="Activate debug logging."
    )
    parser.add_argument(
        "--no-prompt",
        action="store_true",
        help="Don't wait for interactive prompt at the end of a characterization",
    )
    return parser


def configure_logging(debug: bool = False) -> None:
    """Attach rotating-file and stream handlers to the root logger."""
    level = logging.DEBUG if debug else logging.INFO

    file_handler = RotatingFileHandler(
        app_paths.log_file("tripico-psu_run_yaml.log"),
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

    logging.basicConfig(level=level, handlers=[file_handler, stream_handler], force=True)


def validate_yaml(data_file: Path, schema_file: Path) -> bool:
    """Validate YAML data against a JSON schema.

    Arguments:
        - data_file: Path: path to YAML file with input configuration.
        - schema_file: Path: path to schema YAML file.

    Returns:
        - bool: True if validation succeeds, False on error.
    """
    logging.info(f"ℹ️ Checking if {data_file} has a valid schema")

    # Load YAML files
    with open(data_file) as f:
        data = yaml.safe_load(f)
    with open(schema_file) as f:
        schema = yaml.safe_load(f)

    try:
        validate(instance=data, schema=schema)
        logging.info("✓ Valid YAML!")
        return True
    except ValidationError as e:
        logging.error(f"✗ Validation failed: {e.message}")
        return False


def create_channels(config: dict) -> list:
    """Create channel data containers from setup configuration."""
    channel_names = config.get("setup", {}).get("channels", [])
    default_setpoint = config.get("setup", {}).get("setpoint", 0)
    default_max_power = config.get("setup", {}).get("max_power", 1)

    channels = []
    for name in channel_names:
        channels.append(
            {
                "name": name,
                "v_data": [],
                "i_data": [],
                "t_data": [],
                "sp_data": [],
                "setpoint": default_setpoint,
                "max_power": default_max_power,
                "i_offset": None,
                "i_coef": 1.0,
            }
        )
    return channels


def get_channel_time_series(channels: list) -> pd.DataFrame:
    """Aggregate channel time-series into a single normalized DataFrame."""
    df = pd.DataFrame()
    if not channels:
        logging.warning("No channels provided to build time series")
        return df

    try:
        for ch in channels:
            chdf = pd.DataFrame(
                list(zip(ch["t_data"], ch["v_data"], ch["i_data"], ch["sp_data"])),
                columns=["t", f"v{ch['name']}", f"i{ch['name']}", f"sp{ch['name']}"],
            )
            df = chdf if df.empty else pd.merge(df, chdf, on="t", how="outer")

        if not df.empty:
            df["t"] = df["t"] - df["t"].min()

        return df
    except Exception as e:
        logging.error("Error while building the dataframe from channels: %s", e)
        return pd.DataFrame()


async def static_run(static: dict) -> None:
    """Hold current setpoints for a fixed duration during a static test.

    Arguments:
        - static: dict: contains `duration` in seconds.

    Returns:
        - None
    """
    duration = static["duration"]
    logging.info(f"⏳ getting data for {duration} seconds...")
    await asyncio.sleep(duration)
    logging.info("✓ Static run completed.")


async def plot_values(channels: list, par: dict, dir: Path):
    """Plot channel quantity over time using a live matplotlib loop.

    Arguments:
        - channels: list: list of channel dictionaries with time series.
        - par: dict: plotting parameters (x, y, color, labels, file, etc.).
        - dir: Path: folder to save plot files when requested.

    Returns:
        - None
    """
    _, ax = plt.subplots()
    logging.info(f"ℹ️ Starting plot for {par}")
    while True:
        try:
            df = get_channel_time_series(channels)

            if len(df) > 5:
                logging.debug(f"Plotting {len(df)} data points")

                ax.clear()  # Clear the axes
                size = par.get("size", 10)  # Default dot size
                if par.get("color") is not None:
                    for y in par["y"]:
                        ax.scatter(
                            df[par["x"]], df[y], label=y, c=df[par["color"]], s=size
                        )
                else:
                    for y in par["y"]:
                        ax.scatter(df[par["x"]], df[y], label=y, s=size)
                ax.set_xlabel(par["xlabel"])
                ax.set_ylabel(par["ylabel"])
                ax.set_title(par["name"])
                ax.grid()
                plt.draw()  # Update the plot
                if "file" in par:
                    plt.savefig(dir / par["file"])  # Save the figure to file
                plt.pause(0.01)  # Small pause to allow rendering
        except Exception as e:
            logging.error(f"Error while drawing chart: {e}")

        await asyncio.sleep(PLOT_INTERVAL)


async def run(args: argparse.Namespace) -> int:
    """Entry point for running the full characterization workflow.

    Reads configuration, initializes hardware, executes sweeps/static tests,
    and saves CSV output as configured.

    Arguments:
        - args: argparse.Namespace: parsed command line options.

    Returns:
        - int: process exit code (0 on success).
    """
    usr_file = args.file
    working_dir = usr_file.parents[0]

    # Read global configuration file
    config_path = app_paths.find_config(CONFIG_FILENAME)
    try:
        config = yaml.safe_load(config_path.read_text())
    except OSError as e:
        logging.error("✗ Unable to read %s: %s", config_path, e)
        return 1
    if not config:
        logging.error("✗ Unable to read %s", config_path)
        return 1

    channels = create_channels(config)
    if not channels:
        logging.error("✗ No channels were configured. Check %s", config_path)
        return 1

    calibration_folder = args.calibration_dir or Path(
        config["setup"]["calibration_folder"]
    )
    data_output_dir = args.output_dir or working_dir

    # Validate input YAML file against schema
    usr_input_path = Path(usr_file)
    validation_schema_path = app_paths.bundled(SCHEMA_FILENAME)
    if not validate_yaml(usr_input_path, validation_schema_path):
        return 1

    usr_input = yaml.safe_load(usr_input_path.read_text())
    use_calibration = usr_input.get("use_calibration", True)
    use_offsets = usr_input.get("use_offsets", use_calibration)
    use_coefficients = usr_input.get("use_coefficients", use_calibration)

    ser = serfn.setup_serial_link(args.device, args.baud)
    if ser is None:
        logging.error("✗ Could not connect to serial device %s", args.device)
        return 1

    exit_code = 0
    stop_requested = threading.Event()
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    def signal_handler(_signum: int, _frame: FrameType | None) -> None:
        stop_requested.set()
        loop.call_soon_threadsafe(stop_event.set)

    for stop_signal in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(stop_signal, signal_handler)
        except (NotImplementedError, ValueError):
            pass

    try:
        for carac in usr_input.get("caracs", []):
            logging.info("ℹ️ Running characterization: %s", carac.get("name"))

            range_index = serfn.wait_until_panel_ready(
                ser, carac["init"], stop_requested
            )
            if stop_requested.is_set():
                serfn.initialize_channels(None, ser)
                break
            if range_index is None:
                logging.error("✗ Could not determine the ammeter range")
                continue

            calfn.load_calibration_files(
                range_index,
                channels,
                calibration_folder,
                load_offsets=use_offsets,
                load_coefficients=use_coefficients,
            )

            serfn.initialize_channels(carac["init"], ser)
            if stop_requested.is_set():
                serfn.initialize_channels(None, ser)
                break

            for channel in channels:
                for key in ("v_data", "i_data", "t_data", "sp_data"):
                    channel[key].clear()

            events = []
            tasks: list[asyncio.Task[object]] = [
                asyncio.create_task(serfn.read_serial_loop(ser, events, channels))
            ]
            if "sweep" in carac:
                tasks.append(asyncio.create_task(serfn.run_sweep(carac["sweep"], ser)))
            elif "static" in carac:
                tasks.append(asyncio.create_task(static_run(carac["static"])))
            else:
                logging.error(
                    "✗ No sweep or static defined in carac %s", carac.get("name")
                )
                serfn.initialize_channels(None, ser)
                continue

            for chart in carac.get("plots", []):
                tasks.append(
                    asyncio.create_task(plot_values(channels, chart, data_output_dir))
                )

            stop_task: asyncio.Task[object] = asyncio.create_task(stop_event.wait())
            _, pending = await asyncio.wait(
                [*tasks, stop_task],
                return_when=asyncio.FIRST_COMPLETED,
            )

            if stop_event.is_set():
                logging.info("✓ Stopping due to external signal")
            else:
                logging.info("✓ First task completed; canceling others")

            for task in pending:
                task.cancel()
            pending_tasks = cast(list[asyncio.Task[object]], list(pending))
            await asyncio.gather(*pending_tasks, return_exceptions=True)

            serfn.initialize_channels(None, ser)

            if "datafile" in carac:
                data_df = get_channel_time_series(channels)
                output_path = data_output_dir / carac["datafile"]
                output_path.parent.mkdir(parents=True, exist_ok=True)
                data_df.to_csv(output_path, index=False)
                logging.info("✓ Results saved to %s", output_path)

            if stop_requested.is_set():
                break

            if not args.no_prompt:
                try:
                    await asyncio.to_thread(
                        input, "Press Enter to end this characterization"
                    )
                except Exception as e:
                    logging.warning("Could not display prompt: %s", e)

    except Exception as e:
        logging.error("✗ Unexpected failure in main: %s", e)
        exit_code = 1

    finally:
        serfn.close_serial_link(ser)

    return exit_code


def main(argv: list[str] | None = None) -> int:
    """Parse arguments, configure logging and run the characterization.

    Arguments:
        - argv: list[str] | None: argument list, defaults to ``sys.argv[1:]``.

    Returns:
        - int: process exit code.
    """
    args = build_parser().parse_args(argv)
    configure_logging(args.debug)
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
