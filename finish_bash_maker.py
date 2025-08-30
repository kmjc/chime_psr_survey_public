import os, sys
from utils import (
    sbatch_preamble_most_from_config,
    sbatch_modules_env_from_specific_config,
    string_commands_together,
)
import yaml
import argparse

def write_finish_sbatch(config, which_one):
    """
    which_one = 1 => finish_up (after ffa and prepfold/pulsarx folds)
    which_one = 2 => finish_up_tar_more (after folded ffa candidates. Everything else you want to preserve from the pointing)

    Shouldn't happen but don't ever want to run two of these jobs in the same dir at same time.
    Check the other isn't running or make it a dependency

    Need to run this in the directory would run finish_up.py etc in, aka the pointing dir
    """
    if which_one not in [1,2]:
        raise AttributeError(f"which_one ({which_one}) must be 1 or 2")

     # slurm preamble
    # get pointing/some other identifying factor assumed to be in slurm name
    point_id = os.path.basename(os.getcwd())

    script_config = config["finish"]
    sbatch_name = f"finish{which_one}.batch"
    sbatch_str = (
        sbatch_preamble_most_from_config(
            script_config["time"],
            script_config["memory"],
            f"slurm-finish-{point_id}",
            config,
            mailcode="finish",
        )
        + sbatch_modules_env_from_specific_config(script_config, config["envs"], config["modulefiles"])
    )

    pipe_dir = config["pipeline_dir"]

    if which_one == 1:
        cmds = [
            f"python {os.path.join(pipe_dir, 'finish_up.py')}",
            "mkdir -p ../globus_sync",
            "mv *.tar.gz ../globus_sync/",
        ]
        dont_echo = [1]
    else:
        cmds = [
            f"python {os.path.join(pipe_dir, 'finish_up_tar_more.py')}",
            f"python {os.path.join(pipe_dir, 'check_pipeline_times.py')} >> {point_id}_time_summary.txt",
            "mkdir -p ../globus_sync",
            "mv *.tar.gz ../globus_sync/",
            f"mv {point_id}_time_summary.txt ../globus_sync/"
        ]
        dont_echo = [2]

    sbatch_str += string_commands_together(cmds, dontecho=dont_echo)

    sbatch_str += "\necho DONE\n"

    with open(sbatch_name, "w") as f:
        f.write(sbatch_str)

    return sbatch_name


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Write a sbatch script to finish up and tar things. Run inside the point<x> directory",
    )

    parser.add_argument(
        "which_one",
        type=int,
        help="1 for finish_up.py, 2 for finish_up_tar_more.py"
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

    script = write_finish_sbatch(config, args.which_one)
    if not script:
        sys.exit(1)
