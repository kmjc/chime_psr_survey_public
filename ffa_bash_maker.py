import os, sys
from utils import (
    sbatch_preamble_most_from_config,
    sbatch_modules_env_from_specific_config,
    string_commands_together,
)
import yaml
import argparse


def write_ffa_sbatch(config, riptide_configfn):
    # slurm preamble
    script_config = config["ffa"]
    sbatch_name = f"ffa.batch"
    sbatch_str = (
        sbatch_preamble_most_from_config(
            script_config["time"],
            script_config["memory"],
            f"slurm-ffa",
            config,
            cpus=script_config.get("cpus", 1),
        )
        + sbatch_modules_env_from_specific_config(script_config, config["envs"], config["modulefiles"])
    )

    sbatch_str += f"\nmkdir -p products\n"

    logname = "slurm-ffa-${SLURM_JOB_ID}.out"
    ffa_cmds = [
        f"rffa -c {riptide_configfn} -f {logname} -o products *.inf",
        "rm *.dat *.inf"
    ]

    sbatch_str += string_commands_together(ffa_cmds, failure_message="Failed on ffa")

    with open(sbatch_name, "w") as f:
        f.write(sbatch_str)

    return sbatch_name


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Write a sbatch script to run riptide based on options set in config. Run inside the point<x>/ffa directory",
    )

    parser.add_argument(
        "-config",
        "--configfn",
        type=str,
        default=os.path.join(os.path.dirname(__file__), "psr_survey_config.yaml"),
        help="yaml file containing the survey parameters",
    )

    parser.add_argument(
        "--riptide",
        type=str,
        help="riptide configuration file. If not set will check in config",
    )

    args = parser.parse_args()

    # get config
    if not os.path.exists(args.configfn):
        raise AttributeError(f"Configuration file {args.configfn} does not exist")
    with open(args.configfn) as f:
        config = yaml.safe_load(f)


    # get riptide config
    if args.riptide is not None:
        if os.path.exists(args.riptide):
            riptide_configfn = args.riptide
        else:
            raise AttributeError(f"{args.riptide} does not exist")
    else:
        riptide_configfn = config["ffa"].get("riptide_config", "")
        if not riptide_configfn:
            raise AttributeError(f"riptide_config neither passed in as argument nor found in {args.configfn}")

        # deal with relative filename
        if riptide_configfn[0] != "/":
            riptide_configfn = os.path.join(os.path.dirname(args.configfn), riptide_configfn)
            riptide_configfn = os.path.abspath(riptide_configfn)

        if not os.path.exists(riptide_configfn):
            raise AttributeError(f"{riptide_configfn} does not exist")

    sbatch_name = write_ffa_sbatch(config, riptide_configfn)
    if not sbatch_name:
        sys.exit(1)
