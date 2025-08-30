import argparse
import os
import sys
import yaml
import glob
from utils import (
    get_mjd_from_fil_name2,
)
import numpy as np
import copy

def setup(cand, config, minsize=10240323):
    """Checks if files already exist, If not looks for them in the archive (specified in the config) and symlinks them over
    Also makes directories for data products, logs, etc
    
    minsize: ignore any files smaller than this (in bytes)
    Default is based on 10,000 spectra(aka time samples), 1024 nchans, uint8 +323 header
    """
    print(f"Setting up {cand}")
    cwd = os.getcwd()
    pointing_dir = os.path.join(cwd, cand)

    files_in_archive = sorted(glob.glob(
            os.path.join(config["archive_directory"], f"*{cand}*.fil")
    ))
    if len(files_in_archive) == 0:
        print(f'No files matching *{cand}*.fil found in {config["archive_directory"]}')
        return 1

    if os.path.exists(pointing_dir):
        fil_fnames = sorted(glob.glob(os.path.join(pointing_dir, "*", "*pow.fil")))
        fil_fbasenames = set([os.path.basename(ffn) for ffn in fil_fnames])
        fia_basenames = set([os.path.basename(ffn) for ffn in files_in_archive])
        if fia_basenames - fil_fbasenames:
            subset = fia_basenames - fil_fbasenames
            # check for MJDs to ignore in ignore_mjds
            if os.path.exists(os.path.join(pointing_dir, "ignore_mjds")):
                with open(os.path.join(pointing_dir, "ignore_mjds"), "r") as f:
                    ignore_mjds = [ln[:ln.rfind("#")].strip() for ln in f.readlines()]
                # strip out any weird empty strings
                ignore_mjds = [ignm for ignm in ignore_mjds if ignm]
                for mjd in ignore_mjds:
                     for subset_fn in copy.deepcopy(subset):
                          if mjd in subset_fn:
                               _tmp = subset.remove(subset_fn)
            files_in_archive = sorted([os.path.join(config["archive_directory"], ffn) for ffn in subset])
            print("{cand} directory already exists but some new files found in the archive")
            print(f"(Ignored mjds {ignore_mjds})")
        else:
            print("Already set up.\nGood to go.\n")
            return 0
    else:
        os.mkdir(pointing_dir)

    for file_to_symlink in files_in_archive:
        print(f"Symlinking {file_to_symlink}")
        if os.path.getsize(file_to_symlink) < minsize:
            print(f"File size {os.path.getsize(file_to_symlink)} bytes < mininum ({minsize}). Skipping")
            continue
        # extract mjd and make directory
        mjd = get_mjd_from_fil_name2(file_to_symlink)
        try:
            tmp = int(mjd)
        except ValueError as e:
            print(f"Something went wrong extracting mjd from filename {file_to_symlink}")
            raise ValueError(e)
        os.mkdir(os.path.join(pointing_dir, mjd))
        # symlnk file
        file_dest = os.path.join(
            pointing_dir, mjd, os.path.basename(file_to_symlink)
        )
        os.symlink(file_to_symlink, file_dest)
    print("Directories made, files copied over.\nGood to go.\n")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Setup directory structure for a GWG followup"
    )

    parser.add_argument(
        "cand", type=str, help="Candidate name (will be in filename)"
    )
    parser.add_argument(
        "-config",
        "--configfn",
        type=str,
        default=os.path.join(
            os.path.dirname(os.path.realpath(__file__)), "psr_survey_config.yaml"
        ),
        help="yaml file containing the survey parameters",
    )

    args = parser.parse_args()

    # get config
    if not os.path.exists(args.configfn):
        raise AttributeError(f"Configuration file {args.configfn} does not exist")
    with open(args.configfn) as f:
        config = yaml.safe_load(f)

    setup(args.cand, config)

    sys.exit()
