#
import glob, os, sys
import subprocess
import logging
import argparse
import pandas as pd
import matplotlib
matplotlib.use('Agg')
from matplotlib import pyplot as plt
import yaml
from utils import DedispersionMethod
from fix_prepfold_psname import rename_ps


def symlink_ranked_ps_files(df_to_move, dest_dir, verbose=True):
    """Symlink df_to_move.filename into dest_dir"""
    print(f"{len(df_to_move)} files to link")
    pwd = os.getcwd()
    abs_dest_dir = os.path.abspath(dest_dir)
    srcs = []
    for x in df_to_move.itertuples():
        abs_src = os.path.abspath(f"{x.filename}.ps")
        rel_src = os.path.relpath(abs_src, abs_dest_dir)
        srcs.append(rel_src)

    os.chdir(dest_dir)
    for src in srcs:
        if verbose:
            print(f"Symlinking {src}")
        if os.path.exists(os.path.basename(src)):
            if verbose:
                print(f"{src} already exists; skipping")
        else:
            os.symlink(src, os.path.basename(src))

    os.chdir(pwd)

def read_singlepulse(filename):
    out = pd.read_csv(
        filename, 
        delimiter='\s+',
        names=["DM", "Sigma", "Time(s)", "Sample", "Downfact"],
        comment="#",
    )
    return out

