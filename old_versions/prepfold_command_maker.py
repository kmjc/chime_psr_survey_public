## splitting the sifting and the making of the fold commands into separate scripts
# needs:
#   presto
#   chime-psr
#   yaml

from __future__ import absolute_import
import re
import glob
import os, sys

# import presto.sifting as sifting
from presto_without_presto.sifting_edits import (
    sifting_DMprec_consolidatedcands as sifting,
)

import argparse
import yaml
import subprocess
import numpy as np
from math import ceil


def which_cdm(dm, cdms):
    """
    get the cdm associated with a particular dm
    assumes equal spacing between cdms
    """
    if len(cdms) == 1:
        return cdms[0]
    if type(dm) == str:
        dm = float(dm)
    if cdms[0] == 0:
        delta_cdms = cdms[1]
        lodms = [-delta_cdms / 2]
    else:
        delta_cdms = 2 * cdms[0]
        lodms = [0.0]
    for i in range(1, len(cdms)):
        lodms.append(lodms[0] + i * delta_cdms)

    lodms.append(999999)

    for i in range(len(cdms)):
        if dm >= lodms[i] and dm < lodms[i + 1]:
            cdm = cdms[i]
            return cdm


def get_downsamp(dm, config):
    """get to downsampling factor for a particular dm's dedispersion plan in the config"""
    cdm = which_cdm(dm, config["coherent_dms"])
    # plans are [brute_force_dm, downsampling, fdmt_dm, fdmt_mindmstep, fdmt_gulp]
    # print(cdm, type(cdm))
    # print(config['dedisp_plan'][cdm])
    plans = []
    for x in config["dedisp_plan"][cdm]:
        plans.extend(x["plans"])
    for plan in plans:
        if dm >= plan[0] and dm < plan[0] + plan[2]:
            return plan[1]
    print(
        f"{dm} (associated with cdm {cdm}) out of range {plans[0][0]} - {plans[-1][0]+plans[-1][2]}"
    )


# better version of get_folding_fil_fname
# in that it works better.
# Is more hackey to cover weirdnesses in how earlier pipeline stages remix the name
# which I need to fix, but until then there's this
# 1) run it on a sample *_DM<dm>_ACCEL_<zmax> file and globbed fil files from directory to get the reassembly order
# 2) then use that order to make all of the file names


def get_accel_components(accelname, cdm):
    """Helper function for get_reassemble_order and get_folding_fil_fname

    accelname (str) = name of ACCEL file, of form *_DM<dm>_ACCEL_<zmax>
    cdm (float) = corresponding coherent DM
                  can get from dm via
                  cdm = which_cdm(dm, config["coherent_dms"])

    NB makes the assumption that coherent DMs are widely spaced enough that int(cdm) gives a unique result
    """
    global DMaccel_re
    to_strip = DMaccel_re.search(accelname)
    stripped = accelname[: to_strip.start()] + accelname[to_strip.end() :]
    # this is a list of components in the ACCEL filename, minus the _DM<dm>_ACCEL_<zmax> ending, plus the cdm term
    accel_comp = stripped.split("_") + [f"DM{int(cdm)}"]
    return accel_comp


def get_reassemble_order(accelname, fils_from_glob, cdm):
    """
    Get the order for how to reassemble the accelname compnents into their order in the filterbank filename
    (yup this is hacktastic)

    accelname (str) = name of a sample ACCEL file, of form *_DM<dm>_ACCEL_<zmax>
    fils_from_glob (list) = globbed names of existing .fil files are trying to match to all of the ACCEL files
    cdm (float) = accelname's corresponding coherent DM
                  can get from dm via
                  cdm = which_cdm(dm, config["coherent_dms"])
    """
    accel_comp = get_accel_components(accelname, cdm)

    match_comp = None
    matches = []
    for try_fil in fils_from_glob:
        fil_comp = try_fil[:-4].split("_")
        if set(fil_comp) == set(accel_comp):
            match_comp = fil_comp
            matches.append(try_fil)

    if len(matches) == 0:
        raise AttributeError(
            f"No matches for {accelname} found in {fils_from_glob}\n"
            f"accelname components: {accel_comp}\n"
            f"components for last fil: {fil_comp}"
        )
    elif len(matches) > 1:
        raise AttributeError(f"more than one match found for {accelname}: {matches}")

    order_map = {}
    for i in range(len(match_comp)):
        order_map[i] = accel_comp.index(match_comp[i])

    return order_map


def get_folding_fil_fname(accelname, cdm, order_map):
    """
    Get the original (undownsampled) filterbank filename which was used to generate <accelname>

    accelname (str) = name of the ACCEL file, of form *_DM<dm>_ACCEL_<zmax>
    cdm (float) = accelname's corresponding coherent DM
                  can get from dm via
                  cdm = which_cdm(dm, config["coherent_dms"])
    order_map (dict) = dict of form {idx_in_fil: idx_in_accel} for reassembling the components of accelname
                       generated from a sample ACCEL filename and a list of available fil file with get_reassemble_order
    """
    accel_comp = get_accel_components(accelname, cdm)
    reassemble = []
    for i_fil in sorted(list(order_map.keys())):
        reassemble.append(accel_comp[order_map[i_fil]])
    return "_".join(reassemble) + ".fil"


