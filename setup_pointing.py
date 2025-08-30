import argparse
import os
import sys
import yaml
import glob
import copy
from utils import (
    get_fil_name_base,
    get_pointing_subdir,
    get_mjd_from_fil_name,
    get_coherent_DM_from_fil_name,
)
import numpy as np

def check_files(fnames, config):
    """minsize = minimum number of bytes epect to find in a file"""
    mjd_index = config.get("mjd_index", 3)
    minsize = float(config.get("minsize", 20E9))
    if len(fnames) == 0:
        print("No files found")
        return []
    elif len(fnames) < len(config["coherent_dms"]):
        print(f"Fewer ({len(fnames)}) files found than expected")
        return []
    elif len(fnames) >= len(config["coherent_dms"]):
        print(f"{len(fnames)} files found")
        tmp = []
        for fname in copy.copy(fnames):
            # throw away problem files
            if os.path.getsize(fname) < minsize:
                print(f"Disregarding {fname} for being < {minsize} GB")
                fnames.remove(fname)
                continue

            mjd = int(get_mjd_from_fil_name(fname, mjd_index=mjd_index))
            if mjd < 40000:
                raise ValueError(f"Check mjd_index, got MJD of {mjd}")
            dm = get_coherent_DM_from_fil_name(fname, config)

            tmp.append((fname, mjd, dm))
        maxlength = max([len(fname) for fname in fnames])
        data = np.array(tmp, dtype=[("name", f"<U{maxlength}"), ("mjd", int), ("cdm", float)])

        # check if redid pointing
        for mjd in np.unique(data["mjd"]):
            subset = data[data["mjd"] == mjd]
            if set(subset["cdm"]) == set(config["coherent_dms"]):
                print(f"Found complete set on MJD {mjd}")
                return sorted(list(subset["name"]))

        print(f"Something went wrong")
        print("name, mjd, dm")
        for id, entry in np.ndenumerate(data):
            print(entry)
        print("\n")
        return []


def setup(pointing, config):
    """Checks if files already exist, If not looks for them in the archive (specified in the config) and symlinks them over
    Also makes directories for data products, logs, etc"""
    print(f"Setting up pointing {pointing}")
    cwd = os.getcwd()
    pointing_dir = os.path.join(cwd, get_pointing_subdir(pointing))
    fil_name_base = get_fil_name_base(pointing, config)
    if os.path.exists(pointing_dir):
        fil_fnames = glob.glob(os.path.join(pointing_dir, fil_name_base + "*pow.fil"))
        if len(fil_fnames) != len(config["coherent_dms"]):
            raise AttributeError("Found more/less files than expected", fil_fnames)
        else:
            print("Already set up.\nGood to go.\n")
            return 0
    else:
        files_in_archive = glob.glob(
            os.path.join(config["archive_directory"], fil_name_base + "*")
        )

        files_to_link = check_files(files_in_archive, config)

        if len(files_to_link) == 0:
            print(f'No good files matching {fil_name_base+"*pow.fil"} found in {config["archive_directory"]}')
            return 1
        else:
            os.mkdir(pointing_dir)
            for file_to_symlink in files_to_link:
                file_dest = os.path.join(
                    pointing_dir, os.path.basename(file_to_symlink)
                )
                os.symlink(file_to_symlink, file_dest)
            print("Directories made, files copied over.\nGood to go.\n")
            return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Setup directory structure for a pointing"
    )

    parser.add_argument(
        "pointing", type=int, help="pointing number (will be in filename)"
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

    setup(args.pointing, config)

    sys.exit()
