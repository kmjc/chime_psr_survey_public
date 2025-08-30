import argparse
import subprocess
import os
import sys
import yaml
import glob
import copy
from utils import (
    get_pointing_subdir,
    get_fil_name_base,
    get_coherent_DM_from_fil_name,
)
import numpy as np

def update_dicts_tarfile(tarfilename, running_dict):
    tarlines = subprocess.getoutput(f"tar -tvf {tarfilename}").split("\n")
    for ln in tarlines:
        splt = ln.split()
        fname = splt[-1]
        size = int(splt[2])
        if fname in running_dict.keys():
            raise ValueError(f"{fname} found in {tarfilename} but entry already exists:\n{running_dict[fname]}")
        running_dict[fname] = dict(tar=tarfilename, size=size)


def pretty_print_point(point, pointing_dict, fileinfo_dict):
    print(f"{point}:")
    if point == "cand":
        for item in pointing_dict[point]:
            print(f"\t{item}")
        return None
    for mjd in pointing_dict[point]:
        print (f"\t{mjd}:")
        for cdm, fn in pointing_dict[point][mjd].items():
            if fn is None:
                print(f"\t\t{cdm}: {fn}")
            else:
                print(f"\t\t{cdm}: {fn}\t{fileinfo_dict[fn]['size']}\t{fileinfo_dict[fn]['tar']}")


def make_lookup_pointing_yamls(targlob="/nearline/6004902/archive/pulsar/chime/filterbank/SURVEYv0/*", configfn="/home/username/chime_psr_survey_pipeline/psr_survey_config.yaml"):
    """
    Make and save the lookup and pointing yamls which are needed as arguments if running with __main__.

    Args:
        targlob (str, optional): glob to find all relevant tar files. Defaults to "/nearline/6004902/archive/pulsar/chime/filterbank/SURVEYv0/*".
    """
    all_tar_files = sorted(glob.glob(targlob))
    lookup_dict = {}
    for tarname in all_tar_files:
        print(tarname)
        update_dicts_tarfile(tarname, lookup_dict)

    # get config
    with open(configfn) as f:
        config = yaml.safe_load(f)

    blank_cdm_dict = {cdm: None for cdm in config["coherent_dms"]}
    pointing_dict = {f"point{i}": {} for i in range(128)}
    pointing_dict["cand"] = []
    for ky in lookup_dict.keys():
        splt = ky.split("_")
        point = splt[1]
        if point == "cand" or "cand" in ky:
            pointing_dict["cand"].append(ky)
        else:
            mjd = int(splt[3])
            cdm = get_coherent_DM_from_fil_name(ky, config)
            if mjd not in pointing_dict[point]:
                pointing_dict[point][mjd] = copy.deepcopy(blank_cdm_dict)
            pointing_dict[point][mjd][cdm] = ky

    with open("SURVEYv0_tar_size.yaml", "w") as f:
        yaml.dump(lookup_dict, f)

    with open("SURVEYv0_obs.yaml", "w") as f:
        yaml.dump(pointing_dict, f)


def select_files(point, pointing_dict, fileinfo_dict, verbose=False, minsize=20E9):
    if verbose:
        print("Selecting from:")
        pretty_print_point(point, pointing_dict, fileinfo_dict)
    mjds = sorted(list(pointing_dict[point].keys()), reverse=True) # take most recent mjd if valid
    found_complete_pointing = False
    for mjd in mjds:
        fnames = pointing_dict[point][mjd].values()
        if None in fnames:
            if verbose:
                print(f"Rejecting {mjd} for missing cdm/s")
            continue
        sizes = np.array([fileinfo_dict[fn]['size'] for fn in fnames])
        if (sizes < minsize).any():
            if verbose:
                print(f"Rejecting {mjd} for file/s not meeting minimum size requirement")
            continue
        else:
            found_complete_pointing = True
            print(f"Found complete set of files on MJD {mjd}")
            break

    if not found_complete_pointing:
        print("No valid MJD found")
        if not verbose:
            pretty_print_point(point, pointing_dict, fileinfo_dict)
        return None
    else:
        return fnames
    
def setup_nearline(point, pointing_dict, fileinfo_dict, verbose=False, minsize=20E9, test=False):
    """
    Checks if files already exist.
    If not
      - Looks for a complete set using <pointing_dict> and <fileinfo_dict>
      - Finds which tar/s the files are in on nearline
      - Extracts the files from the tar file/s
    """
    print(f"Setting up pointing {point}")
    cwd = os.getcwd()
    pointing_dir = os.path.join(cwd, point)
    fil_name_base = get_fil_name_base(point, config)
    if os.path.exists(pointing_dir) and not test:
        fil_fnames = glob.glob(os.path.join(pointing_dir, fil_name_base + "*pow.fil"))
        if len(fil_fnames) != len(config["coherent_dms"]):
            raise AttributeError("Found more/less files than expected", fil_fnames)
        else:
            print("Already set up.\nGood to go.\n")
            return 0
    else:
        files_to_grab = select_files(point, pointing_dict, fileinfo_dict, verbose=verbose, minsize=minsize)
        if files_to_grab is None:
            return 1
        if test:
            os.makedirs(pointing_dir, exist_ok=True)
        else:
            os.mkdir(pointing_dir)
        os.chdir(pointing_dir)

        # make {tar: [files, in, tar]} dict
        tardict = {}
        for fn in files_to_grab:
            tar = fileinfo_dict[fn]['tar']
            tardict[tar] = tardict.get(tar, [])
            tardict[tar].append(fn)

        for tar, filelist in tardict.items():
            filestr = " ".join(filelist)
            tar_cmd = f"tar -xvf {tar} {filestr}"
            print(f"lfs hsm_restore {tar}")
            print(tar_cmd)
            if test:
                out=0
            else:
                out = subprocess.getoutput(tar_cmd)
                print(out)

        os.chdir(cwd)
        print("Dirctories made, files untarred, good to go.")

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

    parser.add_argument(
        "-l",
        "--lookup_yaml",
        type=str,
        default = "/home/username/SURVEYv0_tar_size.yaml",
        help="yaml file containing dict of obervation info of the form <filename>: {tar: <tarname>, size: <size_bytes>}",
    )

    parser.add_argument(
        "-p",
        "--pointing_yaml",
        type=str,
        default = "/home/username/SURVEYv0_obs.yaml",
        help="yaml file containing dict of obervation info of the form <pointing>: {<mjd>: {<cdm>: <filename>}}",
    )

    parser.add_argument(
        "--test",
        action='store_true',
        help="don't run the tar, just print the command",
    )

    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Print more info about what's happening",
    )

    args = parser.parse_args()

    # get config
    if not os.path.exists(args.configfn):
        raise AttributeError(f"Configuration file {args.configfn} does not exist")
    with open(args.configfn) as f:
        config = yaml.safe_load(f)

    # get pointing_dict
    if not os.path.exists(args.pointing_yaml):
        raise AttributeError(f"Pointing file {args.pointing_yaml} does not exist")
    with open(args.pointing_yaml) as f:
        pointing_dict = yaml.safe_load(f)

    # get fileinfo_dict
    if not os.path.exists(args.lookup_yaml):
        raise AttributeError(f"Lookup file {args.lookup_yaml} does not exist")
    with open(args.lookup_yaml) as f:
        fileinfo_dict = yaml.safe_load(f)

    point = get_pointing_subdir(args.pointing)

    status = setup_nearline(point, pointing_dict, fileinfo_dict, verbose=args.verbose, minsize=20E9, test=args.test)

    sys.exit(status)
