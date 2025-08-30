#### modules used
from sift_farm_redo import *
import os
import sys
import logging
import yaml
import glob
import time
from math import ceil, log2
import argparse

# assumes path to pulsar_code_bits_and_pieces has been added
from presto_without_presto.sifting_edits.sifting_DMprec_consolidatedcands import Candlist
from presto_without_presto.sifting_edits import (
    sifting_DMprec_consolidatedcands as sifting,
)

# assumes path to chime_psr_survey_pipeline has been added
import pipeline
from utils import (
    get_coherent_DM_from_fil_name,
)

# Adapted mainly from ACCEL_sift (updated to allow dm precision) and Ryan Lynch's GBNCC pipeline github (which I believe stems from a pipeline written by Kevin Stovall)
# the bits that are a giant mess are all me :)
# messed with it again to allow for new farm setup
# WARNING: save_raw=True may hit memory errors for many detections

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

# in woread this is used to find files to read in
    parser.add_argument(
        "--outfile",
        help="Where to write sifted candidates",
        default="cands_ACCEL",
        type=str,
    )

    parser.add_argument(
        "--pointing_dir",
        help="directory where filterbank files live for this pointing",
        default=".",
    )

    parser.add_argument(
        "--filglob",
        help="use this glob expression to search for fil files to fold (remember to wrap it in '' to avoid expansion on the command line)",
        type=str,
        default="*pow_fdp.fil",
    )

    parser.add_argument(
        "--no_fold",
        action="store_true",
        help="Load candidates, sift them, save them, but son't make folding commands or attempt to fold",
    )

    parser.add_argument(
        "--extra_zapchans_file",
        help="File containing user-defined channels to zap (in presto format aka in one line, separated by commas)",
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
    sifting.sigma_threshold = sift_opts.get("sigma_threshold", 6.0)
    sifting.c_pow_threshold = sift_opts.get("c_pow_threshold", 100.0)
    sifting.r_err = sift_opts.get("r_err", 1.1)
    sifting.harm_pow_cutoff = sift_opts.get("harm_pow_cutoff", 8.0)

    accelplans = config["fft"]["accelsearch"]
    zmaxes = [accelplan["zmax"] for accelplan in config["fft"]["accelsearch"]]

    # Read in results
    tt00 = time.perf_counter()
    candlists = []
    zmaxes_fin = []

    for zmax in zmaxes:
        globexp = f"{args.outfile}_{zmax}_crosschecked.npz"
        if len(zmaxes) == 1:
            globexp = f"{args.outfile}_{zmax}.npz"
        candlist_fname = glob.glob(globexp)
        candlist = Candlist()
        if candlist_fname:
            candlist = Candlist.from_npz(candlist_fname[0])
        if candlist:
            candlists.append(candlist)
            zmaxes_fin.append(zmax)

    tt2 = time.perf_counter()
    if args.no_fold:
        logging.info("Not folding")
        sys.exit(0)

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
        if args.extra_zapchans_file is not None:
            with open(args.extra_zapchans_file, "r") as f:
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
        numharms_keep = int(2**(ceil(n_nharm/2)))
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
    ddm_lim = 0.1
    cdm_cand_cmd_dict = make_cdm_cand_cmd_dict(candlist_to_fold, config["coherent_dms"], cdm_to_filename_specific_things, ddm_lim, foldscheme="palfa_tweak", maxnbins=512, mindmrange=1, prepfold_outdir="folded_cands_prepfold", dmprec=dmprec)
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

    tt4 = time.perf_counter()
    logging.info(f"Total time: {(tt4-tt00)/60} min")
