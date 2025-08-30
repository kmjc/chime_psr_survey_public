import pandas as pd
import yaml
import argparse
import os, sys
import glob
import logging

from presto_without_presto import sigproc

from sift_farm import (
    which_cdm,
    write_folding_pulsarx_sbatch,
    write_folding_sbatch,
    get_bin_limit,
)

from utils import get_coherent_DM_from_fil_name

def pulsarx_candfile_line_to_prepfold_cmd(candfile_line, filname, outdirname="."):
    """
    Converts a pulsarx fold candilfe line to a prepfold command
    NOTE this is not qutie accurate 
    presto uses things references to the start of the file, whereas pulsarx uses the middle
    """
    _, dm, acc, f0, f1, sn = candfile_line.strip().split("\t")
    dm = float(dm)
    f0 = float(f0)
    f1 = float(f1)
    acc = float(acc)

    # need this to get tsamp
    header, hdrlen = sigproc.read_header(filname)

    prepfold_opts = {
        "dm": dm,
        "f": f0,
        "fd": f1,
        "nsub": 128,
        "npart": 120,
        "pstep": 1,
        "pdstep": 2,
        "dmstep": 1,
        "noxwin": "",
        "noclip": "",  # as operating on DM0.000 files this has already been done
    }

    if acc:
        prepfold_opts["fdd"] = acc

    if dm >= 489:
        prepfold_opts["nsub"] = 512
    elif dm >= 246:
        prepfold_opts["nsub"] = 256

    # don't donwsample cands, even if detected in downsampled file
    bin_limit = get_bin_limit(1 / f0, 1, header["tsamp"])

#    if bin_limit <= 24:
#        prepfold_opts["n"] = 24
#        prepfold_opts["npfact"] = 2
#        prepfold_opts["ndmfact"] = 2
#    elif bin_limit <= 50:
#        prepfold_opts["npfact"] = 2
#        prepfold_opts["ndmfact"] = 1
#    elif bin_limit <= 100:
#        prepfold_opts["npfact"] = 1
#        prepfold_opts["ndmfact"] = 1
#    else:
#        prepfold_opts["npfact"] = 1
#        prepfold_opts["ndmfact"] = 1
#        prepfold_opts["nodmsearch"] = ""

    if bin_limit > 200:
        prepfold_opts["n"] = 200
 #       prepfold_opts["nopdsearch"] = ""
        prepfold_opts["npart"] = 60

    prepfold_opts["slow"] = ""

    base_filname = filname[:-4]
    if "fdp" in filname:
        base_filname = filname[:filname.rfind("fdp")+3]
    outname = os.path.join(outdirname, f"{base_filname}_P{1/f0:.3f}_DM{dm:.3f}")
    prepfold_opts["o"] = outname

    tmpopts = []
    for x, y in prepfold_opts.items():
        if y == "":
            tmpopts.append(f"-{x}")
        else:
            tmpopts.append(f"-{x} {y}")
    prepopts = " ".join(tmpopts)

    cmd = f"prepfold {prepopts} {filname}"
    return cmd

def make_pulsarx_fold_line(id, dm, f0, acc=0, f1=0, sn=0):
    return f"{int(id)}\t{dm}\t{acc}\t{f0}\t{f1}\t{sn}"

def get_cands_commands_df(config, ffa_cands_file, filnames):
    """Get candidates (pandas) dataframe, including pulsarx fold and prepfold commands.
    Also returns dataframe grouped by coherent DM

    Args:
        config (dict): pipeline configuration dict
        ffa_cands_file (str): ffa candidates.csv formatted file containing candidates wish to fold
        filnames (dict): {cdm: filname} dictionary mapping cdm to the filterbank file to be folded

    Returns:
        cands, groups, outdirname_pulsarx, outdirname_prepfold: candidates dataframe, grouped by cdm, outdirnames
    """
    cands = pd.read_csv(ffa_cands_file)
    cands['cdm'] = cands.apply(lambda row: which_cdm(row.dm, config['coherent_dms']), axis=1)
    groups = cands.groupby('cdm')
    cands['id'] = groups.cumcount()

    print(f"Need fil files for cdms: {cands.cdm.unique()}")

    cands['pulsarx_line'] = cands.apply(lambda row: make_pulsarx_fold_line(row.id, row.dm, row.freq, sn=row.snr), axis=1)

    outdirname_pulsarx = "ffa/products/folded_cands_pulsarx"
    outdirname_prepfold = "ffa/products/folded_cands_prepfold"
    os.makedirs(outdirname_pulsarx, exist_ok=True)
    os.makedirs(outdirname_prepfold, exist_ok=True)

    cands['filname'] = cands.apply(lambda row: filnames[row.cdm], axis=1)
    cands['prepfold_cmd'] = cands.apply(lambda row: pulsarx_candfile_line_to_prepfold_cmd(row.pulsarx_line, row.filname, outdirname=outdirname_prepfold), axis=1)
    return cands, groups, outdirname_pulsarx, outdirname_prepfold


