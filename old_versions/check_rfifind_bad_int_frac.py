import subprocess
import numpy as np
import sys
import argparse

def check_rfifind_files(threshold, slurm_out):
    try:
        badintlines = subprocess.check_output(f'grep -e "Number of  bad   intervals:" {slurm_out}', shell=True).decode('UTF-8')
    except subprocess.CalledProcessError:
        print(f'grep -e "Number of  bad   intervals:" {slurm_out} came back empty. Check your glob/that rfifind completed')
        sys.exit(1)

    fracs = []
    for ln in badintlines.split("\n")[:-1]:
        frac = float(ln.split(" ")[-1][1:-2])/100
        fracs.append(frac)

    fracs_arr = np.array(fracs)
    over = fracs_arr >= threshold
    if over.any():
        print(f"PROBLEM: {over.sum()} rfifind run/s (out of {len(fracs)}) gave a bad interval fraction >= {threshold}")
        sys.exit(1)
    else:
        print(f"All rfifind runs gave a bad interval fraction < {threshold}. Everything is fine.")
        sys.exit(0)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description=f"""Check fraction of bad intervals in rfifind output is not above a certain threshold""",
    )

    parser.add_argument(
        "--threshold",
        type=float,
        default=0.3,
        help="Threshold fraction of 'bad' intervals in a file"
    )

    parser.add_argument(
        "--slurmoutfile",
        type=str,
        default="slurm*rfifind*.out",
        help="Glob for file/s containing rfifind output messages"
    )

    args = parser.parse_args()

    check_rfifind_files(args.threshold, args.slurmoutfile)
