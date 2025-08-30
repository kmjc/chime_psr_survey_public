import yaml
import os, sys
import glob
import argparse
import numpy as np
from utils import (
    get_coherent_DM_from_fil_name,
    sbatch_preamble,
    sbatch_modules_env_from_specific_config,
    sbatch_pythonpath,
    hms_to_hours,
    hours_to_hms,
    string_commands_together,
    DedispersionMethod,
    sbatch_email_from_config,
)
from pathlib import Path
import logging


# UGH this script is a mess. CLEAN UP and condense at some point (HA)


# tweaked from riptide
def wmin(riptide_config):
    """ Minimum pulse width being searched for """
    search_ranges = riptide_config['ranges']
    min_widths = [
        kw['ffa_search']['period_min'] / kw['ffa_search']['bins_min']
        for kw in search_ranges
    ]
    return min(min_widths)


# tweaked from riptide
# main thing was adding coherent-DM handling
def select_dms(trial_dms, dm_start, dm_end, fmin, fmax, nchans, wmin, trial_dms_diff_from_cdm=None):
    """
    Trial DMs are selected such that the amount of pulse broadening caused by
    DM error is no greater than max(tsmear, wmin) where tsmear is the amount
    of pulse broadening caused by intra-channel smearing, and wmin the minimum
    pulse width being searched for.

    If observations were coherently dedispersed pass in trial_dms_diff_from_cdm
    In this case your trial_dms must already be sorted in ascending order

    Parameters
    ----------
    trial_dms : ndarray or iterable
    dm_start : float
        Start DM
    dm_end : float
        End DM
    fmin: float
        Lower edge of the frequency band
    fmax: float
        Upper edge of the frequency band
    nchans: int
        Number of frequency channels
    wmin: float
        Minimum pulse width in sections
    trial_dms_diff_from_cdm: ndarray or iterable of same shape as trial_dms
        DM - coherent_DM, for each DM in trial_dms

    Returns
    -------
    selected : ndarray
    """
    # Manchester-Taylor convention
    KDM = 1.0 / 2.41e-4

    trial_dms = np.asarray(trial_dms)
    mask = (trial_dms >= dm_start) & (trial_dms <= dm_end)
    trial_dms = trial_dms[mask]
    if trial_dms_diff_from_cdm is None:
        trial_dms = np.sort(trial_dms)
        trial_dms_diff_from_cdm = trial_dms
    else:
        if (trial_dms != np.sort(trial_dms)).any():
            raise RuntimeError("If using trial_dms_diff_from_cdm, then trial_dms must already be sorted")
        trial_dms_diff_from_cdm = trial_dms_diff_from_cdm[mask]

    if (trial_dms_diff_from_cdm < 0).any():
        trial_dms_diff_from_cdm = np.abs(trial_dms_diff_from_cdm)

    if not trial_dms.size:
        raise ValueError(f"No trial DMs between {dm_start:.4f} and {dm_end:.4f}")

    # tdisp = kdisp * abs(dm - coherent_dm)
    kdisp = KDM * (fmin**-2 - fmax**-2)
    cw = (fmax - fmin) / nchans
    fmid = (fmax + fmin) / 2.0

    # tsmear = ksmear * dm
    ksmear = KDM * ((fmid-cw/2)**-2 - (fmid+cw/2)**-2)

    # Coverage radius (in DM space) of every trial DM
    # Within this radius, the total smearing time is <= wmin
    radii = np.maximum(wmin, ksmear * trial_dms_diff_from_cdm) / kdisp
    logging.info(f"DM radius for selecting trial DMs spans: {radii.min()}, {radii.max()}")

    def dm_gap(i, j): # assumes i <= j
        return (trial_dms[j] - radii[j]) - (trial_dms[i] + radii[i])

    def largest_in_range(i):
        for j in range(i, trial_dms.size):
            if dm_gap(i, j) > 0:
                return max(j - 1, i + 1)
        return max(j, i + 1)

    icur = 0
    selected = [trial_dms[icur]]

    while True:
        inext = largest_in_range(icur)

        if inext >= trial_dms.size:
            break

        if inext == icur + 1 and dm_gap(icur, inext) > 0:
            logging.warning(
                f"The step from trial DM {trial_dms[icur]:.4f} should not exceed "
                f"{2 * radii[icur]:.4f}, "
                f"but the next available trial DM lies farther, at {trial_dms[inext]:.4f}")
        selected.append(trial_dms[inext])
        icur = inext
    return np.asarray(selected)


