from pipeline import parse_metafarm_output
import subprocess
import sys


# when load from pipeline it implements that script's handle_exception, so need to override
def handle_exception(exc_type, exc_value, exc_traceback):
    raise RuntimeError(
        "Uncaught exception", exc_info=(exc_type, exc_value, exc_traceback)
    )

sys.excepthook = handle_exception

fft_farm_query = subprocess.getoutput("module load meta-farm; query.run")
fft_farm_status = parse_metafarm_output(fft_farm_query)
if fft_farm_status == "COMPLETE":
    sys.exit(0)
else:
    sys.exit(1)