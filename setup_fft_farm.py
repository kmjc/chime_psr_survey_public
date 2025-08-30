import yaml
import ast
import os, sys
import shutil
import glob
import argparse
import subprocess
from utils import (
    sbatch_modules_env_from_specific_config,
    dict_to_cmd_line_format,
    sbatch_email_from_config,
    string_commands_together,
    DedispersionMethod,
)
import logging



# if want to save on space could:
#  - rm the datfile after fft-ing it
#  - rm the fft and inf after the accelsearch
def make_fft_search_task(datfile, darname, config, resultsdir, joinwith=" && "):
    """make single-line command to undar, fft, zapbirds, deredden, and accelsearch one dat file"""
    basedat = datfile[:-4]
    birdsfile = config["fft"]["birdsfile"]
    dedisp_method = DedispersionMethod.from_config(config)
    if (dedisp_method.fdmt or dedisp_method.pyfdmt):
        dar_cmd = f"dar -R ./ -O -w -x {darname} -v -g {datfile} -g {basedat}.inf"
    else:  # in this case have artifically set darname to the dir the fdmt.yaml is in
        _datfile = os.path.join(darname, datfile)
        _inffile = os.path.join(darname, f"{basedat}.inf")
        dar_cmd = f"cp {_datfile} . {joinwith} cp {_inffile} ."
    fft_cmd = [
        dar_cmd,
        f"realfft {datfile}",
        f"simple_zapbirds.py {birdsfile} {basedat}.fft",
        f"rednoise {basedat}.fft",
        f"mv {basedat[:basedat.rfind('_DM')]}_red.fft {basedat}.fft",
        f"mv {basedat[:basedat.rfind('_DM')]}_red.inf {basedat}.inf",
        # as of chimepsr-software/v2/pkgs/presto/2024-06-22 the inf is generated and the rednoise name cuts off the DM bit of the filename
        # SURVEYv0_point53_59706_pow_fdp_DM60.715.fft -> SURVEYv0_point53_59706_pow_fdp_red.fft
        #f"mv {basedat}_red.fft {basedat}.fft",
        #       f"rm {basedat}_red.inf",  # appears to not generate this anymore
    ]
    zmaxes = []
    for accelsearch in config["fft"]["accelsearch"]:
        accelcmd = f"accelsearch {dict_to_cmd_line_format(accelsearch)} {basedat}.fft"
        fft_cmd.append(accelcmd)
        zmaxes.append(accelsearch["zmax"])

    # mv each dat's ACCEL_* over to resultsdir and THEN as last task tar them up
    # otherwise run into different jobs trying to add to the same tar
    #files_to_mv = " ".join([f"{basedat}_ACCEL_{zmax}" for zmax in zmaxes])
    #fft_cmd.append(f"mv {files_to_mv} {resultsdir}")
    # instead of mv try appending to one file
    for zmax in zmaxes:
        append_to = os.path.join(resultsdir, '$METAJOB_ID', f"ACCEL_{zmax}_$METAJOB_ID")
        fft_cmd.extend([
            f"echo '### {basedat}_ACCEL_{zmax}' >> {append_to}",
            f"touch {basedat}_ACCEL_{zmax}",
            f"cat {basedat}_ACCEL_{zmax} >> {append_to}",
            f"echo '### END' >> {append_to}",
        ])
    # add single_pulse_search if desired
    if config["fft"].get("run_single_pulse_search",  False):
        append_singlepulse_to = os.path.join(resultsdir, '$METAJOB_ID', f"singlepulse_$METAJOB_ID")
        single_pulse_search_opts = dict_to_cmd_line_format(config["fft"].get("single_pulse_search_opts", {}))
        single_pulse_search_cmds = [
            f"python {os.path.join(config['bits_and_pieces_dir'], 'presto_without_presto/bin/single_pulse_search.py')} -p {single_pulse_search_opts} {datfile}",
            f"cat {basedat}.singlepulse >> {append_singlepulse_to}",
        ]
        fft_cmd.extend(single_pulse_search_cmds)
    # cleanup
    fft_cmd.append(f"rm {basedat}*")

    return joinwith.join(fft_cmd) + "\n"


