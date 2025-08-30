# run within my sigpyproc3 environment!
# installed it from git clone git@github.com:kmjc/sigpyproc3.git
# ( the cedar_edits branch)
# I had to make some edits:
#  - add the CHIME telescope_id etc
#  - let it allow an empty source name
#  - fix downsample

import argparse
import yaml
import os
import sys
from utils import glob_fil_files, get_coherent_DM_from_fil_name
import copy

from sigpyproc.readers import FilReader


def downsample(pointing, config, debug=False, gulp=512):
    fil_fnames = glob_fil_files(pointing, config)

    for fil_fname in fil_fnames:
        downsample_one_file(fil_fname, config, debug=debug, gulp=gulp)

    return


def downsample_one_file(fil_fname, config, debug=False, gulp=512):
    print("Starting on", fil_fname)
    fil = FilReader(fil_fname)

    tfacts = copy.deepcopy(
        config["downsampling"]["time"]["all"]
    )  # without the deepcopy the extend updates the dictionary
    if get_coherent_DM_from_fil_name(fil_fname, config) == max(config["coherent_dms"]):
        #        print(f"cdm: {get_coherent_DM_from_fil_name(fil_fname, config)}")
        #        print(f"max cdm: {max(config['coherent_dms'])}")
        tfacts.extend(config["downsampling"]["time"]["highest_DM"])
    print("downsampling factors:", tfacts)

    for tfact in tfacts:
        print(f"Downsampling {fil_fname} by {tfact} (in time)")
        if not debug:
            fil.downsample(
                tfactor=tfact, filename=f"{fil_fname[:-4]}_t{tfact}.fil", gulp=gulp
            )

    return


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Downsample filterbanks as per config (currently only in time)"
    )

    g = parser.add_mutually_exclusive_group(required=True)

    g.add_argument(
        "-p",
        "--pointing",
        type=int,
        help="Downsample all filterbanks for this pointing",
    )

    g.add_argument(
        "-f", "--filename", type=str, help="Downsample these files only", nargs="+"
    )

    parser.add_argument(
        "--debug", action="store_true", help="Don't actually perform the downsampling"
    )

    parser.add_argument(
        "--gulp", type=int, help="Number of time samples in each read (Default 512)"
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

    if args.pointing:
        downsample(args.pointing, config, debug=args.debug, gulp=args.gulp)
    elif args.filename:
        for filen in args.filename:
            downsample_one_file(filen, config, debug=args.debug, gulp=args.gulp)

    sys.exit()
