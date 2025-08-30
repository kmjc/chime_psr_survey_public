#### modules used
import os
import sys
import logging
import yaml
import copy
import glob
import time
from math import floor, ceil, log2
from matplotlib import pyplot as plt
import numpy as np
import argparse
from operator import attrgetter

# assumes path to pulsar_code_bits_and_pieces has been added
from chunk_dedisperse import inverse_DM_delay
from presto_without_presto.sifting_edits.sifting_DMprec_consolidatedcands import Candlist
from presto_without_presto import sigproc
from sigproc_utils import get_lowest_freq_channel
from presto_without_presto.sifting_edits import (
    sifting_DMprec_consolidatedcands as sifting,
)
from presto_without_presto import infodata as pi

# presto required
import presto.presto as pp

# assumes path to chime_psr_survey_pipeline has been added
from utils import (
    parse_time_str,
    time_to_sbatch_str,
    sbatch_preamble_most_from_config,
    sbatch_modules_env_from_specific_config,
    string_commands_together,
    get_coherent_DM_from_fil_name,
)
from finish_bash_maker import write_finish_sbatch
import pipeline

# don't need this as importing pipeline which dumps jods, submitted_jobs and then does the same
# this is from pulsar_code_bits_and_pieces
#from gen_utils import handle_exception
# catch uncaught exceptions and put them in log too
#sys.excepthook = handle_exception


# Adapted mainly from ACCEL_sift (updated to allow dm precision) and Ryan Lynch's GBNCC pipeline github (which I believe stems from a pipeline written by Kevin Stovall)
# the bits that are a giant mess are all me :)
# messed with it again to allow for new farm setup
# WARNING: save_raw=True may hit memory errors for many detections
def process_candidates_from_glob(accel_glob, dmstrs, amalgamated=True, save_raw=False):
    global low_DM_cutoff, min_num_DMs
    t0 = time.perf_counter()
    logging.info(f"\nProcessing files matching {accel_glob}")
    accel_glob_base = accel_glob[accel_glob.rfind("ACCEL"):-2]
    # glob for ACCEL files
    candfiles = glob.glob(accel_glob)
    logging.info(f"Have {len(candfiles)} candidate files")
    if len(candfiles) == 0:
        logging.info("Exiting")
        sys.exit(1)
    # Read in all the candidates
    prelim_reject = not save_raw
    if amalgamated:
        cands = sifting.read_candidates_amalgamated(candfiles, track=True, prelim_reject=prelim_reject)
    else:
        cands = sifting.read_candidates(candfiles, track=True, prelim_reject=prelim_reject)

    if save_raw:
        logging.info("Saving raw candidates and hits")
        cands.to_npy_basic(f"raw_cands_{accel_glob_base}.npy")
        cands.to_npy_basic(f"raw_cands_plushits_{accel_glob_base}.npy", include_hits=True)

        logging.info("Running default rejection")
        cands.default_rejection()

    t1 = time.perf_counter()
    # Remove candidates that are duplicated in other ACCEL files
    if len(cands):
        cands = sifting.remove_duplicate_candidates(cands)
        logging.info(f"Now have {len(cands)} cands")
    t2 = time.perf_counter()
    if len(cands):
        cands = sifting.remove_DM_problems(cands, min_num_DMs, dmstrs, low_DM_cutoff)
        logging.info(f"Now have {len(cands)} cands")
    else:
        logging.warning(f"WARNING: no candidates")
    t3 = time.perf_counter()
    # Remove candidates that are harmonically related to each other
    # Note:  this includes only a small set of harmonics
    if len(cands):
        cands = sifting.remove_harmonics(cands)
    t4 = time.perf_counter()
    cands.sort(key=attrgetter("sigma"), reverse=True)
    t5 = time.perf_counter()
    logging.info(f"Now have {len(cands)} cands")

    logging.info(f"Total time for {accel_glob}: {(t5-t0)/60} min")
    logging.info(f"#\ttime for read: {(t1-t0)/60} min")
    logging.info(f"#\ttime for duplicates: {(t2-t1)/60} min")
    logging.info(f"#\ttime for DM probelms: {(t3-t2)/60} min")
    logging.info(f"#\ttime for harmonics: {(t4-t3)/60} min\n")

    logging.info("Plotting")
    fig = cands.plot_rejects()
    fig.savefig(f"rejects_{accel_glob_base}.png")
    plt.close(fig)
    fig = cands.plot_goodcands()
    fig.savefig(f"goodcands_{accel_glob_base}.png")
    plt.close(fig)
    logging.info(f"Saved plot to rejects_{accel_glob_base}.png, goodcands_{accel_glob_base}.png")

    logging.info("SUMMARY:")
    cands.print_cand_summary()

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
    
####################### copied from presto's simple_zapbirds.py ########################
scopes = {"gbt": "GB", "arecibo": "AO", "vla": "VL", "parkes": "PK",
    "jodrell": "JB", "gb43m": "G1", "gb 140ft": "G1", "nrao20": "G1",
    "nancay": "NC", "effelsberg": "EF", "srt": "SR", "fast": "FA",
    "wsrt": "WT", "gmrt": "GM", "chime": "CH", "lofar": "LF",
    "lwa": "LW", "mwa": "MW", "meerkat": "MK", "ata": "AT",
    "k7": "K7", "geocenter": "0 "}

def read_birds(birdsname):
    logging.info(f"Reading the birds from '{birdsname}'")
    with open(birdsname, "r") as bfile:
        return bfile.readlines()

def mod_get_baryv(ra, dec, mjd, T, obs="PK", bary=True):
    """
    mod_get_baryv(ra, dec, mjd, T, obs="PK", bary=True):
      Determine the average barycentric velocity towards 'ra', 'dec'
      during an observation from 'obs'.  The RA and DEC are in the
      standard string format (i.e. 'hh:mm:ss.ssss' and 'dd:mm:ss.ssss').
      'T' is in sec and 'mjd' is (of course) in MJD.  The obs variable
      is the standard two character string from TEMPO:  PK, GB, AO, GM, JB, ...
      If bary is true, we will need to back out the topocentric times
    """
    if bary:
        tts = np.linspace(mjd, mjd + T / 86400.0, 200)
    else:
        tts = np.linspace(mjd - 500.0 /86400.0,
                          mjd + (T + 500) / 86400.0, 200)
    nn = len(tts)
    bts = np.zeros(nn, dtype=np.float64)
    vel = np.zeros(nn, dtype=np.float64)
    pp.barycenter(tts, bts, vel, ra, dec, obs, "DE421")
    if bary:
        ind0 = np.fabs(tts - mjd).argmin()
        ind1 = np.fabs(tts - (mjd + T / 86400.0)).argmin()
        # newtts = tts - (bts - tts)
        return vel[ind0:ind1].mean()
    else:
        return vel.mean()

def process_birds(birdlines, T, baryv, info):
    psrs = 0
    freqs = 0
    trains = 0
    birds = []
    # PSRs get 40 bins minimum zapped (overkill for most,
    # but required for the _really_ bright ones
    min_psr_width = 40.0 / T
    for line in birdlines:
        bary = 0
        baryfact = 1.0
        line = line[:-1]
        if (len(line)<=3 or line[0]=='#'):
            continue
        elif (line[0]=='P'):
            (tmp, psrname, numharm) = line.split()
            numharm = int(numharm)
            psr = pp.psrepoch(psrname, info.epoch)
            if (psr.orb.p):
                (minv, maxv) = pp.binary_velocity(T, psr.orb)
            psrs += 1
            for harm in range(1, numharm+1):
                if (psr.orb.p):
                    midv = 0.5 * (maxv + minv)
                    midf = (1.0 + midv) * psr.f * harm
                    width = (maxv - minv) * psr.f * harm
                    if (0.1 * width < min_psr_width):
                        width = width + min_psr_width
                    else:
                        width = width * 1.1
                else:
                    midf = psr.f * harm
                    width = min_psr_width
                if info.bary==0:
                    midf /= (1.0 + baryv)
                birds.append((midf, width))
        else:
            words = line.split()
            increase_width = 0
            bary = 0
            if (len(words) >= 3):
                freq = float(words[0])
                width = float(words[1])
                numharm = int(words[2])
                if (len(words) >= 4):
                    increase_width = int(words[3])
                    if (len(words) >= 5):
                        bary = int(words[4])
                        if info.bary:
                            baryfact = 1.0 if bary else (1.0 + baryv)
                        else:
                            baryfact = (1.0 + baryv) if bary else 1.0
                trains += 1
                if (increase_width):
                    for harm in range(1, numharm+1):
                        birds.append((freq * harm * baryfact, width * harm))
                else:
                    for harm in range(1, numharm+1):
                        birds.append((freq * harm * baryfact, width))
            else:
                freqs += 1
                birds.append((float(words[0]), float(words[1])))
    logging.info("  Read %d freqs, %d pulsars, and %d harmonic series." % \
          (freqs, psrs, trains))
    logging.info("  Total number of birdies = %d" % (len(birds))) 
    return sorted(birds)

