import sys, os, copy
sys.path.append("/home/username/chime_psr_survey_pipeline")
from pipeline import SAcct
from collections import defaultdict
from utils import hms_to_hours,parse_mem_str
import subprocess
import yaml
from math import ceil
import logging
import argparse

all_stages = ["preprocess", "dedisp", "bin2datinf", "fft", "ffa", "ffa_unpack", "sifting", "folding", "folding_pulsarx", "ffa_folding", "ffa_folding_pulsarx"]


def pretty_string_times_dict(times_dict):
    out_str = ""
    for ky, val in times_dict.items():
        out_str+= f"{ky}: {val:.2f} hrs\n"
    return out_str

parser = argparse.ArgumentParser(
    formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    description="Check times taken for pipeline to run",
)

parser.add_argument(
    "-s",
    "--stages",
    help="Which stages of the pipeline to check",
    nargs='+',
    default=all_stages,
)


parser.add_argument(
    "-v",
    "--verbose",
    help="Increase logging level to debug",
    action="store_const",
    dest="loglevel",
    const=logging.DEBUG,
    default=logging.INFO,
)

# args = parser.parse_args(args_in)
args = parser.parse_args()

handlers = [logging.StreamHandler(sys.stdout)]
logging.basicConfig(
    format="%(asctime)s %(levelname)s:%(message)s",
    datefmt="%d-%b-%y %H:%M:%S",
    level=args.loglevel,
    handlers=handlers
)

# assuming submitted_jobs.yaml exists and contains all jobs ran
with open("submitted_jobs.yaml", "r") as fin:
    submitted = yaml.safe_load(fin)

logging.info(f"Querying stages {args.stages}")
logging.info("All times given in hours")

all_jobs = list(submitted.keys())
sacct = SAcct(copy.deepcopy(all_jobs))
stages = args.stages
times = {stage: 0 for stage in stages}
eff_ncpu_times = {stage: 0 for stage in stages}
ncpu_times = {stage: 0 for stage in stages}
logging.debug(f"all_jobs: {all_jobs}")
for j in all_jobs:
    stg = submitted[j]['stage']
    if stg in stages:
        logging.debug(f"Found job {j} in {stg}")
        if not sacct.cancelled(j):
            tm = sacct.runtime_float(j)
            times[stg] += tm
            ncpu_times[stg] += sacct.ncpus(j)*tm
            eff_ncpu_times[stg] += sacct.ncpus_eff(j)*tm

logging.info(f"times:\n{pretty_string_times_dict(times)}")
logging.info(f"times accounting for ncpu:\n{pretty_string_times_dict(ncpu_times)}")
logging.info(f"times accounting for effective ncpu due to memory requirements:\n{pretty_string_times_dict(eff_ncpu_times)}")

# total
non_farm_tot = sum(ncpu_times.values())
logging.info(f"Non-farm jobs (accounting for ncpu): {non_farm_tot} hrs")
if "fft" in stages:
    tfarm = float(subprocess.getoutput("awk '{s+=$1} END {print s/3600}' fft_farm/TMP*/times"))
    logging.info(f"farm jobs: {tfarm} hrs")
logging.info(f"TOTAL: {tfarm+non_farm_tot} hrs")