if __name__ == "__main__":
    all_tasks = ["ps_rename", "quickclf", "quickclf_parse", "plot_ffa", "plot_singlepulse", "cleanup", "tar"]

    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Run some finishing up tasks - PICS, plotting, tar-ing, cleanup",
    )
    parser.add_argument(
        "-config",
        "--configfn",
        type=str,
        default=os.path.join(os.path.dirname(__file__), "psr_survey_config.yaml"),
        help="yaml file containing the survey parameters",
    )

    parser.add_argument(
        "--sp_thresh",
        default=7.0,
        type=float,
        help="Threshold sigma for singlepulse plot",
    )

    parser.add_argument(
        "-t",
        "--tasks",
        help="""Which tasks of the pipeline to run
ps_rename: look for .ps files whose names hit the prepfold limit and rename them
quickclf: run PICS on folded_cands_*/*.pfd
quickclf_parse: softlink promising candidates (as ranked by PICS) to their own folder
plot_ffa: plot summary of ffa candidates
plot_singlepulse: plot singlepulse results
cleanup: remove .dat/.dar files, remove any *pow*_t*.fil files
tar
""",
        nargs='+',
        default=all_tasks,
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

    logging.basicConfig(
        format="%(asctime)s %(levelname)s:%(message)s",
        datefmt="%d-%b-%y %H:%M:%S",
        level=args.loglevel,
        stream=sys.stdout,
    )

    # get config
    if not os.path.exists(args.configfn):
        raise AttributeError(f"Configuration file {args.configfn} does not exist")
    with open(args.configfn) as f:
        config = yaml.safe_load(f)

    # get pointing/some other identifying factor assumed to be in dir name
    point_id = os.path.basename(os.getcwd())


    # look for .p etc files and rename to .ps files
    if "ps_rename" in args.tasks:
        dirs = glob.glob("folded_cands_*") + glob.glob("ffa/products/fold*")
        for dir in dirs:
            rename_ps(dir)


    # run the quickclf thing
    if "quickclf" in args.tasks:
        logging.info("# Running quickclf.py")
        # not a .get() as it needs to bind scratch (and I thiiink home/kcrowter or similar)
        bindings = config["quickclf"]["bindings"]
        binding_str = ""
        if bindings:
            binding_str = " -B" + " -B ".join(config["quickclf"]["bindings"])
        sif_loc = config["quickclf"]["sif"]

        quickclf_script = os.path.join(os.path.dirname(__file__), "quickclf.py")
        apptainer_cmd = f"module load apptainer; apptainer exec {binding_str} --no-home {sif_loc} python {quickclf_script}"
        quickclf_out = subprocess.getoutput(apptainer_cmd)
        logging.info(quickclf_out)
        logging.info("DONE")

    # softlink candidates to separate folders based on quickclf rank
    if "quickclf_parse" in args.tasks:
        logging.info("# Organising candidates according to quickclf ranks")
        if os.path.exists("clfresult.txt"):
            os.makedirs("ranked_cands_over0.5", exist_ok=True)
            os.makedirs("ranked_cands_over0.1", exist_ok=True)
            os.makedirs("ranked_cands_under0.1", exist_ok=True)
            ranks = pd.read_csv("clfresult.txt", delimiter=" ", names=["filename", "rank"])
            logging.info("Working on: rank >= 0.5")
            symlink_ranked_ps_files(ranks[(ranks['rank']>=0.5)], "ranked_cands_over0.5")
            logging.info("Working on: 0.1 <= rank < 0.5")
            symlink_ranked_ps_files(ranks[(ranks['rank']<0.5) & (ranks['rank']>=0.1)], "ranked_cands_over0.1")
            logging.info("Working on: rank < 0.1")
            symlink_ranked_ps_files(ranks[(ranks['rank']<0.1)], "ranked_cands_under0.1", verbose=False)
            del ranks
            logging.info("DONE")
        else:
            logging.warning("No clfresult.txt file found; skipping quickclf_parse")

    # plot ffa candidate summary
    if "plot_ffa" in args.tasks:
        logging.info("# Plotting ffa candidates")
        logging.info("Loading ffa/products/candidates.csv")
        if os.path.exists("ffa/products/candidates.csv"):
            cands = pd.read_csv("ffa/products/candidates.csv")
            logging.info("Plotting")
            cands.plot.scatter('dm', 'period', s='snr', c='snr', cmap="gnuplot2_r", alpha=0.3)
            plt.savefig("ffa/products/cands_p_v_dm.png", dpi=300)
            cands.plot.scatter('dm', 'freq', s='snr', c='snr', cmap="gnuplot2_r", alpha=0.3)
            plt.savefig("ffa/products/cands_f_v_dm.png", dpi=300)
            plt.close()
            del cands
            logging.info("DONE")
        else:
            logging.warning("No ffa/products/candidates.csv found; skipping plot_ffa")

    # plot singlepulse results
    if "plot_singlepulse" in args.tasks:
        logging.info("# Plotting singlepulse results")
        logging.info("Loading fft_farm/singlepulse")
        if os.path.exists("fft_farm/singlepulse"):
            sp = read_singlepulse("fft_farm/singlepulse")
            logging.info("Plotting")

            # make alphas for scatter DM vs time plot
            sp['alpha'] = sp.Sigma/min(sp.Sigma.max(), 50)
            sp[sp.alpha > 1] = 1
            subset = sp
            if args.sp_thresh is not None:
                subset = sp[sp.Sigma > args.sp_thresh]

            ax_dict = plt.figure(layout="constrained").subplot_mosaic(
                """
                ABC
                DDD
                DDD
                """
            )

            ax_t_dm = ax_dict["D"]
            ax_dm_snr = ax_dict["C"]
            ax_dm_hist = ax_dict["B"]
            ax_snr_hist = ax_dict["A"]
            subset.plot.scatter("Time(s)", "DM", s=1, ax=ax_t_dm, c="black", alpha=subset.alpha)
            subset.plot.scatter("DM", "Sigma", s=1, ax=ax_dm_snr, c="black", alpha=subset.alpha)
            subset.hist(column="DM", bins=100, ax=ax_dm_hist, color="skyblue")
            subset.hist(column="Sigma", bins=100, ax=ax_snr_hist, color="skyblue")
            ax_snr_hist.set_yscale("log")
            ax_dm_snr.set_ylim(subset.Sigma.min(), min(subset.Sigma.max(), 50))
            plt.savefig("singlepulse.png", dpi=300)
            del sp
            logging.info("DONE")
        else:
            logging.warning("No fft_farm/singlepulse found; skipping plot_singlepulse")

    # delete dat and inf files
    if "cleanup" in args.tasks:
        logging.info("# Cleaning up")
        dedisp_method = DedispersionMethod(config.get("dedisp_method", "fdmt"))
        if dedisp_method.pulsarx:
            dats = sorted(glob.glob("fdmt_*/*.dat"))
            infs = sorted(glob.glob("fdmt_*/*.inf"))
            print(f"Removing {len(dats)} dats")
            for dat in dats:
                os.remove(dat)
            print(f"Removing {len(infs)} infs")
            for inf in infs:
                os.remove(inf)
            del dats
            del infs

        elif dedisp_method.fdmt or dedisp_method.pyfdmt:
            dars = sorted(glob.glob("fdmt_*/*/*datinf*.dar"))
            print(f"Removing {len(dars)} dar files")
            for dar in dars:
                os.remove(dar)
            del dars

        downsampled_fils = sorted(glob.glob("*pow*_t*.fil"))
        print(f"\nRemoving downsampled fil files: {downsampled_fils}")
        for fil in downsampled_fils:
            os.remove(fil)

        logging.info("DONE")

    if "tar" in args.tasks:
        logging.info("# Tar-ing results wish to peruse to results_main.tar.gz")
        # I think I want to write files I want to list_of_files.txt then
        # tar -czvf name.tar.gz -T list_of_files.txt
        # I'm . . . not going to worry about different versions or results subsets at the moment
        tarname = f"{point_id}_results_main.tar.gz"
        if os.path.exists(tarname):
            raise RuntimeError(f"{tarname} already exists")

        # this is just stuff I want to tar up, transfer home, and look at, not everything I want to keep
        strings_to_glob = [
            "ranked_cands_*/*",
            "folded_cands_*/*",
            "ffa/products/*",
            "singlepulse.png",
            "clfresult.txt",
            #"cands_ACCEL_*_crosschecked*",  # <- I think I want this for things I keep, along with the mask, but not sur summary
            "goodcands_*png",
            "fft_farm/singlepulse",
            "folded_pulsarx_cands/*"
        ]

        files_to_tar = []
        for glob_str in strings_to_glob:
            tmp_files = glob.glob(glob_str)
            if not tmp_files:
                logging.warning(f"No files found matching {glob_str}")
            files_to_tar.extend(tmp_files)

        with open("files_to_tar.txt", "w") as f:
            f.write("\n".join(files_to_tar))

        tar_out = subprocess.getoutput(f"tar -czvf {tarname} -T files_to_tar.txt")
        print(f"\ntar output:\n{tar_out}\n")

    sys.exit(0)
