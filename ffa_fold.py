import argparse
import yaml
import os, sys
import glob
import logging
import json
from math import ceil

from presto_without_presto.sifting_edits.sifting_DMprec_consolidatedcands import Candlist

from sift_farm import (
    make_cdm_cand_cmd_dict,
    write_folding_pulsarx_sbatch,
    write_prepfold_sbatches,
    write_pulsarx_cand_files,
    get_filename_specific_dict,
)

from finish_bash_maker import write_finish_sbatch
import pipeline

class FakeCandidate:
    def __init__(self, period, freq, dm, width, ducy, snr, filename):
        self.filename = filename
        self.T = 1
        self.r = float(freq)
        self.z = 0
        self.f = float(freq)
        self.p = float(period)
        self.DM = float(dm)
        self.snr = float(snr)
        self.sigma = float(snr)
        self.note = f"width: {width}, ducy: {ducy}"

def make_fakecandlist_from_ffa(ffa_cands_file, fake_filename):
    with open(ffa_cands_file, "r") as f:
        ffa_candlines = f.readlines()

    if not ffa_candlines:
        return Candlist()

    cands = []
    for ln in ffa_candlines[1:]:
        period, freq, dm, width, ducy, snr = lnsplt = ln.strip().split(",")
        cands.append(FakeCandidate(period, freq, dm, width, ducy, snr, fake_filename))
    return Candlist(cands=cands)

def get_n(ffa_cand_json):
    if ffa_cand_json['params']['width'] < 10:
        return ffa_cand_json['subints']['shape'][1]
    else:
        return ceil(10 / ffa_cand_json['params']['ducy'])

