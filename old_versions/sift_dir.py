from __future__ import absolute_import
from builtins import map
import re
import glob
import time
import os, sys

# import presto.sifting as sifting
from presto_without_presto.sifting_edits import sifting_DMprec as sifting
from operator import itemgetter, attrgetter
import argparse
import yaml
import subprocess
import numpy as np
from math import ceil

# Adapted mainly from ACCEL_sift (updated to allow dm precision) and Ryan Lynch's GBNCC pipeline github (which I believe stems from a pipeline written by Kevin Stovall)
# the bits that are a giant mess are all me :)

def process_one_zmax(zmax, basename, dmstrs):
    global low_DM_cutoff, min_num_DMs
    t0 = time.perf_counter()
    print(f"\nProcessing zmax={zmax}")
    # glob for ACCEL files
    globaccel = basename + f"_DM*ACCEL_{zmax}"
    candfiles = glob.glob(globaccel)
    print(f"Have {len(candfiles)} candidate files out of {len(dmstrs)} expected DMs")
    # Read in all the candidates
    cands = sifting.read_candidates(candfiles)
    t1 = time.perf_counter()
    # Remove candidates that are duplicated in other ACCEL files
    if len(cands):
        cands = sifting.remove_duplicate_candidates(cands)
    t2 = time.perf_counter()
    if len(cands):
        cands = sifting.remove_DM_problems(cands, min_num_DMs, dmstrs, low_DM_cutoff)
    else:
        print(f"WARNING: no candidates from zmax={zmax}")
    t3 = time.perf_counter()
    # Remove candidates that are harmonically related to each other
    # Note:  this includes only a small set of harmonics
    if len(cands):
        cands = sifting.remove_harmonics(cands)
    t4 = time.perf_counter()
    cands.sort(key=attrgetter("sigma"), reverse=True)
    t5 = time.perf_counter()

    print(f"Total time for zmax={zmax}: {(t5-t0)/60} min")
    print(f"#\ttime for read: {(t1-t0)/60} min")
    print(f"#\ttime for duplicates: {(t2-t1)/60} min")
    print(f"#\ttime for DM probelms: {(t3-t2)/60} min")
    print(f"#\ttime for harmonics: {(t4-t3)/60} min\n")

    return cands


# from https://github.com/scottransom/presto/blob/61d187c10e1ab380f6253c4774e863410d418382/bin/single_pulse_search.py
# function cmp used to exist in python 2, doesn't in 3
def mycmp(a, b):
    """return 1 if a>b
    return -1 if a<b
    return 0 if a=b"""
    return int(a > b) - int(a < b)


# from someone's fork of an old version of presto https://searchcode.com/codesearch/view/65107048/
def cmp_sigma(self, other):
    retval = -mycmp(self.sigma, other.sigma)
    if retval == 0:
        return -mycmp(self.ipow_det, other.ipow_det)
    else:
        return retval