def get_ffa_dat_names_from_fdmtyaml(fdmt_yaml_list, riptide_config, survey_config, allinfo=False):
    """
    Select dat names needed by ffa from a .fdmt.yaml (aka without needing the dat/inf file to exist)
    ASSUMES fmin, fmax and nchan are the same for all files
    """
    if isinstance(fdmt_yaml_list, str):
        fdmt_yaml_list = [fdmt_yaml_list]

    info = []

    for fdmt_yaml in fdmt_yaml_list:
        cdm = get_coherent_DM_from_fil_name(fdmt_yaml, survey_config)
        with open(fdmt_yaml, "r") as f:
            cfig = yaml.safe_load(f)

        base_dir = os.path.dirname(os.path.abspath(fdmt_yaml))
        base_name = os.path.basename(fdmt_yaml)[:-10]  #-10 for ".fdmt.yaml"

        dedisp_method = DedispersionMethod.from_config(survey_config)
        if dedisp_method.fdmt or dedisp_method.pyfdmt:
            dar_name = f"{base_dir}/{base_name}/{base_name}_datinf"
            # check exists and get abs path
            glob_results = glob.glob(dar_name+"*.dar")
            if not glob_results:
                logging.warning(f"get_ffa_dat_names_from_fdmtyaml: no glob matches found for {dar_name}*.dar; skipping")
                continue
            if not os.path.isfile(glob_results[0]):
                logging.warning(f"get_ffa_dat_names_from_fdmtyaml: {glob_results[0]} does not exist; skipping")
        elif dedisp_method.pulsarx:
            dar_name = base_dir

        flo_cntr = cfig["inf_dict"]["lofreq"]
        chan_width = cfig["inf_dict"]["chan_width"]
        nchans = cfig["inf_dict"]["numchan"]

        dms = cfig["DMs"]
        dats = [f"{infnm[:-4]}.dat" for infnm in cfig["inf_names"]]

        for i in range(len(dms)):
            info.append((dms[i], cdm, dar_name, dats[i]))

    # ugh numpy's hatred for strings is really annoying
    maxdar = max([len(x[2]) for x in info])
    maxdat = max([len(x[3]) for x in info])
    dt = [("DM", float), ("cDM", float), ("dar", f"<U{maxdar}"), ("dat", f"<U{maxdat}")]

    data = np.array(info, dtype=dt)
    sorteddata = np.sort(data, order='DM')

    logging.info(f"Selecting DMs")
    selected_dms = select_dms(
            sorteddata["DM"],
            sorteddata["DM"][0],
            sorteddata["DM"][-1],
            flo_cntr - chan_width/2,
            flo_cntr + (nchans - 0.5)*chan_width,
            nchans,
            wmin(riptide_config),
            trial_dms_diff_from_cdm=np.abs(sorteddata["DM"]-sorteddata["cDM"]),
        )

    idxes = [np.where(sorteddata["DM"] == seldm)[0][0] for seldm in selected_dms]
    selected_data = sorteddata[np.array(idxes)]
    logging.info(f"Selected {len(selected_data)} out of {len(sorteddata)} trial DMs")
    if allinfo:
        return selected_data
    else:
        return selected_data["dat"]


