import yaml
import os
import sys
import argparse
import glob
from utils import (
    get_coherent_DM_from_fil_name,
    sbatch_preamble_most_from_config,
    sbatch_modules_env_from_specific_config,
    echo_date_cmd,
    sbatch_pythonpath,
    parse_time_str,
    time_to_sbatch_str,
    parse_mem_str,
    mem_to_sbatch_str,
    string_commands_together,
    DedispersionMethod,
    hms_to_hours,
    hours_to_hms,
)
from presto_without_presto import sigproc
from bad_channels import get_bad_channel_from_fil
import subprocess

def get_downsamp_factors(cdm, config):
    dedisp_method = DedispersionMethod(config.get("dedisp_method", "fdmt"))
    if dedisp_method.pulsarx:
        return []
    ds = []
    for scr in config["dedisp_plan"][cdm]:
        for plan in scr["plans"]:
            ds.append(plan[1])
    ds = set(ds)
    return list(ds - set([1]))

def write_preprocess_sbatch(filname, config, overwrite=True):
    sbatch_name = f"preprocess_{filname[:-4]}.batch"
    dmprec = config["dedisp_plan"]["dmprec"]
    dedisp_method = DedispersionMethod(config.get("dedisp_method", "fdmt"))

    # if not specified, set gulp to be the same as what rfifind is using
    gulp = config["droptot_downsamp"].get("gulp", 0)
    if not gulp:
        print("Setting gulp to match rfifind")
        gulp = config["rfifind"]["blocks"]*2400

    timestr = config["droptot_downsamp"]["time"]
    if dedisp_method.pulsarx or config["sift_fft"]["fold_options"].get("pulsarx_fold", False):
        # add 30min for the DM0 mask application, clipping etc
        timestr = hours_to_hms(hms_to_hours(timestr) + 0.5)

    # massage sbatch options based on both things
    sbatch_str = sbatch_preamble_most_from_config(
        timestr,
        config["droptot_downsamp"]["memory"],
        f"slurm-droptot-downsamp-rfifind",
        config,
        mailcode='droptot_downsamp'
    ) + sbatch_modules_env_from_specific_config(
        config["droptot_downsamp"],
        config["envs"],
        config["modulefiles"]
    ) + sbatch_pythonpath(config)

    filnames = glob.glob(filname)
    if not filnames:
        raise AttributeError(f"No files matching {filname} were found")


    # Make the droptot_downsamp part
    ## get tscrunching factor for fdp
    extra_fdp_opts = ""
    min_fdp_tsamp_us = config["droptot_downsamp"].get("min_fdp_tsamp_us", 0)/1E6
    if min_fdp_tsamp_us:
        header, hdrlen = sigproc.read_header(filname)
        if header["tsamp"] < min_fdp_tsamp_us:
            fdp_tscrunch_fac = round(min_fdp_tsamp_us/header["tsamp"])
            extra_fdp_opts = f"--fdp_tscrunch {fdp_tscrunch_fac}"

    cdm = get_coherent_DM_from_fil_name(filname, config)
    # pass in filname first or it gets bundles up into --downsamp
    cmd = f'python {os.path.join(config["bits_and_pieces_dir"], "fix_dropped_packets_nopresto.py")} {filname} --gulp {gulp} --stats {extra_fdp_opts}'
    rfifind_blocks = config["rfifind"].get("blocks", 0)
    if rfifind_blocks:
        cmd += f' --rfifind_gulp {rfifind_blocks*2400}'
    downsamps = get_downsamp_factors(cdm, config)
    if downsamps:
        cmd += ' --downsamp'
        for ds in downsamps:
            cmd += f" {ds}"

    cmds = [
        cmd,
        ]

    sbatch_str += "\n###"
    sbatch_str += "\necho 'Starting droptot, downsampling, and stats'"
    sbatch_str += string_commands_together(cmds, failure_message="Failed on fdp (droptot, downsampling, stats)")
    sbatch_str += "###\n"


    # Get the ignorechans
    # NB this all assumes presto format. No ranges, just a list of channels separated by ","
    zaplist = set([])
    if config.get("extra_zapchans_file", None) is not None:
        print(f"Getting extra channels to zap from {config['extra_zapchans_file']}")
        with open(config["extra_zapchans_file"], "r") as f:
            raw = f.readlines()
            zaplines_extra = [ln.strip() for ln in raw if raw[0]!="#" and ln != "\n"]
        if len(zaplines_extra) > 1:
            print(f"More than one line read in, will attempt to combine them")
        zaplist_extra = []
        for zapline in zaplines_extra:
            # there's an int conversion in here as a soft check that the line is actually a list of channels
            zaplist_extra.extend([int(x) for x in zapline.split(",")])
        zaplist = zaplist.union(set(zaplist_extra))

    print("Getting bad channels")
    bad_channel_str = get_bad_channel_from_fil(filname)
    bad_channel_list = [int(x) for x in bad_channel_str[-1].split(",")]
    zaplist = zaplist.union(set(bad_channel_list))
    zaplist_str = ",".join([f"{x}" for x in sorted(list(zaplist))])
                

    # Make the rfifind part
    sbatch_str +="\n\n\n###\necho `date`\necho 'Starting rfifind'"
    specific_config = config['rfifind']
    sbatch_str += sbatch_modules_env_from_specific_config(specific_config, config["envs"], config["modulefiles"])

    # add any other options
    other_opts = []
    if specific_config.get("blocks", ""):
        other_opts.append(f"-blocks {specific_config['blocks']}")
    if specific_config.get("zerodm", False):
        other_opts.append("-zerodm")
    if zaplist_str:
        other_opts.append(f"-ignorechan {zaplist_str}")

    other_opts_nocompute = []
    if specific_config.get("intfrac", ""):
        other_opts_nocompute.append(f"-intfrac {specific_config['intfrac']}")
    if specific_config.get("chanfrac", ""):
        other_opts_nocompute.append(f"-chanfrac {specific_config['chanfrac']}")
    if zaplist_str:
        other_opts_nocompute.append(f"-ignorechan {zaplist_str}")

    rfifind_cmd = f"rfifind {' '.join(other_opts)} -o ${{FN}} ${{FIL}}"
    #rfifind_cmd_nocompute = f"rfifind -nocompute {' '.join(other_opts_nocompute)} -mask ${{FN}}_rfifind.mask -o ${{FN}} ${{FIL}}"

    rfipipeline_cmd = f'python {os.path.join(config["bits_and_pieces_dir"], "rfi_pipeline.py")} ${{FN}}_rfifind.mask --extra_stats_file ${{FN}}_stats.npz -o '
    if config["rfi_pipeline"].get("include_rfifind", False):
        rfipipeline_cmd += "--include_rfifind "
    rfipipeline_option = config["rfi_pipeline"].get("option", "")
    if rfipipeline_option:
        rfipipeline_cmd += f"--option '{rfipipeline_option}' "
    if zaplist_str:
        rfipipeline_cmd += f"--ignorechans {zaplist_str}"

    sbatch_str += f'''
FIL="{filname[:-4]}_fdp.fil"
FN=${{FIL%.fil}}
'''

    sbatch_str += string_commands_together(
        [rfifind_cmd, "mkdir -p rfifind_bkp", "cp ${FN}_rfifind.* rfifind_bkp"],
        failure_message="Failed on rfifind",
    )

    sbatch_str +="\n\n\n###\necho `date`\necho 'Starting rfi_pipeline'"
    specific_config = config['rfi_pipeline']
    sbatch_str += sbatch_modules_env_from_specific_config(specific_config, config["envs"], config["modulefiles"])
    sbatch_str += string_commands_together(
        [rfipipeline_cmd],
        failure_message="Failed on rfi_pipeline.py",
    )

