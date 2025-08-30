#
import glob, os, sys
import subprocess
import argparse
import shutil
import logging
from fix_prepfold_psname import rename_ps

def tar_something(strings_to_glob, tarnamebase):
    """Tar all files matching <strings_to_glob> to <tarnamebase>.tar.gz

    Args:
        strings_to_glob (list[str]): _description_
        tarnamebase (str): _description_

    Raises:
        RuntimeError: If tar already exists
    logging.warning: If no files found matching glob expression
    """
    tarname = f"{tarnamebase}.tar.gz"
    logging.info(f"Making {tarname}")

    if os.path.exists(tarname):
        raise RuntimeError(f"{tarname} already exists")
    
    files_to_tar = []
    for glob_str in strings_to_glob:
        tmp_files = glob.glob(glob_str)
        if not tmp_files:
            logging.warning(f"No files found matching {glob_str}")
        files_to_tar.extend(tmp_files)

    if not files_to_tar:
        logging.warning(f"No files found; skipping {tarname}")
        return 1

    with open(f"files_to_tar_{tarnamebase}.txt", "w") as f:
        f.write("\n".join(files_to_tar))

    logging.info(f"taring {len(files_to_tar)} files")
    tar_out = subprocess.getoutput(f"tar -czvf {tarname} -T files_to_tar_{tarnamebase}.txt")
    logging.info(f"Tar output:\n{tar_out}\n")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Tar everything (not covered in finish_up.py) want to keep",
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

    # get pointing/some other identifying factor assumed to be in dir name
    point_id = os.path.basename(os.getcwd())

    state = 0

    logging.info("Renaming any ps files which need it")
    rename_ps("ffa/products/folded_cands_prepfold")

    logging.info("Tar-ing ffa followup, sifting and fft_farm results")

    glob_strings = [
    "ffa/products/*follow*",
    "ffa/products/folded_cands_prepfold/*",
    "ffa/products/folded_cands_pulsarx/*",
    "*.np*",
    "fft_farm/results/*/*",
    "fft_farm/TMP*/*",
    "fft_farm/DONE",
    "fft_farm/*sh",
    "fft_farm/table.dat",
    "fft_farm/*.out",
    ]
    state += tar_something(glob_strings, f"{point_id}_results_extra")

    logging.info("Tar-ing files useful for troubleshooting")
    # move log files to one dir for cleaner ls-ing
    os.makedirs("logs", exist_ok=True)
    log_files_to_move = glob.glob("slurm*")
    log_files_to_move.extend(glob.glob("*/slurm*"))
    for fn in log_files_to_move:
        # don't want to move own out file if run in slurm
        if "slurm-finish" not in fn:
            bn = os.path.basename(fn)
            shutil.move(fn, f"logs/{bn}")

    glob_strings = [
        "logs/*",
        "*jobs*yaml",
        "rfipipeline_plots*",
        "*pipeline_run*",
    ]
    state += tar_something(glob_strings, f"{point_id}_troubleshoot")

    logging.info("Tar-ing batch files")
    glob_strings = [
        "*batch",
        "*/*batch",
    ]
    state += tar_something(glob_strings, f"{point_id}_batch")

    logging.info("Tar-ing fdmt.yaml files (might need)")
    glob_strings = [
        "fdmt_*/*.yaml"
    ]
    state += tar_something(glob_strings, f"{point_id}_fdmtyaml")

    sys.exit(state)
