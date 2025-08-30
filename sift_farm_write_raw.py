from __future__ import absolute_import
import glob
import os, sys
import logging

# import presto.sifting as sifting
from presto_without_presto.sifting_edits import (
    sifting_DMprec_consolidatedcands_hacksigma as sifting,
)
import presto.infodata as pi
import presto.presto as pp

import argparse
import yaml
import numpy as np

# this is from pulsar_code_bits_and_pieces
from gen_utils import handle_exception

# catch uncaught exceptions and put them in log too
sys.excepthook = handle_exception

# Adapted mainly from ACCEL_sift (updated to allow dm precision) and Ryan Lynch's GBNCC pipeline github (which I believe stems from a pipeline written by Kevin Stovall)
# the bits that are a giant mess are all me :)

# messed with it again to allow for new farm setup


# WARNING: save_raw=True may hit memory errors for many detections
def process_candidates_from_glob(accel_glob, amalgamated=True, save_raw=True, accelsearch_sig_thresh=2.0):
    global low_DM_cutoff, min_num_DMs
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
        cands = sifting.read_candidates_amalgamated(candfiles, track=True, prelim_reject=prelim_reject, accelsearch_sig_thresh=accelsearch_sig_thresh)
    else:
        cands = sifting.read_candidates(candfiles, track=True, prelim_reject=prelim_reject, accelsearch_sig_thresh=accelsearch_sig_thresh)

    if save_raw:
        logging.info("Saving raw candidates and hits")
        cands.to_npy_basic(f"raw_cands_{accel_glob_base}.npy")
        cands.to_npy_basic(f"raw_cands_plushits_{accel_glob_base}.npy", include_hits=True)



##### copied from presto's simple_zapbirds.py #####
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

###################################################



if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Pared down version of sift_farm which just reads in and writes the raw detections",
    )
    parser.add_argument(
        "-config",
        "--configfn",
        type=str,
        default=os.path.join(os.path.dirname(__file__), "psr_survey_config.yaml"),
        help="yaml file containing the survey parameters",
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
        "-a",
        "--amalgamated",
        help="if each candidate file contains multiple *_ACCEL_<zmax> files",
        action="store_true",
    )

    parser.add_argument(
        "-s",
        "--accel_sigma",
        default=2.0,
        help="sigma used in accelsearch (or want to pretend used. It'll filter out all raw cands below this)",
        type=float,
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

    accelplans = config["fft"]["accelsearch"]
    zmaxes = [accelplan["zmax"] for accelplan in config["fft"]["accelsearch"]]

    candlists = []
    zmaxes_fin = []
    for zmax in zmaxes:
        zmax_accel_glob = f'{args.accelglob[:args.accelglob.find("<zmax>")]}{zmax}{args.accelglob[args.accelglob.find("<zmax>")+6:]}'
        process_candidates_from_glob(
            zmax_accel_glob, amalgamated=args.amalgamated, save_raw=True, accelsearch_sig_thresh=args.accel_sigma
        )
    sys.exit(0)