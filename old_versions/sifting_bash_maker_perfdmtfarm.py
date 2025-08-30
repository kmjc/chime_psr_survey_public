import glob
import os, sys
from utils import (
    echo_date_cmd,
    sbatch_preamble_most_from_config,
    sbatch_modules_env_from_specific_config,
    dict_to_argparse_format,
    sbatch_pythonpath,
    or_exit_with_message,
)
import yaml
import argparse

# still looking at 36G per cDM for ffa dat files. Will need to do in chunks somehow
# . . . or just don't transfer them? see how slow
# ffa_dirs = [f"fdmt_{cdm:.{dmprec}f}/ffa" for cdm in cdms]
# check_ffa_cmds = [f"python {os.path.join(config["pipeline_dir"], "check_ffa.py")} {ffa_dir}/ffa_dats.yaml {ffa_dir}" for ffa_dir in ffa_dirs]


def write_sifting_sbatch(config):
    dmprec = config["dedisp_plan"]["dmprec"]
    cdms = config["coherent_dms"]
    cdm_fdmt_dirs = [os.path.abspath(f"fdmt_{cdm:.{dmprec}f}") for cdm in cdms]
    fft_farm_results_dir_glob = "SURVEYv0_*/results"

    results_dirs = []
    for cdm_fdmt_dir in cdm_fdmt_dirs:
        results_dirs.extend(
            glob.glob(os.path.join(cdm_fdmt_dir, fft_farm_results_dir_glob))
        )
    if not results_dirs:
        print(f"No fdmt_<cdm>/{fft_farm_results_dir_glob} directories found")
        return 1

    # slurm preamble
    script_config = config["sift_fft"]
    sbatch_name = f"sifting.batch"
    sbatch_str = sbatch_preamble_most_from_config(
        script_config["time"],
        script_config["memory"],
        f"slurm-accelsift",
        config,
    ) + sbatch_modules_env_from_specific_config(script_config) + sbatch_pythonpath(config)

    # make allyamls file
    sbatch_str += '\n\ndate\necho "# make allyamls file"'
    sbatch_str += '\ngrep -h -e ".inf" fdmt_*/S*.fdmt.yaml > allinfs.yaml ' + or_exit_with_message("allinfs.yaml not made; exiting")
    sbatch_str += '\ndate\n'

    sbatch_str += "\ncd $SLURM_TMPDIR\n"

    for accelsearch in config["fft"]["accelsearch"]:
        zmax = accelsearch["zmax"]
        sbatch_str += f"\necho '------'"
        sbatch_str += f"\n\necho 'Working on zmax = {zmax}'\n\n# Untaring\n"

        for results_dir in results_dirs:
            tarfname = os.path.join(results_dir, f"ACCEL_{zmax}.tar")
            tar_cmd = f"tar -xf {tarfname}"
            tar_fail_msg = f"Failed to unpack {tarfname} (can also happen if the results dir exists but not the tar file)"
            # this must have syntax
            # cmd || { echo message; exit 1; }
            sbatch_str += f"date\necho '{tar_cmd}'\n{tar_cmd} {or_exit_with_message(tar_fail_msg)}\n"

        sbatch_str += "echo 'Untaring complete'\n"

    outcandsfile = os.path.join(os.getcwd(), f"cands_ACCEL")
    allinfsfile = os.path.join(os.getcwd(), "allinfs.yaml")
    sbatch_str += "\n\necho 'Starting sift'\n"
    sifting_cmd = f"python {os.path.join(config['pipeline_dir'], 'sift_dir.py')} --infyaml {allinfsfile} --outfile {outcandsfile} --pointing_dir {os.getcwd()}"
    sbatch_str += echo_date_cmd(sifting_cmd)
    sbatch_str += f"\necho 'Sifting done'\n"

    with open(sbatch_name, "w") as f:
        f.write(sbatch_str)

    return 0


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

    sys.exit(write_sifting_sbatch(config))