# assumes the candidate_0000.json are in the same dir as ffa_cands_file
def get_minns_from_ffa(ffa_cands_file, original_ffa_cands_file=None):
    dirname = os.path.dirname(os.path.abspath(ffa_cands_file))
    with open(ffa_cands_file, 'r') as f:
        followup_lines = f.readlines()
    if original_ffa_cands_file is None:
        original_lines = followup_lines
    else:
        with open(original_ffa_cands_file, 'r') as f:
            original_lines = f.readlines()

    min_ns = []

    for ln in followup_lines:
        candidate_number = original_lines.index(ln) - 1  # -1 because of the column name line
        if candidate_number < 0:
            continue

        candidate_number = f"{candidate_number}"
        candidate_json = f'candidate_{candidate_number.zfill(4)}.json'
        with open(os.path.join(dirname, candidate_json), "r") as f:
            ffa_cand_json = json.load(f)

        min_n = get_n(ffa_cand_json)
        min_ns.append(min_n)
        #print(candidate_json, min_n, min_n*ffa_cand_json['params']['ducy'], ffa_cand_json["params"]["width"], ffa_cand_json["subints"]["shape"])

    return min_ns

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
        "--ffa_cands_file",
        help="cadidates.csv file from ffa search",
        default="ffa/products/candidates_followup.csv",
        type=str,
    )

    parser.add_argument(
        "--original_ffa_cands_file",
        help="candidates.csv from original ffa run (used to find the correct json and derive nbins)",
        default="ffa/products/candidates.csv",
        type=str,
    )

    parser.add_argument(
        "--test",
        help="Don't set off fold scripts",
        action='store_true',
    )

    parser.add_argument(
        "--filglob",
        help="use this glob expression to search for fil files to fold (remember to wrap it in '' to avoid expansion on the command line)",
        type=str,
        default="*pow_fdp.fil",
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

    pipeline.jobs, all_prev_jobs, prev_stages = pipeline.read_jobs()
    pipeline.submitted_jobs, sacct = pipeline.read_submitted_jobs_sacct(all_prev_jobs=all_prev_jobs)

    dmprec = config["dedisp_plan"]["dmprec"]
    fold_opts = config["sift_fft"].get("fold_options", {})
    pulsarx_fold = fold_opts.get("pulsarx_fold", False)



    raw_fil_files = glob.glob(args.filglob)
    print(f"raw_fil_files: {raw_fil_files}")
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

    print("filename_specific_dict:")
    for ky, val in cdm_to_filename_specific_things.items():
        print(f"{ky}:\n{val}")

    prepfold_outdirname = "ffa/products/folded_cands_prepfold"
    pulsarxfold_outdirname = "ffa/products/folded_cands_pulsarx"

    outdirnames = [prepfold_outdirname]
    if pulsarx_fold:
        outdirnames.append(pulsarxfold_outdirname)
    for outdirname in outdirnames:
        os.makedirs(outdirname, exist_ok=True)

    candlist = make_fakecandlist_from_ffa(args.ffa_cands_file, raw_fil_files[0])

    min_ns = get_minns_from_ffa(args.ffa_cands_file, args.original_ffa_cands_file)
    assert len(min_ns) == len(candlist.cands)

    # changed this to 0.2 (in normal fft fold results it's 0.1) since max ffa DM radius is ~0.2
    ddm_lim = 0.2  # The max useful dDM it is interesting to search over. If smallest possible dDM is larger than this, increase n to lower it, if not possible -nodmsearch
    # unlikely to hit this for ffa candidates. Same as fft results number
    ddm_lower_lim = 0.0025 # if dDM is less than this, adjust dmstep.

    cdm_cand_cmd_dict = make_cdm_cand_cmd_dict(
        candlist, 
        config["coherent_dms"], 
        cdm_to_filename_specific_things, 
        ddm_lim, 
        ddm_lower_lim,
        foldscheme="palfa_tweak", 
        maxnbins=512, 
        mindmrange=1, 
        prepfold_outdir=prepfold_outdirname, 
        dmprec=dmprec,
        min_ns=min_ns,
    )
    # split by cdm
    # each cdm has dict with pulsarx_lines, prepfold_cmds, search_times, cands

    set_off_fold_scripts = fold_opts.get("set_off_fold_scripts", True)
    if args.test:
        set_off_fold_scripts = False
    # write prepfold sbatch scripts
    prepfold_sbatch_names = write_prepfold_sbatches(
        config, 
        cdm_cand_cmd_dict, 
        cdm_to_filename_specific_things,
        sbatch_name_preamble="ffafold_cands"
    )
    # set them off
    # do this before making pulsarx script as that's designed to throw an error if DM0 files don't exist
    if set_off_fold_scripts:
        # NB not checking if "folding" already in jobs
        pipeline.jobs["ffa_folding"] = {}
        for cdm, prepfold_sbatch_name in prepfold_sbatch_names.items():
            cdm_str = f"{cdm:.{dmprec}f}"
            jid = pipeline.submit_afterok(prepfold_sbatch_name)
            pipeline.jobs["ffa_folding"][cdm_str] = jid
            pipeline.update_submitted_jobs_dict(jid, "ffa_folding", prepfold_sbatch_name, cdm=cdm_str)

    if pulsarx_fold:
        # write pulsarx candfiles
        # this is separate so that even if a DM0 file doesn't exist the candfiles get written
        pulsarx_candfile_names = write_pulsarx_cand_files(cdm_cand_cmd_dict, dmprec=dmprec, outdir="ffa/products")
        # write sbatch
        pulsarx_sbatch_name = write_folding_pulsarx_sbatch(
            config, 
            pulsarx_candfile_names, 
            cdm_cand_cmd_dict, 
            cdm_to_filename_specific_things, 
            dmprec=dmprec, 
            pulsarx_outdir=pulsarxfold_outdirname, 
            sbatch_name_preamble="ffafold_pulsarx"
        )

        # set it off
        if set_off_fold_scripts:
            # NB not checking if "folding_pulsarx" already in jobs
            jid = pipeline.submit_afterok(pulsarx_sbatch_name)
            pipeline.jobs["ffa_folding_pulsarx"] = jid
            pipeline.update_submitted_jobs_dict(jid, "ffa_folding_pulsarx", pulsarx_sbatch_name)

    if set_off_fold_scripts:
        # update jobs.yaml and submitted_jobs.yaml
        with open("jobs.yaml", "w") as f:
            yaml.dump(pipeline.jobs, f)
        with open("submitted_jobs.yaml", "w") as f:
            yaml.dump(pipeline.submitted_jobs, f)

    # set off last finish up script
    if set_off_fold_scripts:
        logging.info("Writing and setting off finish up script")
        finish_sbatch_name = write_finish_sbatch(config, 2)
        if finish_sbatch_name is None:
            logging.error("No name for finish sbatch")
        logging.info(f"Wrote {finish_sbatch_name}")

        deps = list(pipeline.jobs["ffa_folding"].values())
        if pulsarx_fold:
            deps.append(pipeline.jobs["ffa_folding_pulsarx"])

        # should never happen but just in case
        if "finish1" in pipeline.jobs.keys():
            deps.append(pipeline.jobs["finish1"])

        jid = pipeline.submit_afterok(finish_sbatch_name, dependencies=deps, sacct=sacct)
        pipeline.jobs["finish2"] = jid
        pipeline.update_submitted_jobs_dict(jid, "finish2", finish_sbatch_name)
        # update jobs.yaml and submitted_jobs.yaml
        with open("jobs.yaml", "w") as f:
            yaml.dump(pipeline.jobs, f)
        with open("submitted_jobs.yaml", "w") as f:
            yaml.dump(pipeline.submitted_jobs, f)