########################################################################################

# from GBNCC
# edits:
#    cmp_sigma sort to newer attrgetter version
#    print statements -> py3
#    add verbosity
#    fixed IndexError when deleting candidates (removelists needed to be sorted)
#    removed verbosity
#    changed to logging
def remove_crosslist_duplicate_candidates(candlist1, candlist2):
    n1 = len(candlist1)
    n2 = len(candlist2)
    removelist1 = []
    removelist2 = []
    candlist2.sort(key=attrgetter("sigma"), reverse=True)
    candlist1.sort(key=attrgetter("sigma"), reverse=True)
    logging.info("  Searching for crosslist dupes...")
    ii = 0
    while ii < n1:
        jj = 0
        while jj < n2:
            if np.fabs(candlist1.cands[ii].r - candlist2.cands[jj].r) < sifting.r_err:
                if cmp_sigma(candlist1.cands[ii], candlist2.cands[jj]) < 0:
                    logging.debug(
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
                    logging.debug(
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
        logging.debug("Removing %d from candlist2" % removelist2[ii])
        del candlist2.cands[removelist2[ii]]
    for ii in range(len(removelist1) - 1, -1, -1):
        logging.debug("Removing %d from candlist1" % removelist1[ii])
        del candlist1.cands[removelist1[ii]]
    logging.info(
            "Removed %d crosslist candidates\n" % (len(removelist1) + len(removelist2))
        )
    logging.info(
            "Found %d candidates.  Sorting them by significance...\n"
            % (len(candlist1) + len(candlist2))
        )
    candlist1.sort(key=attrgetter("sigma"), reverse=True)
    candlist2.sort(key=attrgetter("sigma"), reverse=True)
    return candlist1, candlist2

def which_cdm(dm, cdms):
    """Get closest cdm to a particular dm"""
    if len(cdms) == 1:
        return cdms[0]
    cdms_arr = np.array(cdms)
    return cdms[np.argmin(abs(cdms_arr - dm))]

############
# Thinned down version of this from prepfold_options_visualization.ipynb 
# without all of the plotting functions
# leaving out tsamp
# then added a bunch of stuff for get_prepfold_opts_dict
def replace_None(lst, default):
    return [x if x is not None else default for x in lst ]

class PrepfoldOptConfig:
    def _process_noxsearch(self, noxsearches, nsections):
        if noxsearches is None:
            return [0]*nsections
        else:
            return [int(x) for x in noxsearches]

    def _process_values(self, values, default):
        if values is None:
            return replace_None([None]*self.nsections, default)
        elif isinstance(values, int):
            return [values]*self.nsections
        else:
            return replace_None(values, default)

    def __init__(self, survey, transitions, ns, npfacts, ndmfacts, psteps, pdsteps, dmsteps, nparts, nopdsearch=None, nodmsearch=None, nosearch=None, tsamp=None):
        self.survey = survey
        self.transitions = list(transitions)  # periods, in seconds
        self.nsections = len(transitions) + 1
        self.ns = self._process_values(ns, None)
        # the default values here are the prepfold defaults
        self.npfacts = self._process_values(npfacts, 2)
        self.ndmfacts = self._process_values(ndmfacts, 3)
        self.psteps = self._process_values(psteps, 2)
        self.pdsteps = self._process_values(pdsteps, 4)
        self.dmsteps = self._process_values(dmsteps, 2)
        self.nparts = self._process_values(nparts, 64)
        #
        self.nopdsearch = self._process_noxsearch(nopdsearch, len(self.transitions)+1)
        self.nodmsearch = self._process_noxsearch(nodmsearch, len(self.transitions)+1)
        self.nosearch = self._process_noxsearch(nosearch, len(self.transitions)+1)

    def get_index(self, candidate_f):
        """Get index corresponding to freq candidate_f Hz"""
        p = 1/candidate_f
        if p >= self.transitions[-1]:
            i = self.nsections - 1
        else:
            for i in range(0,self.nsections - 1):
                if p < self.transitions[i]:
                    break
        return i

    def get_opts_dict(self, candidate_f):
        """Get prepfold options for candidates at freq candidate_f Hz.
        For use with other functions in this class"""
        i = self.get_index(candidate_f)

        opts = dict(
            n=self.ns[i],
            npfact=self.npfacts[i],
            ndmfact=self.ndmfacts[i],
            pstep=self.psteps[i],
            pdstep=self.pdsteps[i],
            dmstep=self.dmsteps[i],
            npart=self.nparts[i],
            nopdsearch=self.nopdsearch[i],
            npdmsearch=self.nodmsearch[i],
            npsearch=self.nosearch[i],
        )
        return opts

    def get_prepfold_opts_dict(self, candidate_f, fmin=None, ddm_lim=None, ddm_lower_lim=None, obslength=None, tsamp=None, maxnbins=1024, mindmrange=2, min_n=None):
        """For use with functions outside this class.
        Main difference is e.g. here if nodmsearch there will be an entry like
        "nodmsearch": ""
        and if not nopdsearch, then that won't be a key in the dict

        whereas get_opts_dict would have
        "nodmsearch": 1,
        "nopdsearch": 0,

        Other difference: Writing something in so can adjust npart
                          And dmstep / nodmsearch
                          And dmrange

        # parameters for the dDM adjustment
        # only runs if ddm_lim and fmin are not None, and nodmserach isn't already set
        ddm_lim: (must pass in fmin,tsamp for this to work) if the smallest dDM possible is > ddm_lim, add -nodmsearch flag
        fmin: the central frequency of the lower frequency channel in the band
        tsamp: (in s) sampling time. This is essential if dont't set n otherwise
        nbins: If need to adjust n to make dDM smaller, this sets the max value for n

        # parameters for the npart adjustment
        obslength: (in s) if pass in, adjust npart (if necessary) for long period pulsars
        
        # parameters for dmrange adjustment
        mindmrange: the minimum dm range to be searched is +- mindmrange
        requires fmin.
        requires tsamp if n is not set

        """
        i = self.get_index(candidate_f)
        opts_dict = dict(
            npfact=self.npfacts[i],
            ndmfact=self.ndmfacts[i],
            pstep=self.psteps[i],
            pdstep=self.pdsteps[i],
            dmstep=self.dmsteps[i],
            npart=self.nparts[i],
        )
        if self.ns[i] is not None:
            opts_dict["n"] = self.ns[i]
        elif tsamp is not None:
            opts_dict["n"] = self.get_n(candidate_f, tsamp=tsamp)
        if self.nopdsearch[i]:
            opts_dict["nopdsearch"] = ""
        if self.nodmsearch[i]:
            opts_dict["nodmsearch"] = ""
        if self.nosearch[i]:
            opts_dict["nosearch"] = ""

        # hack to let me specify minimum n for ffa followup
        if min_n is not None:
            if opts_dict['n'] < min_n:
                logging.info(f'Default n ({opts_dict["n"]}) less than minimum n specified ({min_n}); changing n to {min_n}')
                opts_dict['n'] = min_n

        # do I want to do all these steps in here? Or make it a separate function?
        # check number of periods per subint and automatically adjust if necessary
        if obslength is not None:
            if obslength < 5 / candidate_f:
                logging.warning("Less than 5 periods fit in the whole observation. Folding probably won't be helpful. Setting npart to 1")
                opts_dict["npart"] = 1
            elif obslength/opts_dict["npart"] < 5/candidate_f:
                logging.warning(f"Time per folding subint ({obslength/opts_dict['npart']} s) is less than prepfold's warning threshold 5*p ({5/candidate_f} s)")
                opts_dict['npart'] = floor(obslength*candidate_f/5)
                logging.info(f"Changed npart to {opts_dict['npart']} ({obslength*candidate_f/opts_dict['npart']:.3f} periods per subint)")

        # dDM adjustment
        if (fmin is not None) and (ddm_lim is not None) and ("nodmsearch" not in opts_dict):
            logging.info(f"Checking if dDM requires adjustments to be < {ddm_lim}")
            # problem here is that n could be None
            opts_dict_og = copy.deepcopy(opts_dict)
            ddm_og = self.get_ddm(candidate_f, fmin, tsamp)
            p = 1/candidate_f
            logging.info(f"dDM is {inverse_DM_delay(opts_dict['dmstep']*p/opts_dict['n'], fmin)}")

            loop_criteria = inverse_DM_delay(opts_dict["dmstep"]*p/opts_dict["n"], fmin)
            while  loop_criteria > ddm_lim:
                # decrease dmstep first
                if opts_dict["dmstep"] > 1:
                    opts_dict["dmstep"] -= 1
                    loop_criteria = inverse_DM_delay(opts_dict["dmstep"]*p/opts_dict["n"], fmin)
                    continue

                # increase n up to a certain limit
                if opts_dict["n"] < maxnbins:
                    opts_dict["n"] += 1
                    loop_criteria = inverse_DM_delay(opts_dict["dmstep"]*p/opts_dict["n"], fmin)
                    continue

                # if all else fails don't search in dm
                # in which case revert other options back to save on processing time
                opts_dict["nodmsearch"] = ""
                logging.info(f"dDM cannot be adjusted to under {ddm_lim}. Adding nodmsearch flag")
                logging.debug(f"Reached limit of dmstep={opts_dict['dmstep']} and n={opts_dict['n']} while adjusting dDM")
                opts_dict["n"] = opts_dict_og["n"]
                opts_dict["dmstep"] = opts_dict_og["dmstep"]
                loop_criteria = ddm_lim - 1

            if inverse_DM_delay(opts_dict["dmstep"]*p/opts_dict["n"], fmin) != ddm_og:
                if opts_dict["dmstep"] != opts_dict_og["dmstep"]:
                    logging.info(f"Adjusted dmstep from {opts_dict_og['dmstep']} to {opts_dict['dmstep']}")
                if opts_dict['n'] != opts_dict_og['n']:
                    logging.info(f"Adjusted n (number of bins) from {opts_dict_og['n']} to {opts_dict['n']}")
                    # adjust pstep and pdstep too if necessary (otherwise as increase n also increase number of p/pd trials)
                    nfac = opts_dict["n"] / opts_dict_og["n"]
                    opts_dict["pdstep"] = floor(nfac*opts_dict["pdstep"])
                    opts_dict["pstep"] = floor(nfac*opts_dict["pstep"])
                    if (opts_dict["pstep"] != opts_dict_og["pstep"]) or (opts_dict["pdstep"] != opts_dict_og["pdstep"]):
                        logging.info(f"As adjusted n by a factor of {nfac:.2f}, adjusting pstep from {opts_dict_og['pstep']} to {opts_dict['pstep']} pdstep from {opts_dict_og['pdstep']} to {opts_dict['pdstep']}")

                logging.info(f"dDM has been adjusted to {inverse_DM_delay(opts_dict['dmstep']*p/opts_dict['n'], fmin)}")

        # adjust dmstep up if dm resolution too fine
        if (fmin is not None) and (ddm_lower_lim is not None) and ("nodmsearch" not in opts_dict):
            ddm = inverse_DM_delay(opts_dict["dmstep"]*p/opts_dict["n"], fmin)
            if ddm < ddm_lower_lim:
                ddm_min = inverse_DM_delay(p/opts_dict["n"], fmin)
                dmstep = floor(ddm_lower_lim/ddm_min)
                opts_dict['dmstep'] = dmstep
                logging.info(f"dDM belo minimum limit {ddm_lower_lim}; adjusted dmstep from {opts_dict_og['dmstep']} to {dmstep}")

        # dmrange adjustment
        if (mindmrange is not None) and (fmin is not None):
            opts_dict_og = copy.deepcopy(opts_dict)
            p = 1/candidate_f
            #ddm = inverse_DM_delay(opts_dict["dmstep"]*p/opts_dict["n"], fmin)
            ddm = inverse_DM_delay(p/opts_dict["n"], fmin)
            dmrange = opts_dict["ndmfact"] * opts_dict["n"] * ddm
            if dmrange < mindmrange:
                opts_dict["ndmfact"] = ceil(mindmrange / ddm / opts_dict["n"])
                dmrange = opts_dict["ndmfact"] * opts_dict["n"] * ddm
                logging.info(f"Adjusted ndmfact from {opts_dict_og['ndmfact']} to {opts_dict['ndmfact']}. Dm range is now +- {dmrange:.5f} (mindmrange = {mindmrange})")

        return opts_dict

    def get_n(self, candidate_f, tsamp=None):
        opts = self.get_opts_dict(candidate_f)
        p = 1 / candidate_f
        n = opts['n']
        if n is None:
            if tsamp is None:
                raise RuntimeError(f"n is not set for candidate with period {p} s, pass in tsamp (s) and it will be calculated")
            # approx
            n = floor(p/tsamp + 0.5)
        return n

    def get_n_pstep(self, candidate_f, tsamp=None):
        opts = self.get_opts_dict(candidate_f)
        n = self.get_n(candidate_f, tsamp=tsamp)
        return n/opts['pstep']

    def get_ddm(self, candidate_f, fmin, tsamp=None):
        """
        fmin is the central frequency of the lower frequency channel in the band
        """
        opts = self.get_opts_dict(candidate_f)
        p = 1 / candidate_f
        n = self.get_n(candidate_f, tsamp=tsamp)

        return inverse_DM_delay(opts['dmstep']*p/n, fmin)

    def get_ddm_min(self, candidate_f, fmin, tsamp=None):
        """
        fmin is the central frequency of the lower frequency channel in the band
        """
        opts = self.get_opts_dict(candidate_f)
        p = 1 / candidate_f
        n = self.get_n(candidate_f, tsamp=tsamp)

        return inverse_DM_delay(p/n, fmin)

    def get_periods_per_subint(self, candidate_f, obslength):
        """obslength is the length of the observation in seconds"""
        if obslength is None:
            return None
        opts = self.get_oopts_dict(candidate_f)
        p = 1 / candidate_f
        return obslength / opts['npart'] / p

## define some schemes
init_dict = dict(
    survey="PALFA",
    #tsamp=64E-6,
    transitions = [0.002,0.05,0.5],
    ns = [24,50,100,200],
    npfacts = [2,2,1,1],
    ndmfacts = [2,1,1,1],
    psteps = [None, 1, 1, 1],
    pdsteps = [None, 2, 2, 2],
    dmsteps = [3, 3, 1, 1],
    nparts = [50,40,30,30],
    nopdsearch = [0,0,0,1],
    nodmsearch = [0,0,0,0],
    nosearch = None,
)
prepfoldscheme_palfa = PrepfoldOptConfig(**init_dict)  # same as gbncc (excpet tsamp)

# palfa but with different npart
init_dict = dict(
    survey="PALFA_tweak",
    #tsamp=64E-6,
    transitions = [0.002,0.05,0.5],
    ns = [24,50,100,200],
    npfacts = [2,2,1,1],
    ndmfacts = [2,1,1,1],
    psteps = [None, 1, 1, 1],
    pdsteps = [None, 2, 2, 2],
    dmsteps = [3, 3, 1, 1],
    nparts = [100,80,60,60],  # palfa x 2
    nopdsearch = [0,0,0,1],
    nodmsearch = [0,0,0,0],
    nosearch = None,
)
prepfoldscheme_palfa_tweak = PrepfoldOptConfig(**init_dict)


# NB with MWA searches dm pars are adjusted
# https://github.com/NickSwainston/mwa_search/blob/87e6a7a42ada5a2be37291ea8e25a3c61dee8fc3/main.nf
init_dict = dict(
    survey="MWA_nf",
    #tsamp=100E-6,
    transitions = [0.01],
    ns = [50,100],
    npfacts = [2,1],
    ndmfacts = None,
    psteps = 1,
    pdsteps = 2,
    dmsteps = [3,1],
    nparts= [40,120],
    nopdsearch = None,
    nodmsearch = None,
    nosearch = None,
)
# major difference between this and palfa is the ndmfacts (prepfold default is 3)

prepfoldscheme_mwa_nf = PrepfoldOptConfig(**init_dict)

# https://github.com/NickSwainston/mwa_search/blob/87e6a7a42ada5a2be37291ea8e25a3c61dee8fc3/dpp/helper_prepfold.py#L158
init_dict = dict(
    survey="MWA_helper_prepfold",
    #tsamp=100E-6,
    transitions = [100E-6*100, 100E-6*300],
    ns = [50,100,300],
    npfacts = [4,4,1],
    ndmfacts = [3,3,1],
    psteps = 1,
    pdsteps = 2,
    dmsteps = 1,
    nparts = 120,
    nopdsearch = [0,0,1],
    nodmsearch = None,
    nosearch = None,
)
# . . . I think?
# they also have a thing about if ANTF_P < 0.05 npfact=4,ndmfact=3,dmstep=3,npart=40
prepfoldscheme_mwa_helper = PrepfoldOptConfig(**init_dict)

# this was my original
init_dict = dict(
    survey="sift_farm",
    #tsamp=40.96E-6,
    transitions = [40.96E-6*24, 40.96E-6*50, 40.96E-6*100, 40.96E-6*200],
    ns = [24,None,None,None, 200],
    npfacts = [2,2,1,1,1],
    ndmfacts = [2,1,1,1,1],
    psteps = 1,
    pdsteps = 2,
    dmsteps = 1,
    nparts=[120,120,120,60],
    nopdsearch = [0,0,0,0,1],
    nodmsearch = [0,0,0,1,1],
    nosearch = None,
)
prepfoldscheme_sift_farm_og = PrepfoldOptConfig(**init_dict)

prepfoldscheme_dict = dict(
        palfa=prepfoldscheme_palfa,
        palfa_tweak=prepfoldscheme_palfa_tweak,
        mwa_nf=prepfoldscheme_mwa_nf,
        mwa_helper=prepfoldscheme_mwa_helper,
        sift_farm_og=prepfoldscheme_sift_farm_og,
)



############

def accelsearch_to_prepfold_ffd(cand):
    """
    Go from accelsearch candidate to f, fd, fdd parameters
    fdd will currently always be 0 as w is not stored in a Candidate
    """
    # extrapolated from short_stuff in gotocand.py in presto/bin
    w = getattr(cand, "w", 0) # this is wrong, but not doing a jerk search so whatever
    z = getattr(cand, "z", 0)
    r = getattr(cand, "r", 0)
    # go from average (accelsearch) to start (prepfold)
    r0 = r - z/2 + w/12
    z0 = z - w/2
    #
    fdd = w / cand.T**3
    fd = z0 / cand.T**2
    f = r0 / cand.T
    #
    return f, fd, fdd

def accelsearch_to_pulsarx_ffd(cand, obslength=None):
    """
    See caveat about fdd in accelsearch_to_prepfold_ffd

    If obslength==None it uses cand.T for the time
    This will be a little off since the dat files are shorter than the filterbank
    obslength must be in seconds
    """
    # Going from average (accelsearch) to start (prepfold) to middle (pulsarx)
    start_f, start_fd, fdd = accelsearch_to_prepfold_ffd(cand)

    if obslength is None:
        obslength = cand.T

    f, fd, fdd = prepfold_to_pulsarx_ffdfdd(obslength, start_f, start_fd, fdd)

    return f, fd, fdd

def prepfold_to_pulsarx_ffdfdd(obslength, f_start, fd_start=0.0, fdd=0.0):
    """Convert prepfold f,fd,fdd (referenced to the start of the obs)
    To pulsarx f,fd,fdd (referenced to middle of obs)

    Args:
        obslength (float): Length of observation in seconds
        f_start (float): prepfold f
        fd_start (float, optional): prepfold fd. Defaults to 0.
        fdd (float, optional): prepfold fdd. Defaults to 0.

    Returns:
        f, fd, fdd
    """
    t = obslength / 2
    fd = fd_start + fdd * t
    f = f_start + fd_start * t + fdd * t**2 / 2
    return f, fd, fdd

def pulsarx_to_prepfold_ffdfdd(obslength, f_mid, fd_mid=0.0, fdd=0.0):
    """Convert pulsarx f,fd,fdd (referenced to middle of obs)
    To prepfold f,fd,fdd (referenced to the start of the obs)

    Args:
        obslength (float): Length of observation in seconds
        f_mid (float): pulsarx f
        fd_mid (float, optional): pulsarx fd. Defaults to 0.
        fdd (float, optional): pulsarx fdd. Defaults to 0.

    Returns:
        f, fd, fdd
    """
    t = obslength / 2
    fd = fd_mid - fdd * t
    f = f_mid - fd_mid * t + fdd * t**2 / 2

    return f, fd, fdd

def get_pulsarx_opts(cand, idx, obslength=None):
    pulsarx_opts = dict(
        id=idx,
        dm=cand.DM,
        snr=cand.snr
    )
    f, fd, fdd = accelsearch_to_pulsarx_ffd(cand, obslength=obslength)
    pulsarx_opts["f"] = f
    pulsarx_opts["fd"] = fd
    pulsarx_opts["fdd"] = fdd

    return pulsarx_opts

def pulsarx_line_from_opts(pulsarx_opts):
    idx = pulsarx_opts["id"]
    dm = pulsarx_opts["dm"]
    f = pulsarx_opts["f"]
    fd = pulsarx_opts["fd"]
    fdd = pulsarx_opts["fdd"]
    snr = pulsarx_opts["snr"]
    return f"{idx}\t{dm}\t{fdd}\t{f}\t{fd}\t{snr}"

def pulsarx_line_from_cand(cand, idx, obslength=None):
    pulsarx_opts = get_pulsarx_opts(cand, idx, obslength=obslength)
    pulsarx_line = pulsarx_line_from_opts(pulsarx_opts)
    return pulsarx_line

def get_prepfold_foldopts(cand, scheme="palfa", fmin=None, ddm_lim=None, ddm_lower_lim=None, obslength=None, tsamp=None, maxnbins=1024, mindmrange=2, min_n=None):
    global prepfoldscheme_dict
    prepfoldscheme = prepfoldscheme_dict[scheme.lower()]

    f, fd, fdd = accelsearch_to_prepfold_ffd(cand)
    logging.info(f"Getting prepfold options for candidate f={cand.f:.3f} Hz\tDM={cand.DM:.3f}\tP={1000/cand.f:.2f}ms")
    prepfold_foldopts = prepfoldscheme.get_prepfold_opts_dict(f, fmin=fmin, ddm_lim=ddm_lim, ddm_lower_lim=ddm_lower_lim, obslength=obslength, tsamp=tsamp, maxnbins=maxnbins, mindmrange=mindmrange, min_n=min_n)
    prepfold_foldopts["dm"] = cand.DM
    prepfold_foldopts['f'] = f
    if fd:
        prepfold_foldopts["fd"] = fd
    if fdd:
        prepfold_foldopts["fdd"] = fdd

    prepfold_foldopts["topo"] = ""
    prepfold_foldopts["noxwin"] = ""
    # think I want to keep clipping in

    # hardcoding nsub for now
    # I want spectra_per_subint to be 4*2400 and then everything can use 128
    prepfold_foldopts["nsub"] = 128
    
    # work out max dm, or fudge it
    if ("n" in prepfold_foldopts) and (fmin is not None):
        ddm = inverse_DM_delay(prepfold_foldopts["dmstep"]/prepfold_foldopts["n"]/f, fmin)
        dmrange = ddm*prepfold_foldopts["n"]
    else:
        dmrange = mindmrange

    if cand.DM + dmrange >= 489:
        prepfold_foldopts["nsub"] = 512
    elif cand.DM + dmrange >= 246:
        prepfold_foldopts["nsub"] = 256

    logging.info(f"prepfold search size: {get_search_size_from_prepfoldopts(prepfold_foldopts)}")

    return prepfold_foldopts

def get_search_size_from_prepfoldopts(prepfold_opts):
    """Only works if "n" is in there"""
    if "n" not in prepfold_opts:
        logging.warning(f"No n in prepfold_opts, assuming 50")
        n = 100
    search_psize = 2 * prepfold_opts["n"] * prepfold_opts["npfact"] / prepfold_opts["pstep"] + 1
    search_pdsize = 2 * prepfold_opts["n"] * prepfold_opts["npfact"] / prepfold_opts["pdstep"] + 1
    search_dmsize = 2 * prepfold_opts["n"] * prepfold_opts["ndmfact"] / prepfold_opts["pstep"] + 1
    if "nosearch" in prepfold_opts or "nopsearch" in prepfold_opts:
        search_psize = 1
    if "nosearch" in prepfold_opts or "nopdsearch" in prepfold_opts:
        search_pdsize = 1
    if "nosearch" in prepfold_opts or "nodmssearch" in prepfold_opts:
        search_dmsize = 1
    return search_dmsize * search_pdsize * search_psize * prepfold_opts["npart"]

def estimate_prepfold_time(prepfold_opts, obslength):
    """This is an untested approximation of the expected prepfold time in seconds
    obslength + search_size/1E5

    Args:
        prepfold_opts (dict): prepfold option dictionary. Must contain "n"
        obslength (float): observation length in seconds
    """
    return obslength + get_search_size_from_prepfoldopts(prepfold_opts)/1E5  # 1E5 is a guestimation

def split_candlist_by_cdm(candlist, cdms, min_ns=None):
    """
    Split a candlist into a dictionary like
    {cdm: Candlist}
    """
    if min_ns is None:
        min_ns = [None]*len(candlist.cands)
    tmp_dict = {cdm: [] for cdm in cdms}
    out_dict_ns = {cdm: [] for cdm in cdms}  # for min_ns
    for i,cand in enumerate(candlist.cands):
        cdm = which_cdm(cand.DM, cdms)
        tmp_dict[cdm].append(cand)
        out_dict_ns[cdm].append(min_ns[i])

    out_dict = {cdm: Candlist(cands=tmp_dict[cdm]) for cdm in cdms}
    return out_dict, out_dict_ns

def add_cdm_candlist_dicts(cdm_candlist_dict1, cdm_candlist_dict2):
    """Merge two dicts of the form
    {cdm: Candlist}
    Assumes all keys present in both dicts
    """
    out_dict = {}
    for cdm in cdm_candlist_dict1.keys():
        out_dict[cdm] = cdm_candlist_dict1[cdm] + cdm_candlist_dict2[cdm]
    return out_dict

def get_prepfold_outname(cand, dmprec, pulsarxid):
    # current version is:
    #outfname = (
    #    cand.filename[: cand.filename.rfind("DM") - 1]
    #    + f"_P{cand.p*1000:.3f}_DM{cand.DM:.{dmprec}f}_Z{zmax}"
    #)
    # which produces
    # SURVEYv0_point54_59701_pow_fdp_P49.545_DM116.817_Z0_20.18Hz_Cand.pfd
    # want it to be 
    # - shorter
    # - easier to see which pulsarx cand it corresponds to
    # - not double up to freq and period info
    nmbase = cand.filename[: cand.filename.rfind("pow") - 1]
    istr = str(pulsarxid).zfill(5)
    dmstr = f"{cand.DM:.{dmprec}f}_{istr}"

    outfname = (
        nmbase
        + f"_DM{dmstr.zfill(dmprec+1+3)}" # if go > 1000 will need to adjust or deal with misordering
    )
    return outfname

# convenience function for make_cdm_cand_cmd_dict
def get_ignore_mask_filnames(cdm_to_filesetc, cdm, dmprec):
    ignore = cdm_to_filesetc[cdm].get("ignorechans", "")
    mask = cdm_to_filesetc[cdm].get("mask", "")
    filname = cdm_to_filesetc[cdm]["filname"]
    #pulsarxfilname = f"{filname[:-4]}_DM{0:.{dmprec}f}.fil"

    return ignore, mask, filname#, pulsarxfilname

# convenience funtion for make_cdm_cand_cmd_dict
def get_tsamp_obslength_fmin(filname):
    header, hdrlen = sigproc.read_header(filname)
    nsamp = int(sigproc.samples_per_file(filname, header, hdrlen))
    obslength = header['tsamp']*nsamp
    fmin = get_lowest_freq_channel(header)

    return header['tsamp'], obslength, fmin

def make_cdm_cand_cmd_dict(candlist, cdms, cdm_to_filesetc, ddm_lim, ddm_lower_lim, foldscheme="palfa", maxnbins=1024, mindmrange=2, prepfold_outdir="folded_cands_prepfold", dmprec=3, min_ns=None):
    """Make pulsarx candidate file lines and prepfold command lines for candidates in a candlist, and split them up by coherent DM

    Args:
        candlist (Candlist): Candlist object
        cdms (list): list of coherent DMs
        cdm_to_filesetc (dict): dictionary mapping cdm to ignorechans, mask, filname
        ddm_lim (float): Maximum acceptable dDM. Will alter prepfold options to lower dDM to this, and if that's not possible add nodmsearch to the oprions
        foldscheme (str, optional): Folding scheme to use. Must appear in prepfoldscheme_dict. Defaults to "palfa".
        maxnbins (int, optional): Max number of bins in fold (only used if need to adjust ddm). Defaults to 1024.
        mindmrange (int, optional): Mininum DM range to search. Defaults to 2.
        prepfold_outdir (str, optional): Output directory for prepfold files. Defaults to "folded_cands_prepfold".
        dmprec (int, optional): Precision for DM. Defaults to 3.

    Returns:
        dict: of form 
            {cdm:
                prepfold_cmds: [list, of, prepfold, command, lines]
                pulsarx_lines: [list, of, pulsarx, candidate, file, lines]
                cands: Candlist
                search_times: [list, of, approx, search, times, needed, for, prepfold, in, s]
            }
    """

    if not len(candlist.cands):
        logging.info(f"No candidates in candlist")
        return None
    
    if min_ns is None:
        min_ns = [None]*len(candlist.cands)

    split_candlist, split_min_ns = split_candlist_by_cdm(candlist, cdms, min_ns=min_ns)
    cdm_cand_cmd_dict = {}

    for cdm, cdm_candlist in split_candlist.items():
        pulsarx_lines = []
        prepfold_cmds = []
        search_times = []
        
        # need to get some stuff from fil:
        ignore, mask, filname = get_ignore_mask_filnames(cdm_to_filesetc, cdm, dmprec)
        if (not filname) and len(cdm_candlist.cands):
            raise AttributeError(f"Could not find a filterbank file for cdm {cdm}")

        tsamp, obslength, fmin = get_tsamp_obslength_fmin(filname)
        i = 1
        for j, cand in enumerate(cdm_candlist.cands):
            # make prepfold command
            prepfold_opts = get_prepfold_foldopts(
                cand, 
                scheme=foldscheme, 
                fmin=fmin, 
                ddm_lim=ddm_lim, 
                ddm_lower_lim=ddm_lower_lim,
                obslength=obslength, 
                tsamp=tsamp, 
                maxnbins=maxnbins,
                mindmrange=mindmrange,
                min_n=split_min_ns[cdm][j],
            )
            if mask:
                prepfold_opts["mask"] = mask
            if ignore:
                prepfold_opts["ignorechan"] = ignore

            ## make out name
            outname = get_prepfold_outname(cand, dmprec, i)
            prepfold_opts["o"] = os.path.join(prepfold_outdir, outname)

            ## convert to command line
            tmpopts = []
            for x, y in prepfold_opts.items():
                if y == "":
                    tmpopts.append(f"-{x}")
                else:
                    tmpopts.append(f"-{x} {y}")
            prepopts = " ".join(tmpopts)

            cmd = f"prepfold {prepopts} {filname}"
            prepfold_cmds.append(cmd)

            # calculate search size
            search_times.append(estimate_prepfold_time(prepfold_opts, obslength))

            # make pulsarx line
            pulsarx_line = pulsarx_line_from_cand(cand, i, obslength=obslength)
            pulsarx_lines.append(pulsarx_line)


            i += 1

        cdm_cand_cmd_dict[cdm] = dict(
            prepfold_cmds=prepfold_cmds,
            pulsarx_lines=pulsarx_lines,
            cands = cdm_candlist,
            search_times=search_times,
        )

    return cdm_cand_cmd_dict


########################### Functions to filter candlists ##############################

def apply_thresholds(candlist, sig_thresh, cpow_thresh, cpow_ipow_thresh, strict=True, keep_nharm_over=999):
    """Filter candidates only keeping those with
    sigma >= sig_thresh
    cpow >= cpow_thresh
    cpow/ipow_det >= cpow_ipow_thresh
    
    To skip any condition just pass in a threshold of 0

    If strict=True the candidates must pass all three conditions
    If strict=False the candidates must pass any of the three conditions (if a threshold is 0 in this case, it's ignored)

    Args:
        candlist (Candlist): Candidate list to filter
        sig_thresh (float): Threshold sigma (single trial)
        cpow_thresh (float): Threshold coherent power
        cpow_ipow_thresh (float): Threshold incoherent power / coherent power
        strict (bool, optional): See above. Defaults to True.
        keep_nharm_over(int, optional): Keep a candidate with numharm over this number, even if it fails the other conditions. Defaults to 999.

    Returns:
        Candlist: Filtered candidate list
    """

    if strict:
        def pass_filter(cand, sig_thresh, cpow_thresh, cpow_ipow_thresh):
            return ((cand.sigma >= sig_thresh) and (cand.cpow >= cpow_thresh) and (cand.cpow/cand.ipow_det >= cpow_ipow_thresh)) or cand.numharm >= keep_nharm_over
    else:
        def pass_filter(cand, sig_thresh, cpow_thresh, cpow_ipow_thresh):
            if sig_thresh and cand.sigma >= sig_thresh:
                return True
            if cpow_thresh and cand.cpow >= cpow_thresh:
                return True
            if cpow_ipow_thresh and cand.cpow/cand.ipow_det >= cpow_ipow_thresh:
                return True
            if cand.numharm >= keep_nharm_over:
                return True
            return False

    filtered_cands = []
    clist = copy.deepcopy(candlist)

    for cand in clist:
        if pass_filter(cand, sig_thresh, cpow_thresh, cpow_ipow_thresh):
            filtered_cands.append(cand)

    return sifting.Candlist(cands=filtered_cands)

def get_top_cands_combo(candlist, top_num=100):
    """
    Get a combined candlist with the top <top_num> candidates when ranked by
    sigma
    cpow
    cpow/ipow-det

    There should be some overlap between these 3, so hopefully the result has
    fewer than 3*<top_num> candidates
    """
    clist = copy.deepcopy(candlist)
    ncands = len(clist.cands)

    # to avoid indexing errors
    if len(clist.cands) < top_num:
        logging.info(f"top_num ({top_num}) > number of candidates, no sorting necessary")
        return clist

    # sigma
    clist.sort(key=attrgetter("sigma"), reverse=True)
    cands_sig_filtered = copy.deepcopy(clist.cands[:top_num])
    logging.info(f"Ranking by sigma: {len(cands_sig_filtered)} / {ncands} candidates found in the top {top_num}")
    top_sig = sifting.Candlist(cands=cands_sig_filtered)
    del cands_sig_filtered

    # cpow
    clist.sort(key=attrgetter("cpow"), reverse=True)
    cands_cpow_filtered = copy.deepcopy(clist.cands[:top_num])
    logging.info(f"Ranking by cpow: {len(cands_cpow_filtered)} / {ncands} candidates found in the top {top_num}")
    top_cpow = sifting.Candlist(cands=cands_cpow_filtered)
    del cands_cpow_filtered

    # cpow/ipow_det
    clist.sort(key=lambda x: getattr(x, "cpow")/getattr(x, "ipow_det"), reverse=True)
    cands_cpow_ipow_filtered = clist.cands[:top_num]
    logging.info(f"Ranking by cpow/ipow_det: {len(cands_cpow_ipow_filtered)} / {ncands} candidates found in the top {top_num}")
    top_cpow_idet = sifting.Candlist(cands=cands_cpow_ipow_filtered)
    del cands_cpow_ipow_filtered

    combo_clist = top_sig + top_cpow + top_cpow_idet
    combo_clist.remove_duplicate_candidates()
    logging.info(f"Combo sort gives {len(combo_clist.cands)} candidates to fold")
    return combo_clist

def get_top_cands_default(candlist, top_num=100, sort="sigma"):
    """
    Get a candidate list of the top <top_num> candidates when ranked by <sort>
    """

    clist = copy.deepcopy(candlist)
    ncands = len(clist.cands)

    if top_num > len(clist.cands):
        logging.info(f"top_num ({top_num}) > number of candidates, no sorting necessary")
        return clist

    if sort is not None:
        clist.sort(key=attrgetter(sort), reverse=True)
    cands_filtered =  clist.cands[:top_num]
    logging.info(f"{sort} sort gives {len(cands_filtered.cands)} candidates to fold") # this is obviously top_num, but just so it matches the cobo sort message
    return sifting.Candlist(cands=cands_filtered)

def filter_candlist(candlist, sig_thresh, cpow_thresh, cpow_ipow_thresh, max_to_fold, sort_method="sigma", keep_nharm_over=999):
    """Filter a candlist until only <max_to_fold> candiates left (or if use "combo" cort_method it's a bit different)
    First perform a weak threshold filter, keeping candidates which pass any of the thresholds or have numharm > keep_nharm_over
    If there are still more than <max_to_fold> candidates, sort according to <sort_method> and keep the top <max_to_fold> candidates.

    combo sort means it keeps the top <max_to_fold> candidates when ranked by sigma, cpow, or cpow/ipow
    There should be some overlap here so this will likely give a number between <max_to_fold> and 3*<max_to_fold>

    Args:
        candlist (Candlist): Candidates list to filter
        sig_thresh (float): Sigma (single-trial) threshold
        cpow_thresh (float): Coherent power threshold
        cpow_ipow_thresh (float): Coherent power / incoherent power threshold
        max_to_fold (int): Fold this many candidates
        sort_method (str, optional): Sorting method if too many candidates. Defaults to "sigma". Other options are "combo", or any attribute of a Candidate
        keep_nharm_over (int, optional): Keep candidates with numharm >= this, even if the candidate fails the other thresholds. This currently only has an effect if you don't need to sort the list and take to top candidates. Defaults to 999.

    Returns:
        Candlist: Filtered candlist
    """
    logging.info(f"Filtering candidates: {len(candlist.cands)} candidates originally ")
    filtered_candlist = apply_thresholds(candlist, sig_thresh, cpow_thresh, cpow_ipow_thresh, strict=False, keep_nharm_over=keep_nharm_over)
    logging.info(f"Filtering candidates: {len(filtered_candlist.cands)} candidates after weak threshold filter and keeping numharm > {keep_nharm_over}")
    # keep_nharm_over isn't factored into the sort at all so, with the weak thresholding, it'll only have any effect if there are fewer than <max_to_fold> before it hits the sort

    # waaait do I even want these? or just to skip straight to the sort? - SKIP TO SORT
    #if len(filtered_candlist.cands) > max_to_fold:
    #    filtered_candlist = apply_thresholds(filtered_candlist, sig_thresh, cpow_thresh, cpow_ipow_thresh, strict=True, keep_nharm_over=keep_nharm_over)
    #    logging.info(f"Filtering candidates: {len(filtered_candlist.cands)} candidates after strict threshold filter and keeping numharm > {keep_nharm_over}")
    #if len(filtered_candlist.cands) > max_to_fold:
    #    filtered_candlist = apply_thresholds(filtered_candlist, sig_thresh, cpow_thresh, cpow_ipow_thresh, strict=True, keep_nharm_over=999)
    #    logging.info(f"Filtering candidates: {len(filtered_candlist.cands)} candidates after strict threshold filter")
    if len(filtered_candlist.cands) > max_to_fold:
        logging.info(f"Still too many candidates, sorting according to {sort_method} and keeping the top {max_to_fold} candidates")
        if sort_method == "combo":
            filtered_candlist = get_top_cands_combo(filtered_candlist, top_num=max_to_fold)
        else:
            filtered_candlist = get_top_cands_default(candlist, top_num=max_to_fold, sort=sort_method)
    return filtered_candlist

########################################################################################

########################## Function to write sbatch scripts ############################

def get_filename_specific_dict(config, raw_fil_files, fold_opts={}):
    cdm_to_filename_specific_things = {}
    for cdm in config["coherent_dms"]:
        cdm_to_filename_specific_things[cdm] = dict(ignorechans="", mask="", filname="")

    for raw_fil in raw_fil_files:
        cdm = get_coherent_DM_from_fil_name(raw_fil, config)
        cdm_to_filename_specific_things[cdm]["filname"] = raw_fil
        ignorechans_fname = f"{raw_fil[:-4]}_rfifind.ignorechans"

        bad_chans = ""
        if os.path.exists(ignorechans_fname):
            with open(ignorechans_fname, "r") as fign:
                 bad_chans = fign.read()
        else:
            logging.warning(f"No ignorechans file found for {raw_fil}")

        extra_zapchans_file = config.get("extra_zapchans_file", None)
        if extra_zapchans_file is not None:
            with open(extra_zapchans_file, "r") as f:
                extra_chans = f.readlines()[0].strip()
            if bad_chans and extra_chans:
                bad_chans += ","
            bad_chans += extra_chans

        cdm_to_filename_specific_things[cdm]["ignorechans"] = bad_chans

        if fold_opts.get("mask", True):
            maskname = raw_fil[:-4] + "_rfifind.mask"
            if os.path.exists(maskname):
                cdm_to_filename_specific_things[cdm]["mask"] = maskname
            else:
                logging.warning(f"No mask file found for {raw_fil}")
    return cdm_to_filename_specific_things

def write_pulsarx_cand_files(cdm_cand_cmd_dict, dmprec=3, outdir=""):
    pulsarx_candfile_names = {}
    for cdm, cand_cmd_dict in cdm_cand_cmd_dict.items():
        if len(cand_cmd_dict['pulsarx_lines']):
            pulsarx_candfile_name = os.path.join(outdir, f"cands_pulsarx_DM{cdm:.{dmprec}f}.cands")
            with open(pulsarx_candfile_name, "w") as f:
                f.write("#id   dm acc  F0 F1 S/N\n")
                f.write("\n".join(cand_cmd_dict['pulsarx_lines']))
                f.write("\n")
            logging.info(f"Wrote {pulsarx_candfile_name}")
            pulsarx_candfile_names[cdm] = pulsarx_candfile_name
    return pulsarx_candfile_names

def write_folding_pulsarx_sbatch(config, cdm_to_pulsarx_candfile_name, cdm_cand_cmd_dict, cdm_to_filename_specific_things, pulsarx_outdir="folded_pulsarx_cands", sbatch_name_preamble="fold_pulsarx", write=True, dmprec=3):
    pulsarx_sbatch_name = f"{sbatch_name_preamble}.batch"
    # Not 100% sure it's the best option to put this here
    # going with also don't want to overwrite candidate files
    if not write:
        return pulsarx_sbatch_name

    cpus = config['pulsarx_fold'].get('cpus', 1)
    sbatch_str = sbatch_preamble_most_from_config(config['pulsarx_fold']['time'], config["pulsarx_fold"]["memory"], "slurm-fold-pulsarx", config, tmpmem="", mailcode="fold", cpus=cpus)
    sbatch_str += sbatch_modules_env_from_specific_config(config["pulsarx_fold"], config["envs"], config["modulefiles"])

    pulsarx_config = config["pulsarx"]
    if pulsarx_config.get("bindings", []):
        bindings = "-B " + " -B ".join(pulsarx_config["bindings"])
        # bind /tmp and /var/tmp inside the container to ${SLURM_TMPDIR}
        bindings += " -B ${SLURM_TMPDIR}:/tmp -B ${SLURM_TMPDIR}:/var/tmp"

    # assume the dir name has some identifying info
    point_id = os.path.basename(os.getcwd())

    # write pulsarx command for each cdm
    no_dm0_fil = []
    for cdm, candfile_name in cdm_to_pulsarx_candfile_name.items():
        cdm_str = f"{cdm:.{dmprec}f}"
        filname = cdm_to_filename_specific_things[cdm]['filname']
        filname_dm0 = f"{filname[:-4]}_DM{0:.{dmprec}f}.fil"
        if not os.path.exists(filname_dm0):
            no_dm0_fil.append(filname_dm0)

        num_to_fold = len(cdm_cand_cmd_dict[cdm]["pulsarx_lines"])
        assert num_to_fold > 0
        outfiles_start = point_id + "_" + cdm_str

        # -n = nunmber of subbands
        cmd_pulsarx = f"apptainer exec {bindings} {pulsarx_config['sif']} psrfold_fil -v --noarch -n 128 --candfile {candfile_name} --template /home/pulsarx/software/PulsarX/include/template/meerkat_fold.template -o {os.path.join(pulsarx_outdir, outfiles_start)} -t {cpus} -f {filname_dm0}"
        sbatch_str += f"\n\ndate\necho Folding {num_to_fold} candidates for cdm {cdm_str}\n"
        sbatch_str += string_commands_together([cmd_pulsarx], failure_message=f"fold cDM {cdm_str} failed")
        sbatch_str += f"echo Done cdm {cdm_str}\ndate"

    with open(pulsarx_sbatch_name, "w") as f:
        f.write(sbatch_str)
        logging.info(f"Wrote {pulsarx_sbatch_name}")

    if no_dm0_fil:
        raise RuntimeError(f"Missing DM0 files: {' '.join(no_dm0_fil)}")

    return pulsarx_sbatch_name

def write_prepfold_sbatches(config, cdm_cand_cmd_dict, cdm_to_filename_specific_things, sbatch_name_preamble="fold_cands", write=True):
    """Write prepfold sbatch scripts

    Args:
        config (dict): Pipeline config
        cdm_cand_cmd_dict (dict): _description_
        cdm_to_filename_specific_things (dict): _description_
        sbatch_name_preamble (str, optional): Sbatch script names start with this. Defaults to "fold_cands".
        write (bool, optional): Only write the file if this is true. Defaults to True.
        
    Returns:
        dict: cdm: name of sbatch script
    """
    prepfold_sbatch_names = {}

    # Write sbatch files
    for cdm, cand_cmd_dict in cdm_cand_cmd_dict.items():
        if not len(cand_cmd_dict["cands"].cands):
            logging.info(f"No candidates to fold for cdm {cdm}")
            continue

        filname = cdm_to_filename_specific_things[cdm]["filname"]

        # make sbatch script
        prepfold_sbatch_name = f"{sbatch_name_preamble}_{filname[:-4]}.batch"
        num_to_fold = len(cand_cmd_dict["prepfold_cmds"])

        tot_time_float = sum(cand_cmd_dict["search_times"])/3600
        tot_time = time_to_sbatch_str(tot_time_float)
        if tot_time_float > 24:
            logging.warning(f"Total time for {filname} folds ({num_to_fold} candidates) is > 24hrs! {tot_time_float:.2f}. Cutting it off at 24")
            tot_time = time_to_sbatch_str(24)

        sbatch_str = sbatch_preamble_most_from_config(tot_time, config["fold"]["memory"], "slurm-fold", config, tmpmem="", mailcode="fold")
        sbatch_str += sbatch_modules_env_from_specific_config(config["fold"], config["envs"], config["modulefiles"])

        sbatch_str += f'\n\ndate\necho "# Folding {num_to_fold} candidates"\n'
        sbatch_str += string_commands_together(cand_cmd_dict["prepfold_cmds"], failure_message="fold failed")

        sbatch_str += "\necho Done\ndate"
        if write:
            with open(prepfold_sbatch_name, "w") as f:
                f.write(sbatch_str)
            logging.info(f"Wrote {prepfold_sbatch_name}")
        prepfold_sbatch_names[cdm] = prepfold_sbatch_name

    return prepfold_sbatch_names

########################################################################################

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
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
        "--accelglob",
        help="""glob expression to find ACCEL_<zmax> files. PLEASE INCLUDE '<zmax>' and it will be substituted out for the correct values
            e.g. if config file has plans for zmax=0 and zmax=400 and files are in fft_farm/results/*/ACCEL_0_* and fft_farm/results/*/ACCEL_400_*
            pass in 'fft_farm/results/*/ACCEL_<zmax>_*'""",
        default="fft_farm/results/*/ACCEL_<zmax>_*",
    )

    parser.add_argument(
        "--pointing_dir",
        help="directory where filterbank files live for this pointing",
        default=".",
    )

    parser.add_argument(
        "--infglob",
        help="use glob expression to search for inf files rather then infyaml (remember to wrap it in '' to avoid expansion on the command line)",
        type=str,
    )

    parser.add_argument(
        "--filglob",
        help="use this glob expression to search for fil files to fold (remember to wrap it in '' to avoid expansion on the command line)",
        type=str,
        default="*pow_fdp.fil",
    )

    parser.add_argument(
        "-a",
        "--amalgamated",
        help="if each candidate file contains multiple *_ACCEL_<zmax> files",
        action="store_true",
    )

    parser.add_argument(
        "--no_fold",
        action="store_true",
        help="Load candidates, sift them, save them, but son't make folding commands or attempt to fold",
    )

    parser.add_argument(
        "--raw",
        action="store_true",
        help="Save raw fft results (with and without the hits) as npy files. NB for large numbers of detections this will cause a memory issue"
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
    with open(args.configfn, "r") as f:
        config = yaml.safe_load(f)

    # grab jobs and submitted_jobs so can submit stuff later
    # (and if run into an unanticipated error it'll write the updated thing to _tmp files)
    # need pipeline. so that the excpeiotn handler works and so update_submitted_jobs_dict works since they're globals in that namespace
    pipeline.jobs, all_prev_jobs, prev_stages = pipeline.read_jobs()
    pipeline.submitted_jobs, sacct = pipeline.read_submitted_jobs_sacct(all_prev_jobs=all_prev_jobs)
        

    # set/get stuff from config
    dmprec = config["dedisp_plan"]["dmprec"]
    sifting.dmprec = dmprec
    sifting.DM_re = sifting.refresh_DM_re()
    fold_opts = config["sift_fft"].get("fold_options", {})
    pulsarx_fold = fold_opts.get("pulsarx_fold", False)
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

    # add in addtional birdies from a birdsfile if one is in the config
    known_birds_f = sift_opts.get("known_birds_f", [])
    birdsfile = config['fft'].get("birdsfile", "")
    if birdsfile:
        # get an inf file from somewhere
        inf_glob = os.path.join(args.pointing_dir, "*.inf")
        inffiles = glob.glob(inf_glob)
        if not len(inffiles):
            logging.warning(f"No inffiles found in glob for {inf_glob}, can't apply birdies from {birdsfile}")
        else:
            birds = read_birds(birdsfile)
            logging.info(f"Reading file info from '{inffiles[0]}")
            info = pi.infodata(inffiles[0])
            currT = info.dt * info.N
            baryv = mod_get_baryv(
                info.RA, info.DEC, info.epoch, currT, 
                obs=scopes[info.telescope.lower()],
                bary=info.bary
            )
            birdy_zaplist = process_birds(birds, currT, 0, info)
            known_birds_f.extend(birdy_zaplist)

    sifting.known_birds_f = known_birds_f

    # get inf filenames to get all dmstrs
    # (if not candidates then no ACCEL_<zmax> file is written)
    if args.infyaml is not None:
        with open(args.infyaml, "r") as f:
            inffiles = yaml.safe_load(f)
    elif args.infglob is not None:
        inffiles = glob.glob(args.infglob)
    else:
        raise AttributeError("must pass in one of infyaml and infglob")

    dmstrs = [x.split("DM")[-1].split(".inf")[0].split("_")[0] for x in inffiles]
    dms = [float(dmstr) for dmstr in dmstrs]
    dms.sort()
    dmstrs = [f"{x:.{dmprec}f}" for x in dms]

    accelplans = config["fft"]["accelsearch"]
    zmaxes = [accelplan["zmax"] for accelplan in config["fft"]["accelsearch"]]

    # Read in results
    tt00 = time.perf_counter()
    candlists = []
    zmaxes_fin = []
    for zmax in zmaxes:
        zmax_accel_glob = f'{args.accelglob[:args.accelglob.find("<zmax>")]}{zmax}{args.accelglob[args.accelglob.find("<zmax>")+6:]}'
        candlist = process_candidates_from_glob(
            zmax_accel_glob, dmstrs, amalgamated=args.amalgamated, save_raw=args.raw
        )
        if candlist:
            candlists.append(candlist)
            zmaxes_fin.append(zmax)


    # Crosscheck candlists
    if len(candlists) == 0:
        logging.info("No candlists made")
        sys.exit(1)
    elif len(candlists) > 2:
        logging.info(
            f"{len(candlists)} candlists, not set up to cross-check more than 2, writing each to file"
        )
        for i in range(len(zmaxes_fin)):
            sifting.write_candlist(
                candlists[i], candfilenm=f"{args.outfile}_{zmaxes_fin[i]}"
            )
            candlists[i].to_npz(f"{args.outfile}_{zmaxes_fin[i]}.npz")
        sys.exit(1)

    if len(candlists) == 1:
        logging.info(f"1 candlist, writing to files {args.outfile}_{zmaxes_fin[0]} + an npz")

        sifting.write_candlist(candlists[0], candfilenm=f"{args.outfile}_{zmaxes_fin[0]}")
        candlists[0].to_npz(f"{args.outfile}_{zmaxes_fin[0]}.npz")
    else:
        tt0 = time.perf_counter()
        candlists[0], candlists[1] = remove_crosslist_duplicate_candidates(
            candlists[0], candlists[1]
        )
        tt1 = time.perf_counter()
        logging.info(f"Time to crosscheck: {(tt1-tt0)/60} min\n")
        sifting.write_candlist(
            candlists[0], candfilenm=f"{args.outfile}_{zmaxes_fin[0]}_crosschecked"
        )
        candlists[0].to_npz(f"{args.outfile}_{zmaxes_fin[0]}_crosschecked.npz")
        sifting.write_candlist(
            candlists[1], candfilenm=f"{args.outfile}_{zmaxes_fin[1]}_crosschecked"
        )
        candlists[1].to_npz(f"{args.outfile}_{zmaxes_fin[1]}_crosschecked.npz")

    tt2 = time.perf_counter()
    if args.no_fold:
        logging.info("Not folding")
        sys.exit(0)

    logging.info(f"Total time to read in candidates: {(tt2-tt00)/60} min")

    # Folding setup
    logging.info("\nSetting up to fold candidates")
    logging.info("Will write sbatch scripts for prepfolding, one for each filterbank")
    logging.info(f"Changing directory to {args.pointing_dir}")
    os.chdir(args.pointing_dir)
    raw_fil_files = glob.glob(args.filglob)
    if not raw_fil_files:
        raise AttributeError(f"No files found matching {args.filglob}")
    if len(raw_fil_files) != len(config["coherent_dms"]):
        # make this a warning not an error. Only throw an error if actually need to fold candidates for that cdm
        logging.warning(f"Number of fil files and cdms doesn't match. Globbed using {args.filglob}.\nfil files:{raw_fil_files}\ncdms:\n{config['coherent_dms']}")

    ## make cdm_to_filename_specific_things dict for ignorechans, filfile, maskname
    cdm_to_filename_specific_things = get_filename_specific_dict(
        config, 
        raw_fil_files, 
        fold_opts=fold_opts, 
    )

    ## make directories for output
    outdirnames = ["folded_cands_prepfold"]
    if pulsarx_fold:
        outdirnames.append("folded_pulsarx_cands")
    for outdirname in outdirnames:
        os.makedirs(outdirname, exist_ok=True)

    # Filter candidates
    logging.info(f"Selecting which candidates to fold")

    ## get folding limits
    max_to_fold = fold_opts.get("max_to_fold", 20)
    if isinstance(max_to_fold, dict):
        max_cands_to_fold = max_to_fold
    else:
        max_cands_to_fold = {zmax: max_to_fold for zmax in zmaxes_fin}

    to_prepfold_sigma = fold_opts.get("prepfold_sigma", 6.0)
    to_prepfold_cpow = fold_opts.get("prepfold_cpow", 0)
    to_prepfold_cpow_ipow = fold_opts.get("prepfold_cpow_ipow", 2)
    sorting_option = fold_opts.get("sort", "sigma")

    candlist_to_fold = sifting.Candlist()
    numharms_search = {accelplan["zmax"]: accelplan["numharm"] for accelplan in config["fft"]["accelsearch"]}
    for i, zmax in enumerate(zmaxes_fin):
        # let's say if nharm in top half of the search let's try keeping it, so for 32 keep 8+, for 8 keep 4+
        n_nharm = log2(numharms_search[zmax])
        numharms_keep = max(4, int(2**(ceil(n_nharm/2))))
        tmp_clist = filter_candlist(candlists[i], to_prepfold_sigma, to_prepfold_cpow, to_prepfold_cpow_ipow, max_cands_to_fold[zmax], sort_method=sorting_option, keep_nharm_over=numharms_keep)

        candlist_to_fold += tmp_clist
        del tmp_clist

    tt3 = time.perf_counter()
    logging.info(f"Time to select candidates to fold: {(tt3-tt2)/60} min")

    logging.info(f"Total number of candidates to fold from all zmaxes: {len(candlist_to_fold.cands)}")
    # print candidates to fold to stdout
    print("Candidates which to be folded:")
    candlist_to_fold.to_file()
    if not len(candlist_to_fold.cands):
        logging.info("No candidates to be folded; exiting")
        sys.exit(0)

    candlist_to_fold.to_npz(f"{args.outfile}_folding.npz")

    # sort candidates by cdm and make prepfold commands and pulsarx candfile lines
    ddm_lim = 0.1  # largest useful dDM to search over. dDM will either be lowered to less than this, or if that's not possible -nodmsearch
    ddm_lower_lim = 0.0025  # smallest useful dDM, if dDM is less than this, increase dmstep
    cdm_cand_cmd_dict = make_cdm_cand_cmd_dict(candlist_to_fold, config["coherent_dms"], cdm_to_filename_specific_things, ddm_lim, ddm_lower_lim, foldscheme="palfa_tweak", maxnbins=512, mindmrange=1, prepfold_outdir="folded_cands_prepfold", dmprec=dmprec)
    # split by cdm
    # each cdm has dict with pulsarx_lines, prepfold_cmds, search_times, cands

    set_off_fold_scripts = fold_opts.get("set_off_fold_scripts", True)
    # write prepfold sbatch scripts
    prepfold_sbatch_names = write_prepfold_sbatches(config, cdm_cand_cmd_dict, cdm_to_filename_specific_things)
    # set them off
    # do this before making pulsarx script as that's designed to throw an error if DM0 files don't exist
    if set_off_fold_scripts:
        # NB not checking if "folding" already in jobs
        pipeline.jobs["folding"] = {}
        for cdm, prepfold_sbatch_name in prepfold_sbatch_names.items():
            cdm_str = f"{cdm:.{dmprec}f}"
            jid = pipeline.submit_afterok(prepfold_sbatch_name)
            pipeline.jobs["folding"][cdm_str] = jid
            pipeline.update_submitted_jobs_dict(jid, "folding", prepfold_sbatch_name, cdm=cdm_str)

    if pulsarx_fold:
        # write pulsarx candfiles
        # this is separate so that even if a DM0 file doesn't exist the candfiles get written
        pulsarx_candfile_names = write_pulsarx_cand_files(cdm_cand_cmd_dict, dmprec=dmprec)
        # write sbatch
        pulsarx_sbatch_name = write_folding_pulsarx_sbatch(config, pulsarx_candfile_names, cdm_cand_cmd_dict, cdm_to_filename_specific_things, dmprec=dmprec)

        # set it off
        if set_off_fold_scripts:
            # NB not checking if "folding_pulsarx" already in jobs
            jid = pipeline.submit_afterok(pulsarx_sbatch_name)
            pipeline.jobs["folding_pulsarx"] = jid
            pipeline.update_submitted_jobs_dict(jid, "folding_pulsarx", pulsarx_sbatch_name)

    if set_off_fold_scripts:
        # update jobs.yaml and submitted_jobs.yaml
        with open("jobs.yaml", "w") as f:
            yaml.dump(pipeline.jobs, f)
        with open("submitted_jobs.yaml", "w") as f:
            yaml.dump(pipeline.submitted_jobs, f)

    # set off first finish up script
    if set_off_fold_scripts:
        logging.info("Writing and setting off finish up script")
        ffa_j = pipeline.jobs.get("ffa", None)
        if ffa_j is None:
            raise RuntimeWarning("ffa not in jobs so not writing or setting off finish 1 script")
        else:
            finish_sbatch_name = write_finish_sbatch(config, 1)
            if finish_sbatch_name is None:
                logging.error("No name for finish sbatch")
            logging.info(f"Wrote {finish_sbatch_name}")

            if not sacct.finished(ffa_j) or sacct.completed(ffa_j):
                deps = [ffa_j]
                deps.extend(list(pipeline.jobs["folding"].values()))

                if pulsarx_fold:
                    deps.append(pipeline.jobs["folding_pulsarx"])
                jid = pipeline.submit_afterok(finish_sbatch_name, dependencies=deps)
                pipeline.jobs["finish1"] = jid
                pipeline.update_submitted_jobs_dict(jid, "finish1", finish_sbatch_name)
                # update jobs.yaml and submitted_jobs.yaml
                with open("jobs.yaml", "w") as f:
                    yaml.dump(pipeline.jobs, f)
                with open("submitted_jobs.yaml", "w") as f:
                    yaml.dump(pipeline.submitted_jobs, f)
            else:
                logging.warning(f"ffa job has status {sacct.state(ffa_j)}. Not submitting {finish_sbatch_name}")

    tt4 = time.perf_counter()
    logging.info(f"Total time: {(tt4-tt00)/60} min")
