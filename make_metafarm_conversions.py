import glob
import subprocess

# run this in the fft_farm directory

jobid_to_arrid = {}
arrid_to_jobid = {}

for miscdir in glob.glob("MISC*"):
    thing = subprocess.getoutput(f'sacct -j "$(<{miscdir}/jobids)" -o JobID,JobIDRaw -P -n | grep -v batch | grep -v extern')
    for map in thing.split("\n"):
        aid, jid = map.split("|")
        jobid_to_arrid[jid] = aid
        arrid_to_jobid[aid] = jid

case_to_dm = {}
with open("table.dat", "r") as f:
    for ln in f.readlines():
        case = ln.split(" ")[0]
        dm = ln.split(".dat")[0].split("DM")[-1]
        case_to_dm[case] = dm

outlines = ["#array_id:case\tDM\tjob id\tresults\toutput\tstatus"]
case_to_arrid = {}
case_to_status = {}
for aid in arrid_to_jobid.keys():
    cases = []
    print(f"STATUSES/status.{aid}")
    # NB this doesn't quite work if wanting to recover where failed in prev run
    # Think meta-farm removes it from the old status file
    with open(f"STATUSES/status.{aid}", "r") as f:
        for ln in f.readlines():
            case, status = ln.strip().split(" ")
            resultdir = None
            if status == "0":
                resultdir = f"results/{aid}"
            jid = arrid_to_jobid[aid]
            output = f"OUTPUT/slurm-{jid}.out"
            outline = f"{aid}:{case}\t{case_to_dm[case]}\t{jid}\t{resultdir}\t{output}\t{status}"
            outlines.append(outline)

with open("conversions.txt", "w") as f:
    f.write("\n".join(outlines))