def get_maskname(filname):
    return filname[:-4] + "_rfifind.mask"


def get_bin_limit(period, downsamp, tsamp):
    return ceil(period / tsamp / downsamp)


# adaptation of GBNCC code
# edits:
#    own functions to get fil filename and mask filename
#    get ignorechans from chime_psr
#    if number of bins per period is 24<b<200 don't set n
#    options based on bins per period rather than period
def get_folding_command(
    cand, config, reassemble_order, tsamp=40.96e-6, ignorechans_dict={}, outdir=""
):
    """
    cand = presto.sifting Candidate instance
    config = survey config
    reassemble_order = map from ACCEL filename components to fil filename components (from get_reassemble_order)
    tsamp = raw smpling time (not downsampled) of filterbank files
    ignorechans_dict = {fil_name: ignorechans} (not used if mask=False)
    outdir = directory in which to write folded files
    """
    # Folding rules are based on the facts that we want:
    #   1.  Between 24 and 200 bins in the profiles
    #   2.  For most candidates, we want to search length = 101 p/pd/DM cubes
    #       (The side of the cube is always 2*M*N+1 where M is the "factor",
    #       either -npfact (for p and pd) or -ndmfact, and N is the number of
    #       bins
    #       in the profile).  A search of 101^3 points is pretty fast.
    #   3.  For slow pulsars (where N=100 or 200), since we'll have to search
    #       many points, we'll use fewer intervals in time (-npart 30)
    #   4.  For the slowest pulsars, in order to avoid RFI, we'll
    #       not search in period-derivative.
    zmax = cand.filename.split("_")[-1]
    outfname = (
        cand.filename[: cand.filename.rfind("DM") - 1]
        + f"_P{cand.p*1000:.3f}_DM{cand.DM:.{dmprec}f}_Z{zmax}"
    )
    cdm = which_cdm(cand.DM, config["coherent_dms"])
    filname = get_folding_fil_fname(cand.filename, cdm, reassemble_order)

    prepfold_opts = {
        "f": cand.f,
        "dm": cand.DM,
        "o": os.path.join(outdir, outfname),
        "nsub": 128,
        "npart": 120,
        "pstep": 1,
        "pdstep": 2,
        "dmstep": 1,
        "noxwin": "",
    }
    mask = config["sift_fft"]["fold_options"].get("mask", True)
    clip = config["sift_fft"]["fold_options"].get("clip", True)

    if mask:
        prepfold_opts["mask"] = get_maskname(filname)

        if ignorechans_dict:
            ignore = ignorechans_dict[filname]
            if not ignore:
                print(
                    f"WARNING {filname} not found in ignorechans_dict\n{ignorechans_dict}"
                )
            else:
                prepfold_opts["ignorechan"] = ignore

    if not clip:
        prepfold_opts["noclip"] = ""

    # bin_limit = get_bin_limit(1 / cand.f, get_downsamp(cand.DM, config), tsamp)
    # don't donwsample cands, even if detected in downsampled file
    bin_limit = get_bin_limit(1 / cand.f, 1, tsamp)

    if bin_limit <= 24:
        prepfold_opts["n"] = 24
        prepfold_opts["npfact"] = 2
        prepfold_opts["ndmfact"] = 2
    elif bin_limit <= 50:
        prepfold_opts["npfact"] = 2
        prepfold_opts["ndmfact"] = 1
    elif bin_limit <= 100:
        prepfold_opts["npfact"] = 1
        prepfold_opts["ndmfact"] = 1
    else:
        prepfold_opts["npfact"] = 1
        prepfold_opts["ndmfact"] = 1
        prepfold_opts["nodmsearch"] = ""

    if bin_limit > 200:
        prepfold_opts["n"] = 200
        prepfold_opts["nopdsearch"] = ""
        prepfold_opts["npart"] = 60

    tmpopts = []
    for x, y in prepfold_opts.items():
        if y == "":
            tmpopts.append(f"-{x}")
        else:
            tmpopts.append(f"-{x} {y}")
    prepopts = " ".join(tmpopts)

    cmd = f"prepfold {prepopts} {filname}"
    return cmd


parser = argparse.ArgumentParser()
parser.add_argument(
    "-config",
    "--configfn",
    type=str,
    default=os.path.join(os.path.dirname(__file__), "psr_survey_config.yaml"),
    help="yaml file containing the survey parameters",
)

parser.add_argument(
    "--candnpz",
    help="""Expression to find .npz files containing candidates PLEASE INCLUDE '<zmax>' and it will be substituted out for the correct values
        e.g. if config file has plans for zmax=0 and zmax=400 and files are in cands_ACCEL_0_crosschecked.npz and cands_ACCEL_400_crosschecked.npz
        pass in 'cands_ACCEL_<zmax>_crosschecked.npz'""",
    default="cands_ACCEL_<zmax>_crosschecked.npz",
)

