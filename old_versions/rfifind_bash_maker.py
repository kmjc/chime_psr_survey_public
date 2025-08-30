import os
import argparse
import yaml

from utils import (
    sbatch_preamble_most_from_config,
    sbatch_modules_env_from_specific_config,
)

# make an rfifind.bash script

def make_rfifind_bash_string(config):
    specific_config = config['rfifind']

    sbatch_str = sbatch_preamble_most_from_config(
        specific_config["time"],
        specific_config["memory"],
        "slurm-rfifind",
        config,
    ) + sbatch_modules_env_from_specific_config(specific_config)

    # add any other options
    other_opts = []
    if specific_config.get("blocks", ""):
        other_opts.append(f"-blocks {specific_config['blocks']}")
    if specific_config.get("zerodm", False):
        other_opts.append("-zerodm")

    other_opts_nocompute = []
    if specific_config.get("intfrac", ""):
        other_opts_nocompute.append(f"-intfrac {specific_config['intfrac']}")
    if specific_config.get("chanfrac", ""):
        other_opts_nocompute.append(f"-chanfrac {specific_config['chanfrac']}")

    rfifind_cmd = f"rfifind {' '.join(other_opts)} -ignorechan ${{zaplist}} -o ${{FN}} ${{FIL}}"

    rfifind_cmd_nocompute = f"rfifind -nocompute {' '.join(other_opts_nocompute)} -ignorechan ${{zaplist}} -mask ${{FN}}_rfifind.mask -o ${{FN}} ${{FIL}}"

    sbatch_str += f'''
for FIL in "$@"
do
    zaplist=`get_bad_channel_list.py --fmt presto --type filterbank ${{FIL}}`
    FN=${{FIL%.fil}}
    echo `date`
    echo "{rfifind_cmd}"
    {rfifind_cmd}
    mkdir -p rfifind_bkp
    cp ${{FN}}_rfifind.* rfifind_bkp
    echo "{rfifind_cmd_nocompute}"
    {rfifind_cmd_nocompute}
    echo `date`
done

python {os.path.join(config["pipeline_dir"], "check_rfifind_bad_int_frac.py")} --slurmoutfile "${{SLURM_JOB_NAME}}-${{SLURM_JOB_ID}}.out"
'''

    return sbatch_str


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Write a rfifind.bash based on options set in config"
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

    with open("rfifind.batch", "w") as fout:
        fout.write(make_rfifind_bash_string(config))
