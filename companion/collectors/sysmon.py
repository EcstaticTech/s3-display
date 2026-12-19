"""Desktop CPU, RAM, and NVIDIA GPU telemetry collection."""

import subprocess

import psutil


def read_nvidia_gpu() -> tuple[str, str]:
    try:
        output = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            stderr=subprocess.DEVNULL,
            timeout=1.5,
            text=True,
        ).strip()
        utilization, temperature = (
            part.strip() for part in output.splitlines()[0].split(",")
        )
        return f"{utilization} %", f"{temperature} C"
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return "N/A", "N/A"


class SysmonCollector:
    """Collect and format one telemetry frame for the sysmon card."""

    def __init__(self) -> None:
        psutil.cpu_percent(interval=None)

    def collect(self) -> dict:
        cpu = round(psutil.cpu_percent(interval=None))
        ram = round(psutil.virtual_memory().percent)
        gpu_load, gpu_temp = read_nvidia_gpu()
        return {
            "type": "telemetry",
            "card": "sysmon",
            "items": [
                {"k": "CPU Load", "v": f"{cpu} %"},
                {"k": "RAM Used", "v": f"{ram} %"},
                {"k": "GPU Load", "v": gpu_load},
                {"k": "GPU Temp", "v": gpu_temp},
            ],
        }
