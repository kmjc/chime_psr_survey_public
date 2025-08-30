import yaml
import glob
import os
import argparse
from presto_without_presto.psr_utils import choose_N


def check_ffa_indats(ffadir, ffadatyaml, fdmtdir, verbosity=0):
    """checks if all .dat files specified in ffadatyaml are in ffadir
    and their length agrees with their fdmt.yaml file"""
    with open(ffadatyaml, "r") as f:
        ffadatdict = yaml.safe_load(f)

    orig_dir = os.getcwd()
    os.chdir(ffadir)
    present = glob.glob("*.dat")
    infpresent = glob.glob("*.inf")
    os.chdir(orig_dir)

    all_ok = True
    rerun_fdmt = set()
    reasons = {}
    for fdmtfn in list(ffadatdict.keys()):
        reasons[fdmtfn] = set()
        # get expected N
        N = 0
        with open(os.path.join(fdmtdir, f"{fdmtfn}.yaml"), "r") as f:
            fdmtdict = yaml.safe_load(f)
            N = fdmtdict["inf_dict"]["N"]
            acceptableNs = [N, choose_N(N)]

        fdmtdatlist = ffadatdict[fdmtfn]
        missing = []
        missing_inf = []
        wrong_size = []

        for datfn in fdmtdatlist:
            if datfn in present:
                # if dat but no inf
                if f"{datfn[:-4]}.inf" not in infpresent:
                    if verbosity > 2:
                        print(f"{datfn} missing inf file")
                    missing_inf.append(datfn)
                    rerun_fdmt.add(fdmtfn)
                    reasons[fdmtfn].add("missing inf")
                    all_ok = False
                else:  # check size
                    sz = (
                        os.path.getsize(os.path.join(ffadir, datfn)) / 4
                    )  # getsize gives bytes and datfiles are float32
                    if sz not in acceptableNs:
                        if verbosity > 2:
                            print(
                                f"{datfn} size ({sz}) does not match an acceptable N ({acceptableNs})"
                            )
                        wrong_size.append(datfn)
                        rerun_fdmt.add(fdmtfn)
                        reasons[fdmtfn].add("wrong size")
                        all_ok = False
            else:
                missing.append(datfn)
                rerun_fdmt.add(fdmtfn)
                reasons[fdmtfn].add("missing dat")
                all_ok = False

        if verbosity > 1:
            if len(missing) == len(fdmtdatlist):
                print(f"{fdmtfn}: MISSING ALL DATS")
            elif len(missing):
                print(f"{fdmtfn}: MISSING SOME DATS:\n{missing}")
            if len(missing_inf):
                print(f"{fdmtfn}: MISSING INFS:\n{missing_inf}")
            if len(wrong_size):
                print(f"{fdmtfn}: WRONG SIZE:\n{wrong_size}")
        if (
            verbosity > 2
            and not len(missing)
            and not len(missing_inf)
            and not len(wrong_size)
        ):
            print(f"{fdmtfn}: Good")

    if verbosity > 0:
        if all_ok:
            print("Found all dat files")
        else:
            print("Recommend rerunning farms for fdmt files:")
            for fdf in sorted(list(rerun_fdmt)):
                print(f"\t{fdf}\t\t{list(reasons[fdf])}")
    return all_ok


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description=f"""Check dat and inf files specified in `ffadatyaml` are present in `ffadir`.
        If one or more failed use ffa_setup.py --sbatch <.fdmt.yaml files> to make a script to unpack and copy them""",
    )

    parser.add_argument(
        "--ffadatyaml",
        type=str,
        help="Name of yaml file containing a list of all dat files need to grab from each fdmt file (for ffa)",
        default="ffa/ffa_dats.yaml",
    )

    parser.add_argument(
        "--ffadir",
        type=str,
        help="Name of directory in which to search for files",
        default="ffa",
    )

    parser.add_argument(
        "--fdmtdir",
        type=str,
        help="Name of directory where corresponding fdmt.yaml files live. Otherwise they're assumed to be in ffadir's parent directory",
    )

    parser.add_argument(
        "--verbosity",
        "-v",
        action="count",
        default=0,
        help="""Increase verbosity level for each v.
        0 -> just return True/False,
        1 -> recommend fdmt files to rerun,
        2 -> give breakdown of dats for problem fdmts,
        3 -> give a breakdown for every fdmt""",
    )

    args = parser.parse_args()

    # massage stuff so don't get tempermental behaviour if pass in a dirname ending in /
    ffadir = os.path.abspath(args.ffadir)
    ffadatyaml = os.path.abspath(args.ffadatyaml)
    if args.fdmtdir is None:
        fdmtdir = os.path.dirname(ffadir)
    else:
        fdmtdir = os.path.abspath(args.fdmtdir)

    check_ffa_indats(ffadir, ffadatyaml, fdmtdir, verbosity=args.verbosity)