def save_dict_ffa_dats(fdmt_yaml_list, riptide_config, survey_config, outyaml):
    """
    Save a yaml which is a dict of fdmt_filename: [list, of , dats, to grab]
    If yaml already exists, either add to it or if that fdmt file already exists, replace it if overwrite=True"""
    dats_to_grab = get_ffa_dat_names_from_fdmtyaml(fdmt_yaml_list, riptide_config, survey_config, allinfo=True)


    out = {}
    logging.info(f"Adding DM trials from {set(dats_to_grab['dar'])}")
    for darfn in set(dats_to_grab["dar"]):
        dats_tmp = list(dats_to_grab["dat"][dats_to_grab["dar"] == darfn])
        out[str(darfn)] = [str(x) for x in dats_tmp]  # freaking numpy strings and yamls!
        logging.debug(f"Selected {len(out[str(darfn)])} DMs from {darfn}")

    logging.info(f"Writing {outyaml}")
    with open(outyaml, "w") as f:
        yaml.dump(out, f)

    return 0


def make_unpack_command(dar_file, datlist, target_dir="./"):
    """
    Make command to extract dat files in <datlist> and their corresponding inf files from <dar_file> and put them in <target_dir>
    """
    base_cmd = f"dar -R {target_dir} -O -w -x {dar_file} -v -g "
    inflist = [f"{dat[:-4]}.inf" for dat in datlist]
    files_to_extract = [val for pair in zip(datlist, inflist) for val in pair]
    return base_cmd + " -g ".join(files_to_extract)