def write_ffa_fold_sbatch(config, ffa_cands_file, filglob, pulsarx=True, prepfold=True):
    if (not pulsarx) and (not prepfold):
        logging.warning("Chose neither folding method; nothing will happen")
        return []

    filnames_ = sorted(glob.glob(filglob))
    filnames = {get_coherent_DM_from_fil_name(filname, config):filname for filname in filnames_}

    cands, groups, outdirname_pulsarx, outdirname_prepfold = get_cands_commands_df(config, ffa_cands_file, filnames)
    dmprec = config["dedisp_plan"].get("dmprec", 2)

    sbatch_names = []
    for cdm, contents_of_group in groups:
        logging.info(f"{len(contents_of_group)} to fold for candidates for cdm {cdm}")
        logging.info(f"\n{contents_of_group}")
        candfile_name = f"cands_pulsarx_ffa_DM{cdm:.{dmprec}f}.cands"

        with open(candfile_name, "w") as f:
            f.write("#id\tdm\tacc\tF0\tF1\tS/N\n")
            f.write("\n".join(contents_of_group.pulsarx_line))
            f.write("\n")
        logging.info(f"Wrote pulsarx candfile {candfile_name}")

        if pulsarx:
            pulsarx_sbatch_name = write_folding_pulsarx_sbatch(config, candfile_name, filnames[cdm], outdirname=outdirname_pulsarx, sbatch_name_preamble="ffa_fold_pulsarx")
            logging.info(f"Wrote {pulsarx_sbatch_name}")
            sbatch_names.append(pulsarx_sbatch_name)

        if prepfold:
            prepfold_sbatch_name = write_folding_sbatch(config, filnames[cdm], contents_of_group.prepfold_cmd.to_list(), sbatch_name_preamble="ffa_fold_prepfold")
            logging.info(f"Wrote {prepfold_sbatch_name}")
            sbatch_names.append(prepfold_sbatch_name)
    return sbatch_names

def get_ffa_fold_sbatch_names(config, ffa_cands_file, filglob, pulsarx=True, prepfold=True):
    """OK the candfile behaviour here is not ideal"""
    if (not pulsarx) and (not prepfold):
        logging.warning("Chose neither folding method; nothing will happen")
        return []

    filnames_ = sorted(glob.glob(filglob))
    filnames = {get_coherent_DM_from_fil_name(filname, config):filname for filname in filnames_}

    cands, groups, outdirname_pulsarx, outdirname_prepfold = get_cands_commands_df(config, ffa_cands_file, filnames)
    dmprec = config["dedisp_plan"].get("dmprec", 2)
    sbatch_names = []
    for cdm, contents_of_group in groups:
        logging.info(f"{len(contents_of_group)} to fold for candidates for cdm {cdm}")
        logging.info(f"\n{contents_of_group}")
        candfile_name = f"cands_pulsarx_ffa_DM{cdm:.{dmprec}f}.cands"

        if not os.path.exists(candfile_name):
            with open(candfile_name, "w") as f:
                f.write("#id\tdm\tacc\tF0\tF1\tS/N\n")
                f.write("\n".join(contents_of_group.pulsarx_line))
                f.write("\n")
            logging.info(f"Wrote pulsarx candfile {candfile_name}")

        if pulsarx:
            pulsarx_sbatch_name = write_folding_pulsarx_sbatch(config, candfile_name, filnames[cdm], outdirname=outdirname_pulsarx, sbatch_name_preamble="ffa_fold_pulsarx", write=False)
            sbatch_names.append(pulsarx_sbatch_name)

        if prepfold:
            prepfold_sbatch_name = write_folding_sbatch(config, filnames[cdm], contents_of_group.prepfold_cmd.to_list(), sbatch_name_preamble="ffa_fold_prepfold", write=False)
            sbatch_names.append(prepfold_sbatch_name)
    return sbatch_names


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
        default="ffa/products/candidates.csv",
        type=str,
    )

    parser.add_argument(
        "--filglob",
        help="use this glob expression to search for fil files to fold (remember to wrap it in '' to avoid expansion on the command line)",
        type=str,
        default="*pow_fdp_DM0.00*.fil",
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

    ffa_fold_sbatch_names = write_ffa_fold_sbatch(config, args.ffa_cands_file, args.filglob, pulsarx=True, prepfold=True)
    if not ffa_fold_sbatch_names:
        sys.exit(1)
    else:
        sys.exit(0)
