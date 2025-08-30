import argparse
import os
import sys
import yaml
import glob
from utils import get_fil_name_base, get_pointing_subdir


def setup(pointing, config):
    """Checks if files already exist, If not looks for them in the archive (specified in the config) and symlinks them over
    Also makes directories for data products, logs, etc"""
    cwd = os.getcwd()
    pointing_dir = os.path.join(cwd, get_pointing_subdir(pointing))
    other_dirs = [
        os.path.join(pointing_dir, "data_products"),
        os.path.join(pointing_dir, "logs"),
    ]
    fil_name_base = get_fil_name_base(pointing, config)
    if os.path.exists(pointing_dir):
        fil_fnames = glob.glob(os.path.join(pointing_dir, fil_name_base + "*" + ".fil"))
        if len(fil_fnames) != len(config["coherent_dms"]):
            raise AttributeError("Found more/less files than expected", fil_fnames)
        else:
            for other_dirname in other_dirs:
                os.makedirs(other_dirname, exist_ok=True)
            print("Already set up.\nGood to go.")
    else:
        files_in_archive = glob.glob(
            os.path.join(config["archive_directory"], fil_name_base + "*")
        )
        if len(files_in_archive) == 0:
            raise AttributeError(
                f'No files matching {fil_name_base+"*"} found in {config["archive_directory"]}'
            )
        elif len(files_in_archive) != len(config["coherent_dms"]):
            raise AttributeError(
                "Found more/less files than expected", files_in_archive
            )
        else:
            os.mkdir(pointing_dir)
            for file_to_symlink in files_in_archive:
                file_dest = os.path.join(
                    pointing_dir, os.path.basename(file_to_symlink)
                )
                os.symlink(file_to_symlink, file_dest)
            for other_dirname in other_dirs:
                os.makedirs(other_dirname, exist_ok=True)
            print("Directories made, files copied over.\nGood to go.")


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
