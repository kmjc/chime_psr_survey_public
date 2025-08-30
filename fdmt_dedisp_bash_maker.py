import yaml
import numpy as np
import os, sys
import argparse
from utils import (
    get_coherent_DM_from_fil_name,
    sbatch_preamble_most_from_config,
    sbatch_modules_env_from_specific_config,
    sbatch_pythonpath,
    string_commands_together,
    get_massaged_basename,
    or_exit_with_message,
    sort_list,
    DedispersionMethod,
)
from get_common_N import get_common_N

def get_dedisp_sbatch_names(filname, config):
    dedisp_method = DedispersionMethod(config.get("dedisp_method", "fdmt"))
    if dedisp_method.fdmt or dedisp_method.pyfdmt:
        return get_dedisp_sbatch_names_fdmt(filname, config)
    elif dedisp_method.pulsarx:
        return get_dedisp_sbatch_names_pulsarx(filname, config)
    else:
        raise AttributeError(f"dedisp_method {dedisp_method.method} is not a valid option ('fdmt', 'pulsarx', 'pyfdmt')")
    
def get_dedisp_sbatch_names_pulsarx(filname, config):
    dmprec = config["dedisp_plan"]["dmprec"]
    cdm = get_coherent_DM_from_fil_name(filname, config)
    sbatch_names = [f"pulsarx_{cdm:.{dmprec}f}.batch"]
    return sbatch_names

def get_dedisp_sbatch_names_fdmt(filname, config):
    dmprec = config["dedisp_plan"]["dmprec"]
    cdm = get_coherent_DM_from_fil_name(filname, config)
    sbatch_names = []
    for i in range(len(config["dedisp_plan"][cdm])):
        sbatch_name = f"fdmt2bin_{cdm:.{dmprec}f}_{i}.batch"
        sbatch_names.append(sbatch_name)
    return sbatch_names


def get_dedisp_plan_sbatch_str(pln, filname, common_N, config, dmprec, max_size, fdmt_dir, fdmt_version="fdmt"):
    brute_force_dm, downsampling, fdmt_dm, fdmt_mindmstep, fdmt_gulp = pln
    base_filname = filname[:-4]
    if downsampling != 1:
        downsamp_filname = base_filname + f"_t{downsampling}"
    else:
        downsamp_filname = base_filname
    bf_filname = downsamp_filname + f"_DM{brute_force_dm:.{dmprec}f}.fil"
    downsamp_filname += ".fil"

    if common_N % downsampling:
        raise AttributeError(f"N wish to pad to ({common_N}) doesn't divide nicely into downsampling ({downsampling})")

    ignorechanstr = f"$(<{base_filname}_rfifind.ignorechans)"
    fdmt_script = os.path.join(config["bits_and_pieces_dir"], f"chunk_{fdmt_version}_fb2bin.py")
    cmd_bf = f'python {os.path.join(config["bits_and_pieces_dir"], "chunk_dedisperse.py")} -d {brute_force_dm} --dmprec {dmprec} --droptotsig 0 -m {base_filname}_rfifind.mask --ignorechan "{ignorechanstr}" {downsamp_filname} {config["dedisp_plan"]["brute_force_gulp"]}'
    cmd_fdmt = f'python {fdmt_script} -d {fdmt_dm} --atdm {brute_force_dm:.{dmprec}f} --dmprec {dmprec} --mindmstep {fdmt_mindmstep:.{dmprec}f} --padto {int(common_N // downsampling)} --split_file --max_size {max_size} -o {fdmt_dir} --log {fdmt_dir}/${{SLURM_JOB_NAME}}-${{SLURM_JOB_ID}}-{brute_force_dm:.{dmprec}f}.log --fdmt_corr_fac {config["dedisp_plan"].get("fdmt_corr_fac", 1)} '

    if config["dedisp_plan"].get("massage_basename", False):
        cmd_fdmt += f"--outdatbase {get_massaged_basename(bf_filname)} "
    cmd_fdmt += f'{bf_filname} {fdmt_gulp}'
    #cmd_setupfarm = f'python {os.path.join(config["pipeline_dir"], "setup_fft_farm.py")} --ffa --from_log {fdmt_dir}/${{SLURM_JOB_NAME}}-${{SLURM_JOB_ID}}-{brute_force_dm:.{dmprec}f}.log'
    cmd_cleanup_bf = f'rm {bf_filname}'

    dedisp_plan_sbatch_str = "\n###\n"
    dedisp_plan_sbatch_str +=  f"echo `date`\n"
    dedisp_plan_sbatch_str +=  f"echo START PLAN {pln}\n"
    dedisp_plan_sbatch_str +=  f"echo '{cmd_bf}'\n"
    dedisp_plan_sbatch_str +=  f"{cmd_bf} &&\n"
    dedisp_plan_sbatch_str +=  f"echo `date` &&\necho '{cmd_fdmt}' &&\n"
    dedisp_plan_sbatch_str +=  f"{cmd_fdmt} &&\n"
    dedisp_plan_sbatch_str +=  f"echo `date` &&\necho '{cmd_cleanup_bf}' &&\n"
    dedisp_plan_sbatch_str +=  f"{cmd_cleanup_bf} &&\n"
    dedisp_plan_sbatch_str +=  f"echo DONE PLAN {pln} &&\n"
    dedisp_plan_sbatch_str +=  f"echo `date` {or_exit_with_message('Dedispersion/FDMT failed')}\n"
    dedisp_plan_sbatch_str += "###\n"

    return dedisp_plan_sbatch_str