def write_get_ffa_dat_sbatch(ffa_dats_yaml, config, outdir, ignoredars = []):
    if not os.path.exists(ffa_dats_yaml):
        raise AttributeError(f"ffa_dats_yaml file {ffa_dats_yaml} does not exist")
    logging.info(f"Reading info from {ffa_dats_yaml}")
    with open(ffa_dats_yaml, "r") as f:
        ffa_dats_dict = yaml.safe_load(f)

    darlist = sorted(list(ffa_dats_dict.keys()))
    if len(darlist) == len(ignoredars):
        logging.info(f"darlist and ignoredars are the same length, no files need to be unpacked, exiting")
        return 0
    logging.info(f"{len(darlist) - len(ignoredars)} dars to unpack")
    for ignoredar in ignoredars:
        logging.debug(f"ignoring: {ignoredar}")

    sbatch_name = f"ffa_dat_unpack.batch"

    if outdir[0] == "/":
        fulloutdir = outdir
    else:
        fulloutdir = os.path.join(os.getcwd(), outdir)

    dedisp_method = DedispersionMethod.from_config(config)
    if dedisp_method.pulsarx or dedisp_method.prepsubband:
        # don't bother writing a script, just symlink stuff over
        # Nb if prepsubband then I set dar="fdmt_prepsubband"
        to_remove = set([])
        for i, dar in enumerate([d for d in darlist if d not in ignoredars]):
            for dat in ffa_dats_dict[dar]:
                inf = f'{dat[:dat.rfind(".dat")]}.inf'
                print(f"symlinking {dat} and {inf}")
                os.symlink(os.path.abspath(os.path.join(dar, dat)), os.path.join(fulloutdir, dat))
                os.symlink(os.path.abspath(os.path.join(dar, inf)), os.path.join(fulloutdir, inf))
        # NB probably also want to delete everything that don't symlink
            all_dats_for_dar = [os.path.basename(dat) for dat in glob.glob(os.path.join(dar, "*.dat"))]
            excess_dats = set(all_dats_for_dar) - set(ffa_dats_dict[dar])
            to_remove.update([os.path.join(dar, dat) for dat in excess_dats])
            to_remove.update([os.path.join(dar, f"{dat[:-3]}inf") for dat in excess_dats])
        print(f"Found {len(to_remove)} dat and inf files which can be deteleted, writing their names to remove.txt")
        with open("remove.txt", "w") as fout:
            fout.write("\n".join(sorted(list(to_remove))))

        return "fake_name.batch"
    elif dedisp_method.fdmt or dedisp_method.pyfdmt:
        sbatch_name = f"ffa_dat_unpack.batch"
        # slurm preamble
        script_config = config["ffa_setup"]
        # compute time based on number of fdmt files
        if script_config.get("time", ""):
            use_time = script_config["time"]
        else:
            base_time = hms_to_hours(script_config["time_per_dar"])
            tot_time = base_time * len(darlist)
            if tot_time > 6:
                logging.warning(f"time is {tot_time} hours")
            use_time = hours_to_hms(tot_time)


        sbatch_str = sbatch_preamble(
            config["slurm"]["account"],
            use_time,
            script_config["memory"],
            f"slurm-ffadatunpack",
        ) + sbatch_email_from_config(config, "unpack_ffa") + "\n\n" + sbatch_pythonpath(config) + sbatch_modules_env_from_specific_config(script_config, config["envs"], config["modulefiles"])

        sbatch_str += f"\nmkdir -p {fulloutdir}\n"

        unpack_cmds = []
        dont_echo = []
        for i, dar in enumerate([d for d in darlist if d not in ignoredars]):
            single_dar_ffa_cmds = [
                f"echo START UNPACK {dar}",
                make_unpack_command(dar, ffa_dats_dict[dar], target_dir=fulloutdir),
                f"echo DONE UNPACK {dar}",
            ]
            unpack_cmds.extend(single_dar_ffa_cmds)
            dont_echo.extend([3*i, 3*i+2])
        

        sbatch_str += string_commands_together(unpack_cmds, failure_message="Failed while unpacking dar files", dontecho=dont_echo)

        sbatch_str += "\necho `date`\necho 'Done'"

        logging.info(f"Writing sbatch script to {sbatch_name}")
        with open(sbatch_name, "w") as f:
            f.write(sbatch_str)
        return sbatch_name


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="""
        Make a yaml associating ffa .dat files to grab with their dar files and write an sbatch script to unpack them.
        Based on options set in config and riptide config.
        """,
    )

    parser.add_argument(
        "filenames",
        help=".fdmt.yaml files",
        type=str,
        nargs="+",
    )

    parser.add_argument("-r", "--riptide", type=str, help="riptide config file. If not set script will check the survey config for ['ffa']['riptide_config']")

    parser.add_argument(
        "-config",
        "--configfn",
        type=str,
        default=os.path.join(os.path.dirname(__file__), "psr_survey_config.yaml"),
        help="yaml file containing the survey parameters",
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

    args = parser.parse_args()

    if args.log is not None:
        logging.basicConfig(
            filename=args.log,
            filemode="w",
            format="%(asctime)s - %(message)s",
            datefmt="%d-%b-%y %H:%M:%S",
            level=args.loglevel,
        )
    else:
        logging.basicConfig(
            format="%(asctime)s - %(message)s",
            datefmt="%d-%b-%y %H:%M:%S",
            level=args.loglevel,
            stream=sys.stdout,
        )

    # get config
    logging.debug(f"Loading survey config file from {args.configfn}")
    if not os.path.exists(args.configfn):
        raise AttributeError(f"Configuration file {args.configfn} does not exist")
    with open(args.configfn) as f:
        config = yaml.safe_load(f)

    # get riptide config
    if args.riptide is not None:
        if os.path.exists(args.riptide):
            riptide_configfn = args.riptide
        else:
            raise AttributeError(f"{args.riptide} does not exist")
    else:
        riptide_configfn = config["ffa"].get("riptide_config", "")
        if not riptide_configfn:
            raise AttributeError(f"riptide_config neither passed in as argument nor found in {args.configfn}")

        # deal with relative filename
        if riptide_configfn[0] != "/":
            riptide_configfn = os.path.join(os.path.dirname(args.configfn), riptide_configfn)
            riptide_configfn = os.path.abspath(riptide_configfn)

        if not os.path.exists(riptide_configfn):
            raise AttributeError(f"{riptide_configfn} does not exist")

    logging.debug(f"Loading riptide config from {riptide_configfn}")
    with open(riptide_configfn) as f:
        riptide_config = yaml.safe_load(f)


    fdmt_yaml_list = args.filenames

    if not os.path.exists("ffa"):
        logging.info("Creating ffa directory")
        os.mkdir("ffa")
    outyaml = "ffa/ffa_dats.yaml"

    save_dict_ffa_dats(fdmt_yaml_list, riptide_config, config, outyaml)
    ffa_sbatch_name = write_get_ffa_dat_sbatch(outyaml, config, "ffa")
    if not ffa_sbatch_name:
        sys.exit(1)
        
