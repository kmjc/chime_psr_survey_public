import argparse
from utils import (
    sbatch_preamble_most_from_config, 
    sbatch_modules_env, 
    string_commands_together,
)
import yaml
import sys, os

def write_submit_fft_sbatch(config, configfn):
    sbatch_name = "submit_farm.batch"
    sbatch_str = sbatch_preamble_most_from_config(
        "00:30:00",
        "400M",
        "slurm-setup-farm",
        config,
        mailcode="fft_setup",
    ) + sbatch_modules_env(modules=["scipy-stack"], env=config["envs"]["yaml"])

    njobs = config["fft"]["njobs"]
    cmds = [
        f"python {os.path.join(config['pipeline_dir'], 'setup_fft_farm.py')} -c {configfn}",
        "cd fft_farm",
        "module load meta-farm",
        f"submit.run {njobs}",
    ]

    sbatch_str += string_commands_together(cmds, add_echodate=False)

    with open(sbatch_name, "w") as f:
        f.write(sbatch_str)

    return sbatch_name




if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Write a sbatch script to setup the fft farm",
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

    sbatch_name = write_submit_fft_sbatch(config, args.configfn)
    sys.exit(0)