def write_dedisp_sbatch(filname, config, overwrite=True, ignoreplans=[]):
    dedisp_method = DedispersionMethod(config.get("dedisp_method", "fdmt"))
    if dedisp_method.fdmt or dedisp_method.pyfdmt:
        return write_dedisp_sbatch_fdmt(filname, config, overwrite=overwrite, ignoreplans=ignoreplans, fdmt_version=dedisp_method.method)
    elif dedisp_method.pulsarx:
        return write_dedisp_sbatch_pulsarx(filname, config, overwrite=overwrite)
    else:
        raise AttributeError(f"dedisp_method {dedisp_method.method} is not a valid option ('fdmt', 'pulsarx', 'pyfdmt')")

def get_dms(cdm, config):
    dmprec = config["dedisp_plan"]["dmprec"]

    dm_lists = []
    lodms = []

    for mem_divisions in config["dedisp_plan"][cdm]:
        for pln in mem_divisions["plans"]:
            lodm, downsamp, fdmt_dm, ddm, fdmt_gulp = pln
            hidm = lodm + fdmt_dm
            ndm = int(fdmt_dm/ddm)
            dms = np.linspace(lodm, hidm, int(ndm), endpoint=False)
            dm_lists.append(list(dms))
            lodms.append(lodm)

    dm_lists = sort_list(dm_lists, lodms)
    dms_plan = sum(dm_lists, [])  # this flattens it
    return [float(dm) for dm in dms_plan]  # stupid numpy floats and yaml!


def write_ddplan(cdm, config, overwrite=True):
    dmprec = config["dedisp_plan"]["dmprec"]
    ddplan_fname = f"ddplan_{cdm:.{dmprec}f}.txt"

    plans = []
    for mem_divisions in config["dedisp_plan"][cdm]:
        for pln in mem_divisions["plans"]:
            lodm, downsamp, fdmt_dm, ddm, fdmt_gulp = pln
            ndm = int(fdmt_dm/ddm)
            hidm = lodm + ddm*ndm
            plans.append([downsamp, 1, lodm, ddm, ndm, hidm])

    # sort by lodm
    plans.sort(key=lambda x: x[2])
    i = 1
    while i <len(plans):
        pln = plans[i]
        last_pln = plans[i-1]

        # smush duplicates into 1 plan
        # if ddms match and lodm = last hidm
        if (pln[3] == last_pln[3]) and (f"{pln[2]:.{dmprec}f}" == f"{last_pln[5]:.{dmprec}f}"):
            pln = plans.pop(i)
            i -= 1
            # update ndm in prev plan
            plans[i][4] += pln[4]
            # update hidm in prev plan
            plans[i][5] = pln[5]
        i+=1

    ddplan_strs = [" ".join([f"{x}" for x in pln[:-1]]) for pln in plans]
    ddplan_strs.insert(0, "# td fd dms ddm ndm")

    if not os.path.exists(ddplan_fname) or overwrite:
        with open(ddplan_fname, "w") as f:
            f.write("\n".join(ddplan_strs))

    return ddplan_fname

