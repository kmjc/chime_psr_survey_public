import yaml
import ast
import os, sys
import shutil
import glob
import argparse
import subprocess
from utils import (
    sbatch_modules_env_from_specific_config,
    echo_date_cmd,
    dict_to_cmd_line_format,
    sbatch_pythonpath,
    sbatch_email_from_config,
)
from ffa_setup import(
    wmin,
    select_dms,
    get_ffa_dat_names_from_fdmtyaml,
    save_dict_ffa_dats,
    get_ffa_dats_for_fdmtfile,
)


# if want to save on space could:
#  - rm the datfile after fft-ing it
#  - rm the fft and inf after the accelsearch
def make_fft_search_task(datfile, config, resultsdir, joinwith=" && "):
    """make single-line command to fft, zapbirds, deredden, and accelsearch one dat file"""
    basedat = datfile[:-4]
    birdsfile = config['fft']['birdsfile']
    fft_cmd = [
        f"realfft {datfile}",
        f"simple_zapbirds.py {birdsfile} {basedat}.fft",
        f"rednoise {basedat}.fft",
        f"mv {basedat}_red.fft {basedat}.fft",
 #       f"rm {basedat}_red.inf",  # appears to not generate this anymore
    ]
    for accelsearch in config['fft']['accelsearch']:
        accelcmd = f"accelsearch {dict_to_cmd_line_format(accelsearch)} {basedat}.fft"
        fft_cmd.append(accelcmd)

    # mv each dat's ACCEL_* over to resultsdir and THEN as last task tar them up
    # otherwise run into different jobs trying to add to the same tar
    fft_cmd.append(f"mv {basedat}_ACCEL_* {resultsdir}")

    return joinwith.join(fft_cmd) + "\n"


def make_one_tar_line(resultsdir, zmax, thing):
    """for one 'thing' and one zmax make a command to copy over the results, tar them up, move the tar and delete the originals
    thing being one of "cands" "txtcands" ""
    """
    if thing == "txtcand":
        end = ".txtcand"
        tarend = "_txtcands"
    elif thing == "cand":
        end = ".cand"
        tarend = "_cands"
    elif thing == "":
        end = ""
        tarend = ""
    else:
        raise AttributeError(f"{thing} not recognized, must be one of 'txtcand', 'cand', ''")
    cmd = [
        "echo `date` 'Copying'",
        f"cp {resultsdir}/*_ACCEL_{zmax}{end} .",
        f"echo `date` 'Taring *_ACCEL_{zmax}{end}'",
        f"tar -cvf {resultsdir}/ACCEL_{zmax}{tarend}.tar *_ACCEL_{zmax}{end}",
        f"echo `date` 'Removing {resultsdir}/*_ACCEL_{zmax}{end}'",
        f"rm {resultsdir}/*_ACCEL_{zmax}{end}",
        "echo `date` 'Done'",
    ]

    return " && ".join(cmd) + "\n"



def make_ffa_cp_dat_task(abs_path_fdmt, config, configfn):
    """
    Makes ffa directory if doesn't exist
    If haven't precomputed which dat files to select, do so for this .fdmt.yaml and add to ffa/dda_dats.yaml
    Grabs the list of dat files ffa would select from this .fdmt file
    Returns a single-line command to copy those dats (and corresponding infs) over to ffa/
    """
    ffa_dir = os.path.join(os.path.dirname(abs_path_fdmt), "ffa")
    if not os.path.exists(ffa_dir):
        os.mkdir(ffa_dir)
    outyaml = os.path.join(ffa_dir, "ffa_dats.yaml")

    # load riptide_config
    riptide_configfn = config["ffa"]["riptide_config"]
    # deal with relative filename
    if riptide_configfn[0] != "/":
        riptide_configfn = os.path.join(os.path.dirname(configfn), riptide_configfn)
    with open(riptide_configfn, "r") as f:
        riptide_config = yaml.safe_load(f)

    # load dats to copy, it generates them and adds them to the yaml if they don't exist
    ffa_dats = get_ffa_dats_for_fdmtfile(abs_path_fdmt, riptide_config, config, outyaml)

    # make string
    ffa_cp_str = "cp"
    for ffa_dat in ffa_dats:
        ffa_cp_str += f" {ffa_dat} {ffa_dat[:-4]}.inf"
    ffa_cp_str += f" {ffa_dir}\n"

    return ffa_cp_str

