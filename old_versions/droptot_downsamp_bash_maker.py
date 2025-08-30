import yaml
import os
import argparse
import glob
from utils import (
    get_coherent_DM_from_fil_name,
    sbatch_preamble_most_from_config,
    sbatch_modules_env_from_specific_config,
    echo_date_cmd,
    sbatch_pythonpath,
)

def get_downsamp_factors(cdm, config):
    ds = []
    for scr in config["dedisp_plan"][cdm]:
        for plan in scr["plans"]:
            ds.append(plan[1])
    ds = set(ds)
    return list(ds - set([1]))

def write_preprocess_sbatch(filname_glob, config):
    sbatch_name = f"droptot_downsample.batch"
    dmprec = config["dedisp_plan"]["dmprec"]

    # if not specified, set gulp to be the same as what rfifind is using
    gulp = config["droptot_downsamp"].get("gulp", 0)
    if not gulp:
        print("Setting gulp to match rfifind")
        gulp = config["rfifind"]["blocks"]*2400

    sbatch_str = sbatch_preamble_most_from_config(
        config["droptot_downsamp"]["time"],
        config["droptot_downsamp"]["memory"],
        f"slurm-droptot-downsamp",
        config,
    ) + sbatch_modules_env_from_specific_config(
        config["droptot_downsamp"],
    ) + sbatch_pythonpath(config)

    filnames = glob.glob(filname_glob)
    if not filnames:
        raise AttributeError(f"No files matching {filname_glob} were found")

    for filname in filnames:
        cdm = get_coherent_DM_from_fil_name(filname, config)

        # pass in filname first or it gets bundles up into --downsamp
        cmd = f'python {os.path.join(config["bits_and_pieces_dir"], "fix_dropped_packets_nopresto.py")} {filname} --gulp {gulp} --stats'
        downsamps = get_downsamp_factors(cdm, config)
        if downsamps:
            cmd += ' --downsamp'
            for ds in downsamps:
                cmd += f" {ds}"

        sbatch_str += "\n###"
        sbatch_str += echo_date_cmd(cmd)
        sbatch_str += "###\n"

    with open(sbatch_name, "w") as f:
        f.write(sbatch_str)

    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Write a sbatch script to correct for dropped packets and downsample for a .fil file based on options set in config. Run in dirctory containing the filterbank",
    )

    parser.add_argument(
        "--filename_glob",
        type=str,
        help="glob expression to find filterbank files (wrap in '')",
        default="*_pow.fil",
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

    write_preprocess_sbatch(args.filename_glob, config)