parser.add_argument(
    "--extra_zapchans_file",
    help="File containing user-defined channels to zap (in presto format aka in one line, separated by commas)",
)

parser.add_argument(
    "-o",
    "--outfile",
    help="Write prepfold commands to file",
)

args = parser.parse_args()

# get config
if not os.path.exists(args.configfn):
    raise AttributeError(f"Configuration file {args.configfn} does not exist")
with open(args.configfn, "r") as f:
    config = yaml.safe_load(f)


# set stuff from config
dmprec = config["dedisp_plan"]["dmprec"]
fold_opts = config["sift_fft"].get("fold_options", {})
sift_opts = config["sift_fft"].get("sift_options", {})
min_num_DMs = sift_opts.get("min_num_DMs", 2)
low_DM_cutoff = sift_opts.get("low_DM_cutoff", 2.0)

# used in get_reassemble_order
# banks on all ACCEL names ending in e.g. _DM200.84_ACCEL_200
# since that's what presto does, should be fine!
DMaccel_re = re.compile(f"_DM(\d+\.\d{{{dmprec}}})_ACCEL_\d+")

accelplans = config["fft"]["accelsearch"]
zmaxes = [accelplan["zmax"] for accelplan in config["fft"]["accelsearch"]]

candlists = []
zmaxes_fin = []
max_to_fold = fold_opts.get("max_to_fold", 20)
max_folds = []
for zmax in zmaxes:
    candlist_npz = f'{args.candnpz[:args.candnpz.find("<zmax>")]}{zmax}{args.candnpz[args.candnpz.find("<zmax>")+6:]}'
    candlist = sifting.Candlist.from_npz(candlist_npz)
    if candlist:
        candlists.append(candlist)
        zmaxes_fin.append(zmax)
        if isinstance(max_to_fold, dict):
            max_folds.append(max_to_fold.get(zmaxes_fin[0], 20))
        else:
            max_folds.append(20)
if not candlists:
    raise AttributeError("No Candlist's loaded")


raw_fil_files = glob.glob("*fdp.fil")
if not raw_fil_files:
    raise AttributeError("no *fdp.fil files found")

# get reassembe order for going from *__DM<dm>_ACCEL_<zmax> to the fil to be folded
sample_cand = candlists[0].cands[0]
reassemble_order = get_reassemble_order(
    sample_cand.filename,
    raw_fil_files,
    which_cdm(sample_cand.DM, config["coherent_dms"]),
)

# make an ignorechans dict
# otherwise was calling the subprocess inside get_folding_command every time
if fold_opts.get("mask", True):
    ignorechans_dict = {}
    if not raw_fil_files:
        raise AttributeError("ignorechans: No *.fil files found")
    for raw_fil in raw_fil_files:
        ignorechans_fname = f"{raw_fil[:-4]}_rfifind.ignorechans"
        with open(ignorechans_fname, "r") as fign:
            bad_chans = fign.read()
        if args.extra_zapchans_file is not None:
            with open(args.extra_zapchans_file, "r") as f:
                extra_chans = f.readlines()[0].strip()
            bad_chans += "," + extra_chans
        ignorechans_dict[raw_fil] = bad_chans

else:
    ignorechans_dict = {}


if (args.outfile is not None) and (os.path.exists(args.outfile)):
    print(f"Overwriting {args.outfile}")
    os.remove(args.outfile)

print(f"\nMaking prepfold commands")

to_prepfold_sigma = fold_opts.get("prepfold_sigma", 6.0)
for i in range(len(candlists)):
    prep_cmds = []
    outdirname = f"folded_cands_{zmaxes_fin[i]}"
    max_fold = max_folds[i]

    print(f"Working on zmax={zmaxes_fin[i]}")
    sigmas = np.array([cand.sigma for cand in candlists[i]])
    num_sig_over_thresh = (sigmas > to_prepfold_sigma).sum()
    print(
        f"{num_sig_over_thresh} candidates over threshold sigma ({to_prepfold_sigma})"
    )
    if num_sig_over_thresh > max_fold:
        print(f"The max of {max_fold} will be folded")

    cands_folded = 0
    os.makedirs(outdirname, exist_ok=True)
    for cand in candlists[i].cands:
        if cands_folded == max_fold:
            break
        elif cand.sigma > to_prepfold_sigma:
            prep_cmds.append(
                get_folding_command(
                    cand,
                    config,
                    reassemble_order,
                    ignorechans_dict=ignorechans_dict,
                    outdir=outdirname,
                )
            )
            cands_folded += 1
        else:
            break
    if args.outfile is not None:
        with open(args.outfile, "a+") as f:
            f.write("\n".join(prep_cmds)+"\n")
        print(f"Wrote {len(prep_cmds)} commands to {args.outfile}")
    else:
        print("\n".join(prep_cmds))


sys.exit(0)