# from GBNCC
# edits:
#    cmp_sigma sort to newer attrgetter version
#    print statements -> py3
#    add verbosity
#    fixed IndexError when deleting candidates (removelists needed to be sorted)
def remove_crosslist_duplicate_candidates(candlist1, candlist2, verbosity=1):
    n1 = len(candlist1)
    n2 = len(candlist2)
    removelist1 = []
    removelist2 = []
    candlist2.sort(key=attrgetter("sigma"), reverse=True)
    candlist1.sort(key=attrgetter("sigma"), reverse=True)
    print("  Searching for crosslist dupes...")
    ii = 0
    while ii < n1:
        jj = 0
        while jj < n2:
            if np.fabs(candlist1.cands[ii].r - candlist2.cands[jj].r) < sifting.r_err:
                if cmp_sigma(candlist1.cands[ii], candlist2.cands[jj]) < 0:
                    if verbosity >= 2:
                        print(
                            "Crosslist remove from candlist 2, %f > %f, %d:%f~%f, %f,%f"
                            % (
                                candlist1.cands[ii].sigma,
                                candlist2.cands[jj].sigma,
                                jj,
                                candlist1.cands[ii].r,
                                candlist2.cands[jj].r,
                                candlist1.cands[ii].DM,
                                candlist2.cands[jj].DM,
                            )
                        )
                    if jj not in removelist2:
                        removelist2.append(jj)
                else:
                    if verbosity >= 2:
                        print(
                            "Crosslist remove from candlist 1, %f > %f, %d:%f~%f, %f,%f"
                            % (
                                candlist2.cands[jj].sigma,
                                candlist1.cands[ii].sigma,
                                ii,
                                candlist1.cands[ii].r,
                                candlist2.cands[jj].r,
                                candlist1.cands[ii].DM,
                                candlist2.cands[jj].DM,
                            )
                        )
                    if ii not in removelist1:
                        removelist1.append(ii)
            jj += 1
        ii += 1
    removelist1.sort()
    removelist2.sort()
    for ii in range(len(removelist2) - 1, -1, -1):
        if verbosity >= 2:
            print("Removing %d from candlist2" % removelist2[ii])
        del candlist2.cands[removelist2[ii]]
    for ii in range(len(removelist1) - 1, -1, -1):
        if verbosity >= 2:
            print("Removing %d from candlist1" % removelist1[ii])
        del candlist1.cands[removelist1[ii]]
    if verbosity >= 1:
        print(
            "Removed %d crosslist candidates\n" % (len(removelist1) + len(removelist2))
        )
        print(
            "Found %d candidates.  Sorting them by significance...\n"
            % (len(candlist1) + len(candlist2))
        )
    candlist1.sort(key=attrgetter("sigma"), reverse=True)
    candlist2.sort(key=attrgetter("sigma"), reverse=True)
    return candlist1, candlist2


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


def get_folding_fil_fname(dm, accel_fname, config, insert=""):
    """
    Going from something of the form
    SURVEYv0_point127_59592_pow_DM69.102_ACCEL_0
    to
    SURVEYv0_point127_DM34_59592_pow<insert>.fil
    or
    SURVEYv0_point127_DM34_59592_pow<insert>_t2.fil
    etc
    """
    cdm = which_cdm(dm, config["coherent_dms"])
    downsamp = get_downsamp(dm, config)
    if downsamp is None:
        raise AttributeError(f"downsampling factor not found for {dm}")
    splt = accel_fname.split("_")
    outname = f"{splt[0]}_{splt[1]}_DM{int(cdm)}_{splt[2]}_{splt[3]}{insert}"
    if downsamp > 1:
        outname += f"_t{downsamp}"
    outname += ".fil"
    return outname


def get_maskname(filname):
    return filname[: filname.rfind("pow") + 3] + "_rfifind.mask"


def get_bin_limit(period, downsamp, tsamp):
    return ceil(period / tsamp / downsamp)


