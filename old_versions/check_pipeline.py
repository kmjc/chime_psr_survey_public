
from pipeline import SAcct
import yaml
import argparse
from subprocess import Popen, PIPE, STDOUT
import os, sys

from gen_utils import handle_exception
sys.excepthook = handle_exception

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        description="Get status of pipeline. Run in dirctory containing the fil files. Based on jobs.yaml",
    )

    parser.add_argument(
        "-config",
        "--configfn",
        type=str,
        default=os.path.join(os.path.dirname(__file__), "psr_survey_config.yaml"),
        help="yaml file containing the survey parameters",
    )

    args = parser.parse_args()

    # get config
    if not os.path.exists(args.configfn):
        raise AttributeError(f"Configuration file {args.configfn} does not exist")
    with open(args.configfn) as f:
        config = yaml.safe_load(f)

    # get jobs
    with open("jobs.yaml", "r") as f:
        jobs_dict = yaml.safe_load(f)

    all_jobs = []
    for ky in jobs_dict.keys():
        stage = jobs_dict[ky]
        if isinstance(stage, int):
            all_jobs.append(stage)
        elif isinstance(stage, list):
            all_jobs.extend(stage)
        elif isinstance(stage, dict):
            for ky2 in stage.keys():
                if isinstance(stage[ky2], int):
                    all_jobs.append(stage[ky2])
                elif isinstance(stage[ky2], list):
                    all_jobs.extend(stage[ky2])

    sacct = SAcct(all_jobs)

    dmprec = config["dedisp_plan"].get("dmprec", 2)
    cdm_strs = [f"{cdm:.{dmprec}f}" for cdm in config['coherent_dms']]

    print("Checking preprocess")
    if not jobs_dict.get('preprocess', {}):
        print("No preprocess jobs found in jobs.yaml")
    else:
        for cdm in cdm_strs:
            if not jobs_dict['preprocess'].get(cdm, None):
                print(f"PROBLEM for cdm {cdm}: no preprocess job found")
            else:
                jid = jobs_dict['preprocess'][cdm]
                print(f"job: {jid}\tcdm: {cdm}\tstate: {sacct.state(jid)}\t runtime: {sacct.runtime(jid)}")

    print("")
    print("Checking dedisp")
    if not jobs_dict.get('dedisp', {}):
        print("No dedisp jobs found in jobs.yaml")
    else:
        for cdm in cdm_strs:
            if not jobs_dict['dedisp'].get(cdm, []):
                print(f"PROBLEM for cdm {cdm}: no dedisp jobs found")
            else:
                jids = jobs_dict['dedisp'][cdm]
                expected_number = len(config['dedisp_plan'][float(cdm)])
                if len(jids) < expected_number:
                    print(f"PROBLEM for cdm {cdm}: was expecting {expected_number} from config and found {len(jids)}")
                for jid in jids:
                    print(f"job: {jid}\tcdm: {cdm}\tstate: {sacct.state(jid)}\t runtime: {sacct.runtime(jid)}")
    
    print("")
    print("Checking bin2datinf")
    if not jobs_dict.get('bin2datinf', {}):
        print("No bin2datinf jobs found in jobs.yaml")
    else:
        for cdm in cdm_strs:
            if not jobs_dict['bin2datinf'].get(cdm, None):
                print(f"PROBLEM for cdm {cdm}: no bin2datinf job found")
            else:
                jid = jobs_dict['bin2datinf'][cdm]
                print(f"job: {jid}\tcdm: {cdm}\tstate: {sacct.state(jid)}\t runtime: {sacct.runtime(jid)}")

    print("")
    print("Checking fft submitted")
    if not jobs_dict.get('fft', {}):
        print("No fft job found in jobs.yaml")
    else:
        jid = jobs_dict['fft']
        print(f"job: {jid}\tstate: {sacct.state(jid)}\t runtime: {sacct.runtime(jid)}")

# broken, prints b'' forever . . . or maybe just for ages
#    print("Querying fft farm:")
#    if not os.path.isdir("fft_farm"):
#        print("PROBLEM: fft_farm directory does not exist")
#    else:
#        cmd = 'module load meta-farm; cd fft_farm; query.run'
#        p = Popen(cmd, shell=True, stdout=PIPE, stderr=STDOUT)
#        for line in iter(p.stdout.readline,''):
#            print(line)

    print("")
    print("Checking sifting")
    if not jobs_dict.get("sifting", {}):
        print("No sifting job found in jobs.yaml")
    else:
        jid = jobs_dict['sifting']
        print(f"job: {jid}\tstate: {sacct.state(jid)}\t runtime: {sacct.runtime(jid)}")


    print("")
    print("Checking folding")
    if not jobs_dict.get("folding", []):
        print("No folding jobs found in jobs.yaml")
    else:
        jids = jobs_dict['folding']
        for jid in jids:
            print(f"job: {jid}\tstate: {sacct.state(jid)}\t runtime: {sacct.runtime(jid)}")

    print("")
    print("Checking ffa_unpack")
    if not jobs_dict.get("ffa_unpack", {}):
        print("No ffa_unpack job found in jobs.yaml")
    else:
        jid = jobs_dict['ffa_unpack']
        print(f"job: {jid}\tstate: {sacct.state(jid)}\t runtime: {sacct.runtime(jid)}")


    print("")
    print("Checking ffa")
    if not jobs_dict.get("ffa"):
        print("No ffa job found in jobs.yaml")
    else:
        jid = jobs_dict['ffa']
        print(f"job: {jid}\tstate: {sacct.state(jid)}\t runtime: {sacct.runtime(jid)}")