#echo "{rfifind_cmd_nocompute}"
#{rfifind_cmd_nocompute}
#echo `date`
#python {os.path.join(config["pipeline_dir"], "check_rfifind_bad_int_frac.py")} --slurmoutfile "${{SLURM_JOB_NAME}}-${{SLURM_JOB_ID}}.out"

    # if pulsarx, do the DM0 mask application, clipping etc
    if dedisp_method.pulsarx or config["sift_fft"]["fold_options"].get("pulsarx_fold", False):
        sbatch_str += "\n\n# extra step if running pulsarx dedispersion/fold"
        sbatch_str += sbatch_pythonpath(config) + sbatch_modules_env_from_specific_config(config["dedisp_plan"], config["envs"], config["modulefiles"])

        # being lazy, copy-pasting over stuff from fdmt_dedisp_mash_maker to get some variable names need for brute force dedisp command
        absfilname = os.path.abspath(filname)
        absfilname = f"{absfilname[:-4]}_fdp.fil"

        # do the brute force dedispersion - it's not actually dedispersing, just applying the mask and clipping
        brute_force_dm = 0
        brute_force_gulp = 200000
        base_filname = absfilname[:-4]
        ignorechanstr = f"$(<{base_filname}_rfifind.ignorechans)"
        dm0clip_cmd = f'python {os.path.join(config["bits_and_pieces_dir"], "chunk_dedisperse.py")} -d {brute_force_dm} --dmprec {dmprec} --droptotsig 0 -m {base_filname}_rfifind.mask --ignorechan "{ignorechanstr}" {absfilname} {brute_force_gulp}'
        sbatch_str += string_commands_together(
            [dm0clip_cmd],
            failure_message="Failed on chunk_dedisperse.py",
        )

    # Since data now moved to nearline, want to save on space and delete fil file when done.
    # but the original fil is globbed in a few places (like the pipeline) so softlink fdp file
    # Needs to happen last or if get a failure and pipeline auto-resubmits then weird things happen
    sbatch_str += f"\n\nrm {filname} &&\nln -s {filname[:-4]}_fdp.fil {filname}"


    if not os.path.exists(sbatch_name) or overwrite:
        with open(sbatch_name, "w") as f:
            f.write(sbatch_str)

    return sbatch_name


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Write a sbatch script to correct for dropped packets, downsample, and run rfifind for a single .fil file based on options set in config. Run in dirctory containing the filterbank",
    )

    parser.add_argument(
        "filename",
        type=str,
        help="filterbank file",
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

    sbatch_name = write_preprocess_sbatch(args.filename, config)
    sys.exit(0)