def write_dedisp_sbatch_pulsarx(filname, config, overwrite=True):
    pulsarx_config = config.get("pulsarx", {})
    if pulsarx_config == {}:
        raise RuntimeError(f"'pulsarx' key not found in config")

    dmprec = config["dedisp_plan"]["dmprec"]
    cdm = get_coherent_DM_from_fil_name(filname, config)

    sbatch_name = f"pulsarx_{cdm:.{dmprec}f}.batch"

    absfilname = os.path.abspath(filname)

    # do the brute force dedispersion - it's not actually dedispersing, just applying the mask and clipping
    brute_force_dm = 0
    brute_force_gulp = 70000
    base_filname = absfilname[:-4]
    bf_filname = base_filname + f"_DM{brute_force_dm:.{dmprec}f}.fil"
    ignorechanstr = f"$(<{base_filname}_rfifind.ignorechans)"
    cmd_bf = f'python {os.path.join(config["bits_and_pieces_dir"], "chunk_dedisperse.py")} -d {brute_force_dm} --dmprec {dmprec} --droptotsig 0 -m {base_filname}_rfifind.mask --ignorechan "{ignorechanstr}" {absfilname} {brute_force_gulp}'


    ddplan = os.path.join(os.path.dirname(absfilname), write_ddplan(cdm, config, overwrite=overwrite))

    if pulsarx_config.get("bindings", []):
        bindings = "-B " + " -B ".join(pulsarx_config["bindings"])
        # bind /tmp and /var/tmp inside the container to ${SLURM_TMPDIR}
        # https://docs.alliancecan.ca/wiki/Apptainer recommends using -W ${SLURM_TMPDIR}
        # but it's using -c too. From the docs I can't tell if -W has any effect without that and whether it overrides $HOME only then or in general (which I do not want)
        # thus this:
        bindings += " -B ${SLURM_TMPDIR}:/tmp -B ${SLURM_TMPDIR}:/var/tmp"

    fdmt_dir = f"fdmt_{cdm:.{dmprec}f}"  # I'm keeping this misnomer since I think I glob for fdmt_* in a few places downstream in the pipeline
    os.makedirs(fdmt_dir, exist_ok=True)  # make it here since writing the fake .fdmt.yaml now

    # want outdatbase to NOT include the path. Because it gets written to the inf and is annoying when you move the dat file
    # this choice means cmd_pulsarx needs to be run inside the fdmt_dir and means all the other stuff needs to be absolute paths
    outdatbase = get_massaged_basename(os.path.basename(bf_filname))

    # replace cpu, memory and time settings with cdm-specific one if necessary
    cpu_time_mem = {
        "cpus": pulsarx_config.get('cpus', 1),
        "memory": pulsarx_config["memory"],
        "time": pulsarx_config["time"],
    }
    cdm_specific_opts = pulsarx_config.get("cdm_specific_opts", False)
    if cdm_specific_opts:
        if cdm in cdm_specific_opts.keys():
            for ky, val in cdm_specific_opts[cdm].items():
                cpu_time_mem[ky] = val

    cmd_pulsarx = f"apptainer exec {bindings} {pulsarx_config['sif']} dedisperse_all_fil -v --format presto --ddplan {ddplan} -f {bf_filname} -o {outdatbase} -t {cpu_time_mem['cpus']}"

    darname_base = f"pulsarx_DM{cdm:.{dmprec}f}"
    
    cmd_list = [
        f"cd {fdmt_dir}",
        "module load apptainer",
        cmd_pulsarx,
#        f"rm {bf_filname}",
        # dar stuff
#        f"mkdir -p {darname_base}",
#        f'dar -c {darname_base}/{darname_base}_datinf -I "*.dat" -I "*.inf" -w -s 20G',
#        "rm *.dat *.inf",
    ]

    dontecho = [0,1]  #,4,6]

    # . . . it seems quite ridiculous to dar stuff that I've already made! buuuut it's a lot of files!
    # also I don't want to use 4 cpus for this!
    # hmmmm how about I make dar-ing the pulsarx version of fdmt_unpack? That seems better.
    # orrrr it looks like dar has a -G option where can use multiple cores - nvm LOOKS like that's only useful when compressing and/or encrypting

    sbatch_str = sbatch_preamble_most_from_config(
        cpu_time_mem["time"],
        cpu_time_mem["memory"],
        f"slurm-pulsarx",
        config,
        mailcode="fdmt_dedisp",
        cpus=cpu_time_mem["cpus"],
        slurmoutbase=f"%x-{cdm:.{dmprec}f}-%j",
    ) + sbatch_pythonpath(config) + sbatch_modules_env_from_specific_config(config["dedisp_plan"], config["envs"], config["modulefiles"])

    sbatch_str += string_commands_together(cmd_list, failure_message="failed in dedispersion", connector=" &&\n", add_echodate=True, dontecho=dontecho)


    if not os.path.exists(sbatch_name) or overwrite:
        with open(sbatch_name, "w") as f:
            f.write(sbatch_str)

    ### make fake .fdmt.yaml ###
    # did a code search and of this I use (other than in the fdmt unpack obviously, since I won't be doing that)
    # lofreq, chan_width, numchan
    # check_ffa.py does use N, but I don't believe I use that script
    inf_dict = {
        "BW": 400.0,
        "bary": 0,
        "basenm": outdatbase,
        "chan_width": 0.390625,
        "lofreq": 400.390625,
        "numchan": 1024,
    }
    dms = get_dms(cdm, config)
    inf_names = [f"{outdatbase}_DM{dm:.{dmprec}f}.inf" for dm in dms]

    fake_fdmt_yaml = {
        "inf_names": inf_names,
        "DMs": dms,
        "inf_dict": inf_dict,
    }

    fake_fdmt_yaml_name = os.path.join(fdmt_dir, f"{darname_base}.fdmt.yaml")
    if not os.path.exists(fake_fdmt_yaml_name) or overwrite == True:
        with open(fake_fdmt_yaml_name, "w") as fout:
            yaml.dump(fake_fdmt_yaml, fout)

    ### make fake .fdmt.yaml ###

    return [sbatch_name]