def make_tasks_for_fdmt_yaml(fdmtyamlname, config, resultsdir):
    logging.info(f"Making tasks for {fdmtyamlname}")
    absfdmtyaml = os.path.abspath(fdmtyamlname)
    # get darname
    yamldir = os.path.dirname(absfdmtyaml)
    yamlname = os.path.basename(absfdmtyaml)
    basename = yamlname[: yamlname.rfind(".fdmt.yaml")]
    darname = os.path.join(yamldir, basename, f"{basename}_datinf")
    dedisp_method = DedispersionMethod.from_config(config)
    if (not glob.glob(f"{darname}*")) and (dedisp_method.fdmt or dedisp_method.pyfdmt):
        raise AttributeError(f"{darname} does not exist")
    if dedisp_method.prepsubband or dedisp_method.pulsarx:
        darname = yamldir

    with open(absfdmtyaml, "r") as f:
        fdmtyaml = yaml.safe_load(f)

    datnames = [f"{infname[:-4]}.dat" for infname in fdmtyaml["inf_names"]]
    fft_tasks = [
        make_fft_search_task(datname, darname, config, resultsdir, joinwith=" && ")
        for datname in datnames
    ]
    return "".join(fft_tasks)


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
        raise AttributeError(
            f"{thing} not recognized, must be one of 'txtcand', 'cand', ''"
        )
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


# daoing all results at once. Thus not copying over to SLURM_TMPDIR first. Let's see whether it's abominably slow
def make_one_dar_line(resultsdir, zmax, thing):
    """for one 'thing' and one zmax make a command to dar them up and delete the originals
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
        raise AttributeError(
            f"{thing} not recognized, must be one of 'txtcand', 'cand', ''"
        )
    cmd = [
        f"echo `date` 'Daring *_ACCEL_{zmax}{end}'",
        f"dar -c {resultsdir}/ACCEL_{zmax}{tarend} -I '*_ACCEL_{zmax}{end}'"
        f"echo `date` 'Removing {resultsdir}/*_ACCEL_{zmax}{end}'",
        f"rm {resultsdir}/*_ACCEL_{zmax}{end}",
        "echo `date` 'Done'",
    ]

    return " && ".join(cmd) + "\n"


def setup_fft_farm(farmname, config, configfn, overwrite=False):
    absconfigfn = os.path.abspath(configfn)
    # check if already exists and make farm
    if os.path.exists(farmname):
        if args.overwrite:
            logging.info(f"Overwriting {farmname}")
            shutil.rmtree(farmname)
        else:
            logging.info(f"{farmname} already exists and not called with -o; exiting")
            sys.exit(1)
    subprocess.check_output(
        f"module load meta-farm; farm_init.run {farmname}", shell=True
    )
    farmdir = os.path.abspath(farmname)

    resultsdir = os.path.join(farmdir, "results")
    if not os.path.exists(resultsdir):
        os.makedirs(resultsdir)

    ## Make table.dat
    # get names of all .fdmt.yaml files to be processed
    dmprec = config["dedisp_plan"]["dmprec"]
    fdmt_dirs = [f"fdmt_{cdm:.{dmprec}f}" for cdm in config["coherent_dms"]]

    fdmt_dirs_have = glob.glob("fdmt_*")
    if not set(fdmt_dirs).issubset(set(fdmt_dirs_have)):
        raise AttributeError(
            f"Did not find all fdmt directories. Missing {set(fdmt_dirs).difference(set(fdmt_dirs_have))}"
        )

    fdmtyamls = []
    logging.info("Making tasks based on yamls:")
    for fdmt_dir in fdmt_dirs:
        tmp_yamls = glob.glob(os.path.join(fdmt_dir, "*.fdmt.yaml"))
        if not tmp_yamls:
            raise AttributeError(f"Did not find any *.fdmt.yaml files in {fdmt_dir}")
        tmp_yamls.sort()
        logging.info(f"{fdmt_dir}:")
        for tt in tmp_yamls:
            logging.info(f"\t{tt}")
        fdmtyamls.extend(tmp_yamls)

    with open(os.path.join(farmdir, "table.dat"), "w") as f:
        for fdmtyamlname in fdmtyamls:
            f.write(make_tasks_for_fdmt_yaml(fdmtyamlname, config, resultsdir))

    # Write job_script.sh
    logging.info("Masking job_script.sh")
    job_script_str = f"""#!/bin/bash
#SBATCH --account={config["slurm"]["account"]}
#SBATCH --time={config["fft"]["time"]}
#SBATCH --mem={config["fft"]["memory"]}
"""
    if config["fft"].get("tmpmemory", ""):
        job_script_str += f"#SBATCH --tmp={config['fft']['tmpmemory']}\n"

    job_script_str += "module load meta-farm\n"  # needed as of May 2025 for some reason
    job_script_str += sbatch_modules_env_from_specific_config(config["fft"], config["envs"], config["modulefiles"])

    job_script_str += f"""
