import os
import sys
import glob
from utils import (
    get_coherent_DM_from_fil_name,
    get_pointing_subdir,
    get_fil_name_without_cDM,
    glob_fil_files,
)
import argparse
import yaml


def check_rfifind(pointing, config):
    """Check rfifind completed for every file for a pointing.
    Specifically check .mask, .inf, .stats, .bytemask files exist

    Input: pointing identifier, e.g. 127
           config, configuration dictionary e.g. from the psr_srvey_config.yaml"""
    fil_fnames = glob_fil_files(pointing, config)

    files_want_to_exist = []
    for fil in fil_fnames:
        basename = fil[:-4]
        files_want_to_exist.extend(
            [
                basename + "_rfifind.bytemask",
                basename + "_rfifind.inf",
                basename + "_rfifind.mask",
                basename + "_rfifind.stats",
            ]
        )
    files_exist = [f for f in files_want_to_exist if os.path.isfile(f)]
    files_dont_exist = list(set(files_exist) ^ set(files_want_to_exist))
    if not files_dont_exist:
        return True
    else:
        print("Missing:", files_dont_exist)
        return False


def check_prepsub(pointing, config):
    """Check prepsubband products exist
    Specifically checks for .inf files for each expected DM

    Input: pointing identifier, e.g. 127
           config, configuration dictionary e.g. from the psr_srvey_config.yaml"""
    fil_fnames = glob_fil_files(pointing, config)

    # get DMstrings per cdm should have from plan:
    with open(config["prepsub"]["DMstringdict_data"], "rb") as fin:
        dmstring_dict = pickle.load(fin)

    # get DMs per file
    # check each file for whether all its DM*.inf exist
    results = []
    for fil in fil_fnames:
        # get coherent DM of filterbank file
        filDM = get_coherent_DM_from_fil_name(fil, config)
        print(filDM)

        # check find coherent dm in dmstring_dict
        if filDM in list(dmstring_dict.keys()):
            print(
                f"Found coherent dm {filDM} in {config['prepsub']['DMstringdict_data']}"
            )
        else:
            RaiseAttributeError(
                f"Coherent dm {filDM} not found in {config['prepsub']['DMstringdict_data']} cdms: {list(dmstring_dict).keys()}"
            )

        # check all inf files were made
        datbasename = get_fil_name_without_cDM(fil[:-4])
        infnames_have = glob.glob(datbasename + "_DM*.inf")
        infnames_should_have = [
            f"{datbasename}_DM{dm}.inf" for dm in dmstring_dict[filDM]
        ]

        if set(infnames_have) == set(infnames_should_have):
            results.append(True)
        else:
            results.append(False)
            print(f"Not all inf files were created for {fil}")

    if False in results:
        return False
    else:
        return True


def print_sucess(process_name):
    print(f"{process_name} completed successfully!")


def print_failure(process_name):
    print(f"{process_name} failed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Check whether stages completed successfully (via checking whether their data products exist)"
    )

    parser.add_argument(
        "pointing", type=int, help="pointing number (will be in filename)"
    )
    parser.add_argument(
        "--rfifind", action="store_true", help="Check for rfifind data products"
    )
    parser.add_argument(
        "--prepsub",
        action="store_true",
        help="Check for prepsubband (dedispersion) data products",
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

    if args.rfifind:
        if check_rfifind(args.pointing, config):
            print_sucess("rfifind")
        else:
            print_failure("rfifind")
    if args.prepsub:
        if check_prepsub(args.pointing, config):
            print_sucess("prepsubband")
        else:
            print_failure("prepsubband")

    sys.exit()
