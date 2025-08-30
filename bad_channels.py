from presto_without_presto import sigproc
import argparse
import numpy as np
import sys

def parse_zap_chan(chstring):
    splt = chstring.split(" ")
    chans  = []
    for x in splt:
        if x == "zap" or x == "chan":
            continue
        if "-" not in x:
            chans.append(int(x))
        else:
            y = x.split("-")
            chans.extend(list(np.arange(int(y[0]), int(y[1])+1)))
    return chans

def _formatted_print(bad_chan_list, fmt="psrchive"):
    badchans = np.array(bad_chan_list).astype(str)
    if fmt == "psrchive":
        fmt_str = " ".join(badchans)
    elif fmt == "clfd":
        fmt_str = "\n".join(badchans)
    elif fmt == "presto":
        chans = np.arange(0, 1024)[::-1]
        rearranged = chans[badchans.astype(int)]
        fmt_str = ",".join(rearranged.astype(str))
    return fmt_str

def get_bad_channels_from_mjd(mjd, fmt="presto"):
    """psrchive-convention list of bad channels"""
    # Rehashing of psrsh chime-o-grav as of 13-2-2025
    # Last line differed from Bradley's old list by 2 channels which were 1 off from those listed, so I added them
    # Extra CHIPSPIPE channels can be included if uncomment that line

    # general, pre Sept 2020
    bad_chans = parse_zap_chan("zap chan 0 34-47 113-178 185-210 218-254 552-568 584-597 631-644 677-693 754-762 788-791 854-860 873-875 887")

    # The local 5G network signal came online gradually over a few days, thus
    # only part of the nominal 5G band was initially corrupted. This affected
    # data between: August 30-31, 2020,
    if mjd >= 59091:
        bad_chans += parse_zap_chan("zap chan 444-469")

    # The 5G network signal came fully online on: September 1, 2020, i.e., MJD >= 59093, chans=405-469
    if mjd >= 59093:
        bad_chans += parse_zap_chan("zap chan 405-443")

    # A new RFI band (origin unknown) appeared on: November 5, 2021, i.e., MJD >= 59523, chans=83-107
    if mjd >= 59523:
        bad_chans += parse_zap_chan("zap chan 83-107")

    # Also include list of additional commonly-corrupted channels, merged from Emmanuel and Bradley
    bad_chans += parse_zap_chan("zap chan 572 575 767 772 799 808 846 882 883 895")

    # Adam's old (July 24 2023) rfi list also included the following, but it reverted to just the above 8th March 2024
    #bad_chans += parse_zap_chan("263-295 974 975 992 993")

    bad_chans = sorted(list(set(bad_chans)))  # In psrchive format!!

    formatted_str = _formatted_print(bad_chans, fmt=fmt)
    return formatted_str

def get_bad_channel_from_fil(fname, fmt="presto"):
    header, hdrlen = sigproc.read_header(fname)
    mjd = header['tstart']
    formatted_str = get_bad_channels_from_mjd(mjd, fmt=fmt)
    return formatted_str


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Write a sbatch script to resubmit the pipeline automatically if a job fails",
    )

    parser.add_argument(
        "filname",
        help="Filterbank file"
    )

    args = parser.parse_args()

    bad_chan_str = get_bad_channel_from_fil(args.filname)
    print(bad_chan_str)
    sys.exit(0)
