import argparse
import glob
import os

parser = argparse.ArgumentParser(
    formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    description="Make a csv of ffa candidates to follow up basedin plots in a certain directory. Defaults are set to run in the ffa/products directory with plots in the followup dir",
)

parser.add_argument(
    "-d",
    "--plot_dir",
    type=str,
    help="Directory contianing the plots for the follow-up candidates",
    default="followup"

)

parser.add_argument(
    "-c",
    "--candsfile",
    help="Original candidates.csv file output from ffa",
    default="candidates.csv"
)

parser.add_argument(
    "-o",
    "--outfile",
    help="File to write candidates to. Default is {candsfile[:-4]}_followup.csv"
)

args = parser.parse_args()

plot_glob = os.path.join(args.plot_dir, "*png")
plotfnames = glob.glob(plot_glob)
if not plotfnames:
    raise RuntimeError(f"No plot files found matching {plot_glob}")

plotnames = [os.path.basename(x) for x in plotfnames]
candnums = [int(x[:-4].split("_")[-1]) for x in plotnames]

with open(args.candsfile, "r") as f:
    candlines_og = f.readlines()

new_candsfile = args.outfile
if new_candsfile is None:
    new_candsfile = f"{args.candsfile[:-4]}_followup.csv"

with open(new_candsfile, "w") as f:
    f.write(candlines_og[0])
    for i in candnums:
        f.write(candlines_og[i+1])

print("Wrote paratemers corresponding to")
print(plotnames)
print("to")
print(new_candsfile)