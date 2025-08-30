import glob
import os, sys
from utils import (
    sbatch_preamble_most_from_config,
    sbatch_modules_env_from_specific_config,
    dict_to_argparse_format,
    sbatch_pythonpath,
    or_exit_with_message,
    string_commands_together,
)
import yaml
import argparse

# still looking at 36G per cDM for ffa dat files. Will need to do in chunks somehow
# . . . or just don't transfer them? see how slow
# ffa_dirs = [f"fdmt_{cdm:.{dmprec}f}/ffa" for cdm in cdms]
# check_ffa_cmds = [f"python {os.path.join(config["pipeline_dir"], "check_ffa.py")} {ffa_dir}/ffa_dats.yaml {ffa_dir}" for ffa_dir in ffa_dirs]


def write_sifting_sbatch(config, configfn):
    # slurm preamble
    script_config = config["sift_fft"]
    sbatch_name = f"sifting.batch"
    sbatch_str = (
        sbatch_preamble_most_from_config(
            script_config["time"],
            script_config["memory"],
            f"slurm-accelsift",
            config,
        )
        + sbatch_modules_env_from_specific_config(script_config, config["envs"], config["modulefiles"])
        + sbatch_pythonpath(config)
    )

    # make allyamls file
    all_yamls_cmds = [
        "echo Make allyamls file",
        'grep -h -e ".inf" fdmt_*/*.fdmt.yaml > allinfs.yaml'
    ]
    sbatch_str += string_commands_together(all_yamls_cmds, failure_message="allinfs.yaml not made, exiting")

    # sbatch_str += "\ncd $SLURM_TMPDIR\n"
    outcandsfile = os.path.join(os.getcwd(), f"cands_ACCEL")
    allinfsfile = os.path.join(os.getcwd(), "allinfs.yaml")
    accelglob = "fft_farm/results/*/ACCEL_<zmax>_*"
    sbatch_str += "\n\necho 'Starting sift'\n"

    sift_farm_opts = {
        "configfn": configfn,
        "amalgamated": "",
        "infyaml": allinfsfile,
        "outfile": outcandsfile,
        "pointing_dir" : os.getcwd(),
        "accelglob": f"'{accelglob}'",  # accelglob must be in '' NOT "" or echo_date_cmd goes wrong
        #  "no_fold": "",
    }

    tmpopts = []
    for x, y in sift_farm_opts.items():
        if y == "":
            tmpopts.append(f"--{x}")
        else:
            tmpopts.append(f"--{x} {y}")
    opts = " ".join(tmpopts)

    sifting_cmd = f"python {os.path.join(config['pipeline_dir'], 'sift_farm.py')} {opts}"
    sbatch_str += string_commands_together([sifting_cmd], failure_message="Problem during sifting")
    sbatch_str += f"\necho 'Sifting done'\n"

    with open(sbatch_name, "w") as f:
        f.write(sbatch_str)

    return sbatch_name


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Write a sbatch script to sift accelsearch results based on options set in config. Run inside the point<x> directory",
    )

    parser.add_argument(
        "-config",
        "--configfn",
        type=str,
        default=os.path.join(os.path.dirname(__file__), "psr_survey_config.yaml"),
        help="yaml file containing the survey parameters",
    )

    args = parser.parse_args()

    # get config
    if not os.path.exists(args.configfn):
        raise AttributeError(f"Configuration file {args.configfn} does not exist")
    with open(args.configfn) as f:
        config = yaml.safe_load(f)

    script = write_sifting_sbatch(config, args.configfn)
    if not script:
        sys.exit(1)