METAJOB_ID=${{SLURM_ARRAY_JOB_ID}}_${{SLURM_ARRAY_TASK_ID}}
mkdir -p {os.path.join(resultsdir, '$METAJOB_ID')}

task.run
"""

    with open(os.path.join(farmdir, "job_script.sh"), "w") as f:
        f.write(job_script_str)

    # write single_case.sh
    # modified from original, located via which farm_init.run then looking in the example dir rather than the bin
    # /cvmfs/soft.computecanada.ca/easybuild/software/2020/Core/meta-farm/1.0.2/example/single_case.sh
    # task.run needs to run from farmdir and single_case.sh needs to be in the farmdir
    # so added cds to and from $SLURM_TMPDIR
    logging.info("Making single_case.sh")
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


    # Write final.sh to tar up the results
    # this will: make sifting.batch
    # set off sifting.batch
    # run ffa_setup.py
    # set off ffa_dat_unpack.batch
    # run ffa_setup.py
    # set off ffa.batch as dependent on ffa_dat_unpack.batch
    logging.info("Making final.sh")
    final_script_str = f"""#!/bin/bash
#SBATCH --account={config["slurm"]["account"]}
#SBATCH --time={config["fft"]["finish"]["time"]}
#SBATCH --mem={config["fft"]["finish"]["memory"]}
"""
    final_script_str += sbatch_modules_env_from_specific_config(config["fft"]["finish"], config["envs"], config["modulefiles"])

    final_script_str += "\n# cd out of farm to pointing directory\ncd ..\n"
    pipeline_dir = config["pipeline_dir"]
    sifting_cmds = [
        f"python {os.path.join(pipeline_dir, 'sifting_bash_maker.py')} --configfn {absconfigfn}",
        "sifting_jid=$(sbatch sifting.batch)",  # don't echo!
        "echo ${sifting_jid}",
    ]


    final_script_str += "\n# Setup sifting and set running\n"
    final_script_str += string_commands_together(sifting_cmds, failure_message="Failed on sifting setup/submission", dontecho=[1,2])
    final_script_str += "\n# add job id to jobs.yaml\n"
    final_script_str += 'echo "sifting: ${sifting_jid##* }" >> jobs.yaml\n'
    final_script_str += "\n# add job id to submitted_jobs.yaml\n"
    final_script_str += 'echo -e "${sifting_jid##* }:\\n  cmd: sbatch sifting.batch\\n  script: sifting.batch\\n  stage: sifting\\n" >>submitted_jobs.yaml\n'

    dedisp_method = DedispersionMethod.from_config(config)
    ffa_cmds = [
        f"python {os.path.join(pipeline_dir, 'ffa_setup.py')} --configfn {absconfigfn} fdmt_*/*.fdmt.yaml",
    ]
    if (dedisp_method.fdmt or dedisp_method.pyfdmt):
        ffa_cmds.extend([
            "unpack_jid=$(sbatch ffa_dat_unpack.batch)",  # don't echo!
            "echo ${unpack_jid}",
            "cd ffa",
            f"python {os.path.join(pipeline_dir, 'ffa_bash_maker.py')} --configfn {absconfigfn}",
            "ffa_jid=$(sbatch --dependency=afterok:${unpack_jid##* } ffa.batch)",  # don't echo!
            "echo ${ffa_jid}",
        ])
        dontecho=[1,2,5,6]
    elif dedisp_method.pulsarx:
        ffa_cmds.extend([
            "cd ffa",
            f"python {os.path.join(pipeline_dir, 'ffa_bash_maker.py')} --configfn {absconfigfn}",
            "ffa_jid=$(sbatch ffa.batch)",  # don't echo!
            "echo ${ffa_jid}",
        ])
        dontecho=[3,4]


    final_script_str += "\n# ffa setup and set runninng\n"
    final_script_str += string_commands_together(ffa_cmds, failure_message="Failed on ffa setup/submission", dontecho=dontecho)

    final_script_str += "\n# add job ids to jobs.yaml\n"
    if (dedisp_method.fdmt or dedisp_method.pyfdmt):
        final_script_str += 'echo "ffa_unpack: ${unpack_jid##* }" >> ../jobs.yaml\n'
    final_script_str += 'echo "ffa: ${ffa_jid##* }" >> ../jobs.yaml\n'

    final_script_str += "\n# add job ids to submitted_jobs.yaml\n"
    if (dedisp_method.fdmt or dedisp_method.pyfdmt):
        final_script_str += 'echo -e "${unpack_jid##* }:\\n  cmd: sbatch ffa_dat_unpack.batch\\n  script: ffa_dat_unpack.batch\\n  stage: ffa_unpack" >>../submitted_jobs.yaml\n'
        final_script_str += 'echo -e "${ffa_jid##* }:\\n  cmd: sbatch --dependency=afterok:${unpack_jid##* } ffa.batch\\n  script: ffa.batch\\n  stage: ffa" >>../submitted_jobs.yaml\n'
    else:
        final_script_str += 'echo -e "${ffa_jid##* }:\\n  cmd: sbatch ffa.batch\\n  script: ffa.batch\\n  stage: ffa" >>../submitted_jobs.yaml\n'
    final_script_str += "cd ..\n\n"
    # cat single pulse results if necessary
    if config["fft"].get("run_single_pulse_search", False):
        final_script_str += "echo cat singlepulse files\n"
        final_script_str += f"cat fft_farm/results/*/singlepulse_* > fft_farm/singlepulse &&\n"
        final_script_str += "echo remove individual singlepulse files\n"
        final_script_str += f"rm fft_farm/results/*/singlepulse_*\n"

    final_script_str += "\n\ntouch fft_farm/DONE"  # this is for quicker querying whether the farm has run sucessfully

    # this takes forever and if run at same time as ffa slows everything down. Cutting for now, made a cleanup script instead
    # remove dat and inf files no longer needed (this file should only exist if pulsarx used and everything has been successfully symlinked over in ffa_setup)
#    final_script_str += """
#if test -f remove.txt; then
#  echo Remove excess inf and dat files
#  xargs -a remove.txt -d "\\n" rm 
#  rm remove.txt
#fi
#"""
    with open(os.path.join(farmdir, "final.sh"), "w") as f:
        f.write(final_script_str)


    # write resubmit_script.sh; even if everything goes right, need it to run final.sh
    # wiki says
    # "The only customization you need to do to this file is to put the correct account name as the "#SBATCH -A" argument."
    # so leaving -t and --mem as they are
    logging.info("Making resubmit_script.sh")
    check_status_script = os.path.join(config["pipeline_dir"], "did_farm_complete.py")
    resubmit_str = f"""#!/bin/bash
#SBATCH -t 0-00:30
#SBATCH --mem=4000M
#  You have to replace Your_account_name below with the name of your account:
#SBATCH --account={config["slurm"]["account"]}

"""
    resubmit_str +=  sbatch_email_from_config(config, "fft")
    resubmit_str +=f"""
module load meta-farm

# Don't change anything below this line

autojob.run
exit $(python {check_status_script})
"""
    # ignored the clear advice not to change anything so that if the farm isn't complete and this triggers, it'll exit with a FAILED status
    with open(os.path.join(farmdir, "resubmit_script.sh"), "w") as f:
        f.write(resubmit_str)

    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Set up a fft META farm for a .fdmt file. Run in dirctory containing the fdmt file",
    )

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
        action="store_true",
        help="If directory for the farm already exists, overwrite it without prompting",
    )

    parser.add_argument(
        "--log", type=str, help="name of file to write log to", default=None
    )

    parser.add_argument(
        "-v",
        "--verbose",
        help="Increase logging level to debug",
        action="store_const",
        dest="loglevel",
        const=logging.DEBUG,
        default=logging.INFO,
    )

    # args = parser.parse_args(args_in)
    args = parser.parse_args()

    if args.log is not None:
        logging.basicConfig(
            filename=args.log,
            filemode="a",
            format="%(asctime)s %(levelname)s:%(message)s",
            datefmt="%d-%b-%y %H:%M:%S",
            level=args.loglevel,
        )
    else:
        logging.basicConfig(
            format="%(asctime)s %(levelname)s:%(message)s",
            datefmt="%d-%b-%y %H:%M:%S",
            level=args.loglevel,
            stream=sys.stdout,
        )

    # get config
    if not os.path.exists(args.configfn):
        raise AttributeError(f"Configuration file {args.configfn} does not exist")
    with open(args.configfn) as f:
        config = yaml.safe_load(f)

    setup_fft_farm("fft_farm", config, args.configfn, overwrite=args.overwrite)