def write_dedisp_sbatch_fdmt(filname, config, overwrite=True, ignoreplans=[], fdmt_version="fdmt"):
    dir = os.path.dirname(os.path.abspath(filname))
    common_N = get_common_N(dir)

    dmprec = config["dedisp_plan"]["dmprec"]
    cdm = get_coherent_DM_from_fil_name(filname, config)

    max_size = config["dedisp_plan"].get("max_size", "17.5E9")

    sbatch_names = []
    for i in range(len(config["dedisp_plan"][cdm])):
        script = config["dedisp_plan"][cdm][i]
        sbatch_name = f"fdmt2bin_{cdm:.{dmprec}f}_{i}.batch"
        sbatch_str = sbatch_preamble_most_from_config(
            script["time"],
            script["memory"],
            f"slurm-fdmt2bin-{cdm:.{dmprec}f}",
            config,
            mailcode="fdmt_dedisp",
        ) + sbatch_pythonpath(config) + sbatch_modules_env_from_specific_config(config["dedisp_plan"], config["envs"], config["modulefiles"])

        fdmt_dir = f"fdmt_{cdm:.{dmprec}f}"
        sbatch_str += f"\nmkdir -p {fdmt_dir}\n"

        all_plns_in_ingore = True
        for pln in script["plans"]:
            all_plns_in_ingore = all_plns_in_ingore & (pln in ignoreplans)

        if not all_plns_in_ingore:
            for pln in script["plans"]:
                if pln in ignoreplans:
                    continue

                sbatch_str += get_dedisp_plan_sbatch_str(pln, filname, common_N, config, dmprec, max_size, fdmt_dir, fdmt_version=fdmt_version)

            if not os.path.exists(sbatch_name) or overwrite:
                with open(sbatch_name, "w") as f:
                    f.write(sbatch_str)
        sbatch_names.append(sbatch_name)
        # print(sbatch_str)
    return sbatch_names


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Write a sbatch script for a .fil file based on options set in config. Run in dirctory containing the filterbank",
    )

    parser.add_argument("filename", type=str, help="filterbank filename")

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

    sbatch_names = write_dedisp_sbatch(args.filename, config)
    sys.exit(0)