def setup_fft_farm_fdmtfile(fdmtfile, config, configfn, overwrite=False, setup_ffa=False):
    # set up a farm
    # need to use full path because will be mv-ing from SLURM_TMPDIR
    fdmtfileabs = os.path.abspath(fdmtfile)
    if fdmtfile == fdmtfileabs:
        # this is here so that the rm line in job_script.sh doesn't accidentally delete the original .fdmt
        print("WARNING: this script is designed to be run in the directory containing the fdmt file. Weird things may occur.")
        fdmtfile = os.path.basename(fdmtfileabs)

    farmdir = fdmtfileabs[:-5]

    # check if farm already exists and whether to delete it
    if os.path.exists(farmdir):
        if overwrite:
            shutil.rmtree(farmdir)
        else:
            print(f"{farmdir} already exists, exiting")
            sys.exit(1)

    subprocess.check_output(f"module load meta-farm; farm_init.run  {fdmtfile[:-5]}", shell=True)


    resultsdir = os.path.join(farmdir, "results")
    if not os.path.exists(resultsdir):
        os.makedirs(resultsdir)


    # Write table.dat
    with open(f"{fdmtfile}.yaml", "r") as f:
        fdmtyaml = yaml.safe_load(f)

    datnames = [f"{infname[:-4]}.dat" for infname in fdmtyaml['inf_names']]

    with open(os.path.join(farmdir, "table.dat"), "w") as f:
        if setup_ffa:
            f.write(
                make_ffa_cp_dat_task(fdmtfileabs, config, configfn)
            )
        for datname in datnames:
            f.write(
                make_fft_search_task(datname, config, resultsdir)
            )


    # Write final.sh to tar up the results
    base_glob = datname.split("DM")[0]
    resdir = os.path.join(farmdir, "results")
    tar_script_str = f"""#!/bin/bash
#SBATCH --account={config["slurm"]["account"]}
#SBATCH --time={config["fft"]['tar']["time"]}
#SBATCH --mem={config["fft"]['tar']["memory"]}
"""
    tar_script_str += sbatch_email_from_config(config, "farm_final.sh")

    tar_script_str +="""

cd $SLURM_TMPDIR

"""
    for accelsearch in config['fft']['accelsearch']:
        zmax = accelsearch["zmax"]
        for thing in ["", "cand", "txtcand"]:
            tar_script_str += make_one_tar_line(resultsdir, zmax, thing)

    # cleanup fdmt file
    tar_script_str += f"rm {fdmtfileabs}\n"  # {fdmtfileabs}.yaml

    with open(os.path.join(farmdir, "final.sh"), "w") as f:
        f.write(tar_script_str)

    # write resubmit_script.sh; even if everything goes right, need it to run final.sh
    # wiki says
    # "The only customization you need to do to this file is to put the correct account name as the "#SBATCH -A" argument."
    # so leaving -t and --mem as they are
    resubmit_str = f"""#!/bin/bash
#SBATCH -t 0-00:30
#SBATCH --mem=4G
#  You have to replace Your_account_name below with the name of your account:
#SBATCH --account={config["slurm"]["account"]}

# Don't change anything below this line

autojob.run
"""
    with open(os.path.join(farmdir, "resubmit_script.sh"), "w") as f:
        f.write(resubmit_str)

    # Write job_script.sh
    job_script_str = f"""#!/bin/bash
#SBATCH --account={config["slurm"]["account"]}
#SBATCH --time={config["fft"]["time"]}
#SBATCH --mem={config["fft"]["memory"]}
"""
    if config["fft"].get("tmpmemory", ""):
        job_script_str += f"#SBATCH --tmp={config['fft']['tmpmemory']}\n"

    job_script_str += sbatch_modules_env_from_specific_config(config["dedisp_unpack"])
    job_script_str += sbatch_pythonpath(config)

    # set up trap to catch failures
    job_script_str += """
failures=0
trap 'failures=$((failures+1))' ERR
"""

    # copy stuff over
    job_script_str += f"""
cd $SLURM_TMPDIR
echo `date`
echo "Copying files over to SLURM_TMPDIR"
cp {fdmtfileabs}.yaml .
cp {fdmtfileabs} .
echo `date`
"""

    cmd_unpack = f'python {os.path.join(config["bits_and_pieces_dir"], "bin_to_datinf.py")} -v {fdmtfile}'
    job_script_str += f"\necho 'Unpacking .dat and .inf files from {fdmtfile}'"
    job_script_str += echo_date_cmd(cmd_unpack, srun=False)
    job_script_str += f"\nrm {fdmtfile}.yaml {fdmtfile}\n"

    job_script_str += "\necho 'Unpacking complete'\ndeactivate\n"

    job_script_str += sbatch_modules_env_from_specific_config(config["fft"])

    job_script_str += f"""

# test whether unpacking was successfull
if ((failures == 0)); then
    echo " "
    echo "#######################################################"
    echo "Preprocessing successfully completed, moving on to jobs"
    echo "#######################################################"
    echo " "
    cd {farmdir}
    task.run
else
    echo "Something went wrong during the unpacking stage"
    exit 1
fi
"""

    with open(os.path.join(farmdir, "job_script.sh"), "w") as f:
        f.write(job_script_str)


    # write single_case.sh
    # modified from original, located via which farm_init.run then looking in the example dir rather than the bin
    # /cvmfs/soft.computecanada.ca/easybuild/software/2020/Core/meta-farm/1.0.2/example/single_case.sh
    # task.run needs to run from farmdir and single_case.sh needs to be in the farmdir
    # so added cds to and from $SLURM_TMPDIR
    single_case_str = f"""#!/bin/bash
# The actual (serial) computation, for a single case No. $2 in the table $1.

TABLE1=$1
i1=$2

# Total number of cases:
## If the env. variable N_cases is defined, using it, otherwise computing the number of lines in the table:
if test -z $N_cases
  then
  N_cases=`cat "$TABLE1" | wc -l`
  fi

# Exiting if $i1 goes beyond $N_cases (can happen in bundled farms):
if test $i1 -lt 1 -o $i1 -gt $N_cases
  then
  exit
  fi

# Extracing the $i1-th line from file $TABLE1:
LINE=`sed -n ${{i1}}p $TABLE1`
# Case id (from the original cases table):
ID=`echo "$LINE" | cut -d" " -f1`
# The rest of the line:
COMM=`echo "$LINE" | cut -d" " -f2-`

METAJOB_ID=${{SLURM_ARRAY_JOB_ID}}_${{SLURM_ARRAY_TASK_ID}}

# ++++++++++++++++++++++  This part can be customized:  ++++++++++++++++++++++++
#  Here:
#  $ID contains the case id from the original table (can be used to provide a unique seed to the code etc)
#  $COMM is the line corresponding to the case $ID in the original table, without the ID field
#  $METAJOB_ID is the jobid for the current meta-job (convenient for creating per-job files)

#mkdir -p RUN$ID
cd ${{SLURM_TMPDIR}}

echo "Case $ID:"

# Executing the command (a line from table.dat)
# It's allowed to use more than one shell command (separated by semi-columns) on a single line
eval "$COMM"

# Exit status of the code:
STATUS=$?

cd {farmdir}

# +++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++++

# Saving all current metajob statuses to a single file with a unique name:
echo $ID $STATUS >> "STATUSES/status.$METAJOB_ID"
"""
    with open(os.path.join(farmdir, "single_case.sh"), "w") as f:
        f.write(single_case_str)

    return 0

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Set up a fft META farm for a .fdmt file. Run in dirctory containing the fdmt file",
    )

    parser.add_argument("filename", type=str, help=".fdmt filename / .log filename in --from_log mode")

    parser.add_argument(
        "-config",
        "--configfn",
        type=str,
        default=os.path.join(os.path.dirname(__file__), "psr_survey_config.yaml"),
        help="yaml file containing the survey parameters",
    )

    parser.add_argument(
        "-o",
        "--overwrite",
        action='store_true',
        help="If directory for the farm already exists, overwrite it without prompting"
    )

    parser.add_argument(
        "--ffa",
        action='store_true',
        help="Also set up for ffa, make the first task copying over select .dat and .inf files after unpacking"
    )

    # hackey, but easiest way to link fdmt & farm-setup together at the moment
    parser.add_argument(
        "-l",
        "--from_log",
        action='store_true',
        help="set up farms for all fdmt filenames acquired from a chunk_fdmt_fb2bin.py log file (INFO level or above)"
    )

    args = parser.parse_args()

    # get config
    if not os.path.exists(args.configfn):
        raise AttributeError(f"Configuration file {args.configfn} does not exist")
    with open(args.configfn) as f:
        config = yaml.safe_load(f)

    # setup farms for all .fdmt files listed in a chunk_fdmt_fb2bin log file
    # NB the key things it grabs come from logging.info statements
    if args.from_log:
        with open(args.filename, "r") as f:
            loglines = f.readlines()

        for i in range(len(loglines)):
            if "Ran script in" in loglines[i]:
                scriptrandir = loglines[i].strip().split(" ")[-1]
            if "Output will be written in directory" in loglines[i]:
                fdmtdir = loglines[i].strip().split(" ")[-1]
            if "Outfiles:" in loglines[i]:
                break
            if i == len(loglines) - 1:
                raise AttributeError(f"Outfiles line not found in {logfile}")

        fdmt_files = ast.literal_eval(loglines[i+1])
        orig_dir = os.getcwd()

        # you can direct chunk_fdmt_fb2bin to write a log anywhere you like, this needs to be resistent to that
        os.chdir(os.path.join(scriptrandir, fdmtdir))
        for fdmtfilename in fdmt_files:
            setup_fft_farm_fdmtfile(fdmtfilename, config, args.configfn, overwrite=args.overwrite, setup_ffa=args.ffa)
        os.chdir(orig_dir)

    else:
        setup_fft_farm_fdmtfile(args.filename, config, args.configfn, overwrite=args.overwrite, setup_ffa=args.ffa)