# adaptation of GBNCC code
# edits:
#    own functions to get fil filename and mask filename
#    get ignorechans from chime_psr
#    if number of bins per period is 24<b<200 don't set n
#    options based on bins per period rather than period
def get_folding_command(
    cand, config, tsamp=40.96e-6, ignorechans_dict={}, outdir="", filnameappend=""
):
    """
    cand = presto.sifting Candidate instance
    config = survey config
    tsamp = raw smpling time (not downsampled) of filterbank files
    ignorechans_dict = {fil_name: ignorechans} (not used if mask=False)
    outdir = directory to write folded files to
    filnameappend = if the filterbank file to be folded isn't a straight stuff_pow.fil but instead a stuff_pow<filnameappend>.fil
        (e.g. with CHIME need to correct for dropped packets)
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
    filname = get_folding_fil_fname(cand.DM, cand.filename, config, insert=filnameappend)

    prepfold_opts = {
        "f": cand.f,
        "dm": cand.DM,
        "o": os.path.join(outdir, outfname),
        "nsub": 128,
        "npart": 120,
        "pstep": 1,
        "pdstep": 2,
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

    bin_limit = get_bin_limit(1 / cand.f, get_downsamp(cand.DM, config), tsamp)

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


# GBNCC
def timed_execute(cmd, run_cmd=1):
    """
    timed_execute(cmd):
        Execute the command 'cmd' after logging the command
            to STDOUT.  Return the wall-clock amount of time
            the command took to execute.
    """
    sys.stdout.write("\n" + cmd + "\n")
    sys.stdout.flush()
    start = time.time()
    if run_cmd:
        retcode = subprocess.call(cmd, shell=True)
    end = time.time()
    return end - start


parser = argparse.ArgumentParser()
parser.add_argument(
    "-config",
    "--configfn",
    type=str,
    default=os.path.join(os.path.dirname(__file__), "psr_survey_config.yaml"),
    help="yaml file containing the survey parameters",
)
parser.add_argument(
    "--infyaml",
    help="yaml file containing a list of all of the inf files used in the search",
    type=str,
)
parser.add_argument(
    "--outfile",
    help="Where to write sifted candidates",
    default="cands_ACCEL",
    type=str,
)
parser.add_argument(
    "--basename",
    help="basename to use for globs for ACCEL_<zmax> files etc",
    default="*",
    type=str,
)

parser.add_argument(
    "--pointing_dir",
    help="directory where filterbank files live for this pointing",
    default=".",
)

args = parser.parse_args()

# get config
if not os.path.exists(args.configfn):
    raise AttributeError(f"Configuration file {args.configfn} does not exist")
with open(args.configfn, "r") as f:
    config = yaml.safe_load(f)


# set stuff from config
dmprec = config["dedisp_plan"]["dmprec"]
sifting.dmprec = dmprec
sifting.DM_re = sifting.refresh_DM_re()
fold_opts = config["sift_fft"].get("fold_options", {})
sift_opts = config["sift_fft"].get("sift_options", {})
min_num_DMs = sift_opts.get("min_num_DMs", 2)
low_DM_cutoff = sift_opts.get("low_DM_cutoff", 2.0)
sifting.sigma_threshold = sift_opts.get("sigma_threshold", 6.0)
sifting.c_pow_threshold = sift_opts.get("c_pow_threshold", 100.0)
sifting.r_err = sift_opts.get("r_err", 1.1)
sifting.short_period = sift_opts.get("short_period", 0.0005)
sifting.long_period = sift_opts.get("long_period", 15.0)
sifting.harm_pow_cutoff = sift_opts.get("harm_pow_cutoff", 8.0)
sifting.dm_iqr_limit = sift_opts.get("dm_iqr_limit", 20.0)

sifting.known_birds_p = sift_opts.get("known_birds_p", [])
sifting.known_birds_f = sift_opts.get("known_birds_f", [])

# get inf filenames to get all dmstrs
# (if not candidates then no ACCEL_<zmax> file is written)
if args.infyaml is not None:
    with open(args.infyaml, "r") as f:
        inffiles = yaml.safe_load(f)
else:
    inffiles = glob.glob(args.basename + "_DM*.inf")

dmstrs = [x.split("DM")[-1].split(".inf")[0].split("_")[0] for x in inffiles]
dms = [float(dmstr) for dmstr in dmstrs]
dms.sort()
dmstrs = [f"{x:.{dmprec}f}" for x in dms]

accelplans = config["fft"]["accelsearch"]
zmaxes = [accelplan["zmax"] for accelplan in config["fft"]["accelsearch"]]

candlists = []
zmaxes_fin = []
for zmax in zmaxes:
    candlist = process_one_zmax(zmax, args.basename, dmstrs)
    if candlist:
        candlists.append(candlist)
        zmaxes_fin.append(zmax)


# exit early if don't have >2 candlists
if len(candlists) == 0:
    print("No candlists made")
    sys.exit(1)
elif len(candlists) > 2:
    print(
        f"{len(candlists)} candlists, not set up to cross-check more than 2, writing each to file"
    )
    for i in range(len(zmaxes_fin)):
        sifting.write_candlist(
            candlists[i], candfilenm=f"{args.outfile}_{zmaxes_fin[i]}"
        )
    sys.exit(0)

if len(candlists) == 1:
    print(f"1 candlist, writing to file {args.outfile}")

    sifting.write_candlist(candlists[0], candfilenm=f"{args.outfile}_{zmaxes_fin[0]}")
else:
    tt0 = time.perf_counter()
    candlists[0], candlists[1] = remove_crosslist_duplicate_candidates(
        candlists[0], candlists[1]
    )
    tt1 = time.perf_counter()
    print(f"Time to crosscheck: {(tt1-tt0)/60} min\n")
    sifting.write_candlist(
        candlists[0], candfilenm=f"{args.outfile}_{zmaxes_fin[0]}_crosschecked"
    )
    sifting.write_candlist(
        candlists[1], candfilenm=f"{args.outfile}_{zmaxes_fin[1]}_crosschecked"
    )

tt2 = time.perf_counter()
print("\nSetting up to fold candidates")
print(f"Changing directory to {args.pointing_dir}")

try:
    os.chdir(args.pointing_dir)
    raw_fil_files = glob.glob("*.fil")
    run_cmd = min(1, config['sift_fft']['fold_options'].get('run_fold', 1))
    # make an ignorechans dict
    # otherwise was calling the subprocess inside get_folding_command every time
    if fold_opts.get("mask", True):
        ignorechans_dict = {}
        if not raw_fil_files:
            raise AttributeError("ignorechans: No *.fil files found")
        for raw_fil in raw_fil_files:
            ignorechans_dict[raw_fil] = subprocess.check_output(
                f"get_bad_channel_list.py --fmt presto --type filterbank {raw_fil}",
                shell=True,
            ).decode("utf-8")[:-1]
    else:
        ignorechans_dict = {}
except FileNotFoundError:
    print(
        f"{args.pointing_dir} raised a FileNotFoundError."
    )
    print(
        f"prepfold commands won't be run but will be written to stdout (minus ignorechan)"
    )
    ignorechans_dict = {}
    run_cmd = 0

print(f"run_cmd = {run_cmd}")
if run_cmd:
    print("Will run prepfold commands")
else:
    print("Will print prepfold commands to stdout")

# get folding limits
max_to_fold = fold_opts.get("max_to_fold", 20)
if isinstance(max_to_fold, dict):
    max_lo_cands_to_fold = max_to_fold.get(zmaxes_fin[0], 20)
    max_hi_cands_to_fold = max_to_fold.get(zmaxes_fin[1], 20)
else:
    max_lo_cands_to_fold = max_to_fold
    max_hi_cands_to_fold = max_to_fold
tt3 = time.perf_counter()


to_prepfold_sigma = fold_opts.get("prepfold_sigma", 6.0)
print(f"\nFolding candidates")
# from GBNCC (added info print statements)
# Fold the best candidates
sigmas = np.array([cand.sigma for cand in candlists[0]])
num_sig_over_thresh = (sigmas > to_prepfold_sigma).sum()
print(
    f"{num_sig_over_thresh} candidates over threshold sigma ({to_prepfold_sigma})\nA max of {max_lo_cands_to_fold} will be folded"
)
cands_folded = 0
folding_time = 0
outdirname = f"folded_cands_{zmaxes_fin[0]}"
os.makedirs(outdirname, exist_ok=True)
for cand in candlists[0].cands:
    if cands_folded == max_lo_cands_to_fold:
        break
    elif cand.sigma > to_prepfold_sigma:
        folding_time += timed_execute(
            get_folding_command(
                cand,
                config,
                ignorechans_dict=ignorechans_dict,
                outdir=outdirname,
                filnameappend="_DM0.000",
            ),
            run_cmd=run_cmd,
        )
        cands_folded += 1
    else:
        break
if len(candlists) == 2:
    outdirname = f"folded_cands_{zmaxes_fin[1]}"
    os.makedirs(outdirname, exist_ok=True)
    sigmas = np.array([cand.sigma for cand in candlists[1]])
    num_sig_over_thresh = (sigmas > to_prepfold_sigma).sum()
    print(
        f"{num_sig_over_thresh} candidates over threshold sigma ({to_prepfold_sigma})\nA max of {max_hi_cands_to_fold} will be folded"
    )
    cands_folded = 0
    for cand in candlists[1].cands:
        if cands_folded == max_hi_cands_to_fold:
            break
        elif cand.sigma > to_prepfold_sigma:
            folding_time += timed_execute(
                get_folding_command(
                    cand,
                    config,
                    ignorechans_dict=ignorechans_dict,
                    outdir=outdirname,
                    filnameappend="_DM0.000",
                ),
                run_cmd=run_cmd,
            )
            cands_folded += 1
        else:
            break

tt4 = time.perf_counter()
print(
    f"\n Folding complete. Folded {cands_folded} in {(tt4-tt2)/60} min\n"
    f"(Sum wallclock time for indivifual folds was {folding_time/60} min)"
)
sys.exit(0)
