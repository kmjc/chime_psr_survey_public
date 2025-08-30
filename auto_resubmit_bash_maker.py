import argparse
from utils import (
    sbatch_preamble_most_from_config, 
    sbatch_modules_env_from_specific_config, 
    string_commands_together,
)
import yaml
import sys, os

def write_auto_resubmit_sbatch(config, configfn):
    sbatch_name = "resubmit.batch"
    script_config = config.get("auto_resubmit", {"time":"00:15:00", "memory": "4M"})
    sbatch_str = sbatch_preamble_most_from_config(
        script_config["time"],
        script_config["memory"],
        "slurm-resubmit-pipeline",
        config,
        mailcode="auto_resubmit",
    ) + sbatch_modules_env_from_specific_config(script_config, config["envs"], config["modulefiles"])

    cmds = [
        f"python {os.path.join(config['pipeline_dir'], 'pipeline.py')} -c {configfn} -r -a",
    ]

    sbatch_str += string_commands_together(cmds, failure_message="Pipeline did not resume")

    with open(sbatch_name, "w") as f:
        f.write(sbatch_str)

    return sbatch_name




if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Write a sbatch script to resubmit the pipeline automatically if a job fails",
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

    sbatch_name = write_auto_resubmit_sbatch(config, args.configfn)
    sys.exit(0)
