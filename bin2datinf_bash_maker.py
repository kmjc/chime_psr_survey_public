import os
import argparse
import yaml

from utils import (
    sbatch_preamble_most_from_config,
    sbatch_modules_env_from_specific_config,
    sbatch_pythonpath,
)

# make an bin2datinf.bash script


def make_bin2datinf_bash_string(config):
    specific_config = config["bin2datinf"]

    sbatch_str = (
        sbatch_preamble_most_from_config(
            specific_config["time"],
            specific_config["memory"],
            "slurm-bin2datinf",
            config,
            tmpmem="40G",
        )
        + sbatch_modules_env_from_specific_config(specific_config, config["envs"], config["modulefiles"])
        + sbatch_pythonpath(config)
    )

    sbatch_str += f"""
# so can run it from the fdmtdir or the dir above and pass in the fdmtdir name as an argument
cd ${{1:-"."}}

fdmtdir=`pwd`
cd $SLURM_TMPDIR

for absfdmtfname in ${{fdmtdir}}/*.fdmt;
do
    # remove any leftovers
    echo "Removing any previous products"
    rm *.fdmt *.yaml *.inf *.dat || true
    fdmtfname=`basename ${{absfdmtfname}}`
    fdmtbasename=${{fdmtfname%.fdmt}}
    echo `date`
    # NB will run into trouble if the .fdmt file is a link
    echo "Copying ${{fdmtfname}}" &&
    cp ${{absfdmtfname}} . &&
    cp ${{absfdmtfname}}.yaml . &&
    echo `date` &&
    echo "Unpacking ${{fdmtfname}}" &&
    python {os.path.join(config["bits_and_pieces_dir"], "bin_to_datinf.py")} -v ${{fdmtfname}}  || {{ echo "Something went wrong unpacking ${{fdmtfname}}"; exit 1; }}

    echo `date` &&
    echo "Dar-ing results" &&
    mkdir -p ${{fdmtdir}}/${{fdmtbasename}} &&
    dar -c ${{fdmtdir}}/${{fdmtbasename}}/${{fdmtbasename}}_datinf -I "*.dat" -I "*.inf" -w &&
    echo `date` &&
    echo "Dar successful removing fdmt file" &&
    rm ${{absfdmtfname}} &&
    echo `date` &&
    echo "Done" || {{ echo "Something went wrong with dar-ing the .dat and .inf files from ${{fdmtfname}}"; exit 1; }}
done
"""
    return sbatch_str


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Write a bin2datinf.batch based on options set in config"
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

    with open("bin2datinf.batch", "w") as fout:
        fout.write(make_bin2datinf_bash_string(config))